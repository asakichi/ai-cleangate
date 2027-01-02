"""第2段階（Ollama + Gemma 4）ローカル LLM ベンチマークスクリプト.

tests/eval_300_txt/ のテストデータ（就労支援記録・営業報告書・日報）を
ローカル Ollama API (http://127.0.0.1:11434) へ投入し、
モデル別・think 設定別（ON/OFF）の処理時間・トークン速度・出力文字数・再検査警告数を計測する。

標準ライブラリのみで動作するため、オフラインの評価機（Ubuntu）へそのまま持ち込んで実行可能。
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "tests" / "eval_300_txt"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "DATA" / "benchmark_llm"
OLLAMA_BASE_URL = "http://127.0.0.1:11434"

# プロジェクトルートを sys.path に追加し、可能であれば第3段階再検査を利用する
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

try:
    from src.config import LOCAL_DICT_PATH
    from src.dictionary import LocalDictionary
    from src.rechecker import recheck_anonymized_text

    HAS_RECHECKER = True
except Exception:
    HAS_RECHECKER = False


def sanitize_model_filename(model: str) -> str:
    """レジストリ接頭辞（/ や :）を含む Ollama モデル名を安全な出力ファイル名パーツへ正規化する."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(model).strip()) or "model"


@lru_cache(maxsize=1)
def _get_cached_dictionary() -> Any:
    """再検査用 LocalDictionary を 1 回だけロード・コンパイルして再利用する."""
    return LocalDictionary(LOCAL_DICT_PATH)


PROMPT_TEMPLATE = """【役割】
あなたは自治体情報セキュリティ基準に準拠したデータ匿名化のエキスパートです。
以下の記録から、特定の個人・組織が再識別化（特定）されるリスクのある情報をすべて排除し、
支援・業務の文脈と構造的課題を残した「サニタイズド・テキスト」を出力してください。

【マスキング・変換ルール】
1. 氏名・相談員名・担当者名: 一律で [相談者A], [支援員1], [家族A], [企業担当者A] のように人物ごとに連番を分けて置換（異なる人物を同じタグにまとめない）。
2. 住所・居住地域・最寄駅: 町名・番地・マンション名・駅名は削除し、[市内南部], [市街地周辺], [隣接自治体] などの広域区分に置換。
3. 勤務先・学校名・病院名: [大手スーパー], [地元中小製造業], [物流企業], [県立高校], [総合病院] 等の業界・規模表現に置換（省略せず文脈として残す）。
4. 年齢・生年月日: 具体的な生年月日は削除し、[20代後半], [40代], [70代] のような具体的な年代タグへ置換（「[年代表現]」という文字は使わない）。
5. 個人的な特異エピソード・病名: 個人の特定につながる固有の店名・出来事・詳細病名は一般化（例：「駅前の赤い屋根のパン屋」→「[地域店舗]」、「〇〇病院の整形外科」→「[医療機関]」）。
6. 電話番号・メールアドレス・社員番号・具体的日付（月日）: 完全に消去または [X年春頃] 等の相対表記に置換。

【出力形式】
元の課題・経緯、介入・対応内容、本人の変化・今後の見通しを論理的に整理したサニタイズド・テキストのみを出力してください。前置き・解説・メタコメントは一切出力しないでください。
---
対象データ:
{source_text}
"""


@dataclass
class BenchResult:
    model: str
    think: bool
    file_id: str
    category: str
    input_chars: int
    output_chars: int
    total_sec: float
    load_sec: float
    prompt_eval_sec: float
    eval_sec: float
    prompt_tokens: int
    eval_tokens: int
    eval_rate: float
    recheck_warnings: int
    status: str
    error_message: str = ""
    output_text: str = ""


def fetch_installed_gemma_models(base_url: str = OLLAMA_BASE_URL) -> list[str]:
    """ローカル Ollama に導入済みの gemma4 系モデル一覧を取得する."""
    req = urllib.request.Request(f"{base_url}/api/tags", method="GET")
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    models = [m["name"] for m in data.get("models", []) if "name" in m]
    gemma4_models = [m for m in models if m.startswith("gemma4")]
    return gemma4_models if gemma4_models else models


def call_ollama_generate(
    *,
    model: str,
    prompt: str,
    think: bool,
    num_ctx: int,
    timeout_sec: int,
    base_url: str = OLLAMA_BASE_URL,
) -> dict[str, Any]:
    """Ollama /api/generate を同期呼び出しする."""
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "think": think,
        "options": {
            "num_ctx": num_ctx,
            "temperature": 0.1,
        },
    }
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/api/generate",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        return json.loads(resp.read().decode("utf-8"))


