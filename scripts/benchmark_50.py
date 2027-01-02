"""仕様書 8.2：50件日本語評価データセットによる定量測定スクリプト.

測定指標:
1. 検出漏れ率 (False Negative Rate: FNR)
2. 誤検出率 (False Positive Rate: FPR)
3. CPU 処理時間 (合計 / 平均 / 中央値 / p95)

Usage:
    python scripts/benchmark_50.py
"""

from __future__ import annotations

from collections.abc import Sequence
import json
import math
import statistics
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.anonymizer import JapaneseAnonymizer
from src.config import LOCAL_DICT_PATH
from src.rechecker import recheck_anonymized_text

DATASET_PATH = PROJECT_ROOT / "tests" / "eval_dataset_50.json"


def compute_p95(values: Sequence[float]) -> float:
    """Nearest-rank 法により第 95 パーセンタイル（p95）を算出する."""
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * 0.95) - 1))
    return float(ordered[idx])


def run_benchmark(score_threshold: float = 0.5) -> dict[str, object]:
    cases: list[dict[str, object]] = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    anonymizer = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=True)

    # ウォームアップ（初回モデルロードや正規表現コンパイルの揺らぎを除外）
    anonymizer.anonymize("ウォームアップ: 090-0000-0000", score_threshold=score_threshold)

    times_ms: list[float] = []
    total_chars = 0
    total_expected_pii = 0
    missed_pii = 0
    rescued_by_recheck = 0
    total_non_pii = 0
    false_positives = 0
    missed_details: list[dict[str, object]] = []
    fp_details: list[dict[str, object]] = []

    for case in cases:
        cid = str(case["id"])
        text = str(case["text"])
        expected_pii = [str(x) for x in case.get("expected_pii", [])]
        non_pii = [str(x) for x in case.get("non_pii", [])]

        total_chars += len(text)
        t0 = time.perf_counter()
        res = anonymizer.anonymize(text, score_threshold=score_threshold)
        warnings = recheck_anonymized_text(res.anonymized_text, anonymizer.dictionary)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        times_ms.append(elapsed_ms)

        # 検出漏れチェック（マスクされず匿名化後テキストに残存した個人情報）
        for pii in expected_pii:
            total_expected_pii += 1
            if pii in res.anonymized_text:
                missed_pii += 1
                caught_by_warn = any(pii in w.matched_text or w.matched_text in pii for w in warnings)
                if caught_by_warn:
                    rescued_by_recheck += 1
                missed_details.append(
                    {
                        "id": cid,
                        "pii": pii,
                        "caught_by_recheck": caught_by_warn,
                    }
                )

        # 誤検出チェック（非個人情報なのに消去・置換された語句）
        for safe_term in non_pii:
            total_non_pii += 1
            if safe_term not in res.anonymized_text:
                false_positives += 1
                fp_details.append({"id": cid, "term": safe_term})

    fnr = (missed_pii / total_expected_pii * 100.0) if total_expected_pii else 0.0
    effective_fnr = ((missed_pii - rescued_by_recheck) / total_expected_pii * 100.0) if total_expected_pii else 0.0
    fpr = (false_positives / total_non_pii * 100.0) if total_non_pii else 0.0
    total_ms = sum(times_ms)
    avg_ms = statistics.mean(times_ms) if times_ms else 0.0
    med_ms = statistics.median(times_ms) if times_ms else 0.0
    p95_ms = compute_p95(times_ms)

    return {
        "case_count": len(cases),
        "total_chars": total_chars,
        "engine_mode": anonymizer.engine_mode,
        "total_expected_pii": total_expected_pii,
        "missed_pii": missed_pii,
        "rescued_by_recheck": rescued_by_recheck,
        "fnr_percent": round(fnr, 2),
        "effective_fnr_percent": round(effective_fnr, 2),
        "total_non_pii": total_non_pii,
        "false_positives": false_positives,
        "fpr_percent": round(fpr, 2),
        "total_ms": round(total_ms, 2),
        "avg_ms": round(avg_ms, 2),
        "median_ms": round(med_ms, 2),
        "p95_ms": round(p95_ms, 2),
        "missed_details": missed_details,
        "fp_details": fp_details,
    }


def main() -> None:
    report = run_benchmark()
    print("=== AI CleanGate 50件定量評価レポート ===")
    print(f"評価件数           : {report['case_count']} 件 ({report['total_chars']} 文字)")
    print(f"動作エンジン       : {report['engine_mode']}")
    print(f"検出漏れ率 (FNR)   : {report['fnr_percent']}% ({report['missed_pii']} / {report['total_expected_pii']})")
    print(f"再検査後 実効漏れ率: {report['effective_fnr_percent']}% (再検査で {report['rescued_by_recheck']} 件を警告捕捉)")
    print(f"誤検出率 (FPR)     : {report['fpr_percent']}% ({report['false_positives']} / {report['total_non_pii']})")
    print(f"CPU 処理時間(合計) : {report['total_ms']} ms")
    print(f"CPU 処理時間(平均) : {report['avg_ms']} ms/件")
    print(f"CPU 処理時間(中央) : {report['median_ms']} ms/件")
    print(f"CPU 処理時間(p95)  : {report['p95_ms']} ms/件")

    if report["missed_details"]:
        print("\n[検出漏れ内訳 (先頭10件)]")
        for item in report["missed_details"][:10]:
            flag = "再検査で捕捉" if item["caught_by_recheck"] else "未捕捉"
            print(f"  - {item['id']}: {item['pii']} ({flag})")

    if report["fp_details"]:
        print("\n[誤検出内訳 (先頭10件)]")
        for item in report["fp_details"][:10]:
            print(f"  - {item['id']}: {item['term']}")


if __name__ == "__main__":
    main()