def collect_target_files(
    data_dir: Path,
    *,
    samples_per_category: int,
    categories: list[str] | None,
) -> list[tuple[str, Path]]:
    """カテゴリごとに指定件数の .txt ファイルを収集する."""
    if not data_dir.is_dir():
        raise FileNotFoundError(f"テストデータフォルダが見つかりません: {data_dir}")

    targets: list[tuple[str, Path]] = []
    cat_dirs = sorted(p for p in data_dir.iterdir() if p.is_dir())
    for cat_dir in cat_dirs:
        cat_name = cat_dir.name
        if categories and cat_name not in categories:
            continue
        files = sorted(cat_dir.glob("*.txt"))[:samples_per_category]
        for f in files:
            targets.append((cat_name, f))
    return targets


def run_recheck(text: str) -> int:
    """利用可能であれば第3段階の再検査警告数を返す（未利用時は -1）."""
    if not HAS_RECHECKER or not text.strip():
        return -1
    try:
        warnings = recheck_anonymized_text(text, _get_cached_dictionary())
        return len(warnings)
    except Exception:
        return -1


def write_reports(results: list[BenchResult], out_dir: Path) -> tuple[Path, Path]:
    """CSV と Markdown 比較レポートを出力する."""
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "benchmark_summary.csv"
    md_path = out_dir / "benchmark_report.md"

    with csv_path.open("w", encoding="utf-8", newline="") as fp:
        writer = csv.writer(fp)
        writer.writerow([
            "model", "think", "file_id", "category", "input_chars", "output_chars",
            "total_sec", "load_sec", "prompt_eval_sec", "eval_sec",
            "prompt_tokens", "eval_tokens", "eval_rate_tok_s", "recheck_warnings",
            "status", "error_message",
        ])
        for r in results:
            writer.writerow([
                r.model, "ON" if r.think else "OFF", r.file_id, r.category,
                r.input_chars, r.output_chars,
                f"{r.total_sec:.2f}", f"{r.load_sec:.2f}", f"{r.prompt_eval_sec:.2f}", f"{r.eval_sec:.2f}",
                r.prompt_tokens, r.eval_tokens, f"{r.eval_rate:.2f}",
                r.recheck_warnings, r.status, r.error_message,
            ])

    lines = [
        "# Ollama + Gemma 4 ベンチマーク実測レポート",
        "",
        f"- 実行日時: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 試行数: {len(results)} 件",
        "",
        "## 1. 実測サマリー",
        "",
        "| モデル | Think | ファイル | カテゴリ | 入力字 | 出力字 | 合計時間 | 読込 | 生成速度 | 生成トークン | 再検査警告 | 状態 |",
        "| :--- | :---: | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :---: | :---: |",
    ]
    for r in results:
        think_lbl = "ON" if r.think else "OFF"
        warn_lbl = "-" if r.recheck_warnings < 0 else str(r.recheck_warnings)
        lines.append(
            f"| `{r.model}` | {think_lbl} | `{r.file_id}` | {r.category} | "
            f"{r.input_chars} | {r.output_chars} | **{r.total_sec:.1f}s** | {r.load_sec:.1f}s | "
            f"{r.eval_rate:.2f} tok/s | {r.eval_tokens} | {warn_lbl} | {r.status} |"
        )

    lines.extend(["", "## 2. 出力テキスト抜粋（先頭500文字）", ""])
    for r in results:
        think_lbl = "ON" if r.think else "OFF"
        lines.append(f"### `{r.model}` (think={think_lbl}) / `{r.file_id}` ({r.category})")
        if r.status != "OK":
            lines.append(f"- エラー: `{r.error_message}`")
        else:
            excerpt = r.output_text.strip()[:500]
            lines.extend(["```text", excerpt, "```"])
        lines.append("")

    md_path.write_text("\n".join(lines), encoding="utf-8")
    return csv_path, md_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Ollama + Gemma 4 2,000文字ベンチマーク")
    parser.add_argument("--models", nargs="+", default=["auto"], help="評価対象モデル（例: gemma4:e2b gemma4:e4b、または auto）")
    parser.add_argument("--think", choices=["off", "on", "both"], default="off", help="Thinking 設定（デフォルト: off）")
    parser.add_argument("--samples-per-category", type=int, default=1, help="カテゴリ別の評価件数（デフォルト: 1、最大: 100）")
    parser.add_argument("--categories", nargs="+", default=None, help="対象カテゴリ名（省略時は全カテゴリ）")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="入力 .txt フォルダ")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help="結果出力フォルダ")
    parser.add_argument("--num-ctx", type=int, default=4096, help="Ollama num_ctx（デフォルト: 4096）")
    parser.add_argument("--timeout", type=int, default=900, help="1件あたりタイムアウト秒（デフォルト: 900）")
    parser.add_argument("--dry-run", action="store_true", help="Ollama 呼び出しを行わず対象ファイルとプロンプト構成のみ確認する")
    args = parser.parse_args()

    targets = collect_target_files(
        args.data_dir,
        samples_per_category=args.samples_per_category,
        categories=args.categories,
    )
    if not targets:
        print("対象ファイルが見つかりません。", file=sys.stderr)
        sys.exit(1)

    if args.dry_run:
        print(f"[DRY-RUN] 対象ファイル数: {len(targets)} 件 (from {args.data_dir})")
        for cat, path in targets:
            text = path.read_text(encoding="utf-8").strip()
            prompt = PROMPT_TEMPLATE.format(source_text=text)
            print(f"  - {cat}/{path.name}: 本文 {len(text)} 字 / プロンプト計 {len(prompt)} 字")
        print(f"[DRY-RUN] rechecker 利用可否: {HAS_RECHECKER}")
        return

    if args.models == ["auto"]:
        try:
            models = fetch_installed_gemma_models()
        except Exception as exc:
            print(f"Ollama (/api/tags) への接続に失敗しました: {exc}", file=sys.stderr)
            sys.exit(1)
    else:
        models = args.models

    if not models:
        print("評価可能な Ollama モデルが見つかりません。", file=sys.stderr)
        sys.exit(1)

    think_modes = [False, True] if args.think == "both" else ([True] if args.think == "on" else [False])

    print(f"評価モデル: {models}")
    print(f"Think設定: {['ON' if t else 'OFF' for t in think_modes]}")
    print(f"対象ファイル: {len(targets)} 件")
    print("-" * 60)

    results: list[BenchResult] = []
    outputs_dir = args.output_dir / "outputs"
    outputs_dir.mkdir(parents=True, exist_ok=True)

    for model in models:
        for think in think_modes:
            for cat, path in targets:
                file_id = path.stem
                source_text = path.read_text(encoding="utf-8").strip()
                prompt = PROMPT_TEMPLATE.format(source_text=source_text)
                think_lbl = "ON" if think else "OFF"
                print(f"[{model} | think={think_lbl}] {cat}/{path.name} ({len(source_text)}字) ... ", end="", flush=True)

                t0 = time.perf_counter()
                try:
                    resp = call_ollama_generate(
                        model=model,
                        prompt=prompt,
                        think=think,
                        num_ctx=args.num_ctx,
                        timeout_sec=args.timeout,
                    )
                    output_text = resp.get("response", "")
                    total_sec = resp.get("total_duration", 0) / 1e9 or (time.perf_counter() - t0)
                    load_sec = resp.get("load_duration", 0) / 1e9
                    prompt_eval_sec = resp.get("prompt_eval_duration", 0) / 1e9
                    eval_sec = resp.get("eval_duration", 0) / 1e9
                    prompt_tokens = int(resp.get("prompt_eval_count", 0))
                    eval_tokens = int(resp.get("eval_count", 0))
                    eval_rate = (eval_tokens / eval_sec) if eval_sec > 0 else 0.0
                    warn_count = run_recheck(output_text)

                    safe_model = sanitize_model_filename(model)
                    out_file = outputs_dir / f"{safe_model}_think-{think_lbl}_{file_id}.txt"
                    out_file.write_text(output_text + "\n", encoding="utf-8")

                    print(f"OK ({total_sec:.1f}s, {eval_rate:.2f} tok/s, out={len(output_text)}字, warn={warn_count})")
                    results.append(
                        BenchResult(
                            model=model,
                            think=think,
                            file_id=file_id,
                            category=cat,
                            input_chars=len(source_text),
                            output_chars=len(output_text),
                            total_sec=total_sec,
                            load_sec=load_sec,
                            prompt_eval_sec=prompt_eval_sec,
                            eval_sec=eval_sec,
                            prompt_tokens=prompt_tokens,
                            eval_tokens=eval_tokens,
                            eval_rate=eval_rate,
                            recheck_warnings=warn_count,
                            status="OK",
                            output_text=output_text,
                        )
                    )
                except (urllib.error.URLError, TimeoutError, Exception) as exc:
                    elapsed = time.perf_counter() - t0
                    print(f"ERROR ({elapsed:.1f}s): {exc}")
                    results.append(
                        BenchResult(
                            model=model,
                            think=think,
                            file_id=file_id,
                            category=cat,
                            input_chars=len(source_text),
                            output_chars=0,
                            total_sec=elapsed,
                            load_sec=0.0,
                            prompt_eval_sec=0.0,
                            eval_sec=0.0,
                            prompt_tokens=0,
                            eval_tokens=0,
                            eval_rate=0.0,
                            recheck_warnings=-1,
                            status="ERROR",
                            error_message=str(exc),
                        )
                    )

    csv_path, md_path = write_reports(results, args.output_dir)
    print("-" * 60)
    print(f"CSV レポート: {csv_path}")
    print(f"Markdown レポート: {md_path}")


if __name__ == "__main__":
    main()
