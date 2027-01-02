"""育成辞書 SQLite 大量語句パフォーマンスベンチマーク（500〜10,000 語）."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import tempfile
import time

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.dictionary import (
    LocalDictionary,
    build_flat_regex,
    compute_normalized_dictionary_sha256,
)


def _generate_diverse_terms(count: int) -> dict[str, list[str]]:
    """先頭文字の重複が少ない多様な日本語固有名詞（職員名・取引先企業名想定）を生成する."""
    surnames = [
        "佐藤", "鈴木", "高橋", "田中", "伊藤", "渡辺", "山本", "中村", "小林", "加藤",
        "吉田", "山田", "佐々木", "山口", "松本", "井上", "木村", "林", "斎藤", "清水",
        "山崎", "森", "池田", "橋本", "阿部", "石川", "山下", "中島", "石井", "小川",
        "前田", "岡田", "長谷川", "藤田", "後藤", "近藤", "村上", "遠藤", "青木", "坂本",
        "斉藤", "福田", "太田", "西村", "藤井", "金子", "岡本", "藤原", "中野", "三浦",
        "原田", "中川", "松田", "竹内", "小野", "田村", "中山", "和田", "石田", "森田",
        "上田", "原", "内田", "柴田", "酒井", "宮崎", "横山", "高木", "安藤", "宮本",
        "大野", "小島", "谷口", "今井", "工藤", "高田", "増田", "丸山", "杉山", "村田",
        "大塚", "新井", "小山", "平野", "藤本", "河野", "上野", "野口", "武田", "松井",
        "千葉", "岩崎", "菅原", "木下", "久保", "佐野", "野村", "松尾", "市川", "菊地",
    ]
    given = [
        "太郎", "花子", "一郎", "美咲", "健太", "陽子", "大輔", "真由美", "翔太", "結衣",
        "直樹", "恵子", "拓海", "彩香", "雄大", "優子", "誠", "智子", "浩二", "明美",
        "和也", "久美子", "剛", "千尋", "隆", "奈々", "学", "愛", "亮", "瞳",
        "翼", "桜", "蓮", "葵", "悠斗", "凛", "湊", "紬", "陽翔", "芽依",
        "商事", "工業", "建設", "電機", "運輸", "物産", "製薬", "食品", "不動産", "総研",
    ]
    cats = ["PERSON", "LOCAL_ORG", "LOCAL_FACILITY"]
    out: dict[str, list[str]] = {c: [] for c in cats}
    for i in range(count):
        cat = cats[i % len(cats)]
        s = surnames[i % len(surnames)]
        g = given[(i // len(surnames)) % len(given)]
        seq = i // (len(surnames) * len(given))
        term = f"{s}{g}" if seq == 0 else f"{s}{g}{seq}"
        out[cat].append(term)
    return out


def _generate_terms(count: int) -> dict[str, list[str]]:
    """現実的な日本語固有名詞（共通接頭辞を含む施設・企業・地域・人名）を生成する."""
    prefixes = [
        "宝塚", "西宮", "伊丹", "川西", "尼崎", "芦屋", "三田", "神戸", "大阪", "京都",
        "中央", "第一", "第二", "さくら", "ひまわり", "みどり", "あおば", "みなみ", "きた", "しん",
    ]
    suffixes = {
        "LOCAL_FACILITY": ["市役所", "市民病院", "総合病院", "クリニック", "小学校", "中学校", "児童館", "介護センター", "駅", "図書館"],
        "LOCAL_ORG": ["社会福祉協議会", "商工会議所", "株式会社", "有限会社", "合同会社", "協同組合", "信用金庫", "労働組合", "法人会", "NPOセンター"],
        "LOCAL_AREA": ["本町", "栄町", "南口", "北口", "旭町", "緑丘", "清荒神", "逆瀬川", "仁川", "売布"],
    }
    cats = list(suffixes.keys())
    out: dict[str, list[str]] = {c: [] for c in cats}
    for i in range(count):
        cat = cats[i % len(cats)]
        pref = prefixes[(i // len(cats)) % len(prefixes)]
        suf = suffixes[cat][(i // (len(cats) * len(prefixes))) % len(suffixes[cat])]
        seq = i // (len(cats) * len(prefixes) * len(suffixes[cat]))
        term = f"{pref}{suf}" if seq == 0 else f"{pref}{seq}丁目{suf}"
        out[cat].append(term)
    return out


def _build_document(sample_terms: list[str], target_chars: int = 10000) -> str:
    """約 10,000 文字の日本語業務テキスト（辞書ヒット語句を適度に混在）を生成する."""
    base_paragraph = (
        "本日の定例相談業務において、関係機関との連携および進捗確認を実施した。"
        "来週の打ち合わせでは対象資料の整理と確認手順の見直しを行う予定である。"
        "なお、連絡窓口は{t1}および{t2}と共有済みであり、次回会場は{t3}とする。\n"
    )
    chunks: list[str] = []
    idx = 0
    total = 0
    n = len(sample_terms)
    while total < target_chars:
        p = base_paragraph.format(
            t1=sample_terms[idx % n],
            t2=sample_terms[(idx + 7) % n],
            t3=sample_terms[(idx + 13) % n],
        )
        chunks.append(p)
        total += len(p)
        idx += 1
    return "".join(chunks)[:target_chars]


def sample_uniform_terms(all_terms: list[str], limit: int = 50) -> list[str]:
    """辞書全体から先頭偏りなく均等間隔でサンプル語句を抽出する."""
    if not all_terms or limit <= 0:
        return []
    if len(all_terms) <= limit:
        return list(all_terms)
    step = len(all_terms) / limit
    return [all_terms[min(len(all_terms) - 1, int(i * step))] for i in range(limit)]


def run_benchmark(
    sizes: list[int],
    *,
    doc_chars: int = 10000,
    repeat: int = 5,
    mode: str = "shared_prefix",
) -> None:
    label = "共通接頭辞多め（地域・施設）" if mode == "shared_prefix" else "高多様性（人名・取引先100姓）"
    print(f"\n=== AI CleanGate 育成辞書ベンチマーク [{label}]（文書長={doc_chars:,}文字, 平均{repeat}回） ===")
    print(
        f"{'語句数':>8} | {'DB読込+Trie(ms)':>15} | {'Flat検索(ms)':>12} | "
        f"{'Trie検索(ms)':>12} | {'高速化倍率':>10} | {'SHA256単体(ms)':>14} | {'一致確認':>8}"
    )
    print("-" * 98)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        for size in sizes:
            terms_by_cat = _generate_terms(size) if mode == "shared_prefix" else _generate_diverse_terms(size)
            all_terms = [t for ts in terms_by_cat.values() for t in ts]
            doc = _build_document(sample_uniform_terms(all_terms, limit=50), target_chars=doc_chars)

            db_path = tmp_dir / f"dict_{mode}_{size}.db"
            ld = LocalDictionary(db_path, seed_json_path=None)
            ld.import_dictionary_pack(
                {
                    "pack_id": f"bench_{size}",
                    "pack_name": f"bench_{size}",
                    "pack_type": "vendor_master",
                    "version": "1.0",
                    "categories": terms_by_cat,
                },
                imported_by="BENCH",
            )

            # 1. DB 読込 + Trie コンパイル時間
            t0 = time.perf_counter()
            ld.reload()
            reload_ms = (time.perf_counter() - t0) * 1000.0

            # 2. Flat 正規表現コンパイル + 検索時間
            flat_patterns = {cat: build_flat_regex(ts) for cat, ts in ld.categories.items() if ts}
            t_flat_start = time.perf_counter()
            flat_hits: list[tuple[str, int, int, str]] = []
            for r in range(repeat):
                hits = []
                for cat, pat in flat_patterns.items():
                    for m in pat.finditer(doc):
                        hits.append((cat, m.start(), m.end(), m.group(0)))
                if r == 0:
                    flat_hits = hits
            flat_ms = ((time.perf_counter() - t_flat_start) / repeat) * 1000.0

            # 3. Trie 正規表現検索時間
            trie_patterns = ld.compiled_patterns()
            t_trie_start = time.perf_counter()
            trie_hits: list[tuple[str, int, int, str]] = []
            for r in range(repeat):
                hits = []
                for cat, pat in trie_patterns.items():
                    for m in pat.finditer(doc):
                        hits.append((cat, m.start(), m.end(), m.group(0)))
                if r == 0:
                    trie_hits = hits
            trie_ms = ((time.perf_counter() - t_trie_start) / repeat) * 1000.0

            # 4. 正規化 SHA-256 算出単体時間
            pairs = [(cat, t) for cat, ts in ld.categories.items() for t in ts]
            t_sha = time.perf_counter()
            digest = compute_normalized_dictionary_sha256(pairs)
            sha_ms = (time.perf_counter() - t_sha) * 1000.0
            assert digest == ld.dictionary_sha256

            exact_match = sorted(flat_hits) == sorted(trie_hits)
            speedup = flat_ms / trie_ms if trie_ms > 0 else 0.0
            print(
                f"{size:>8,} | {reload_ms:>15.2f} | {flat_ms:>12.2f} | "
                f"{trie_ms:>12.2f} | {speedup:>9.1f}x | {sha_ms:>14.2f} | "
                f"{'OK' if exact_match else 'MISMATCH':>8}"
            )
            if not exact_match:
                raise AssertionError(f"Flat と Trie の検出結果が不一致 (mode={mode}, size={size})")


def main() -> None:
    parser = argparse.ArgumentParser(description="育成辞書 SQLite 大量語句ベンチマーク")
    parser.add_argument(
        "--sizes",
        type=int,
        nargs="+",
        default=[500, 1000, 3000, 5000, 10000],
        help="計測する辞書語句数リスト",
    )
    parser.add_argument("--doc-chars", type=int, default=10000, help="テスト文書長（文字数）")
    parser.add_argument("--repeat", type=int, default=5, help="検索時間の平均回数")
    args = parser.parse_args()
    run_benchmark(args.sizes, doc_chars=args.doc_chars, repeat=args.repeat, mode="shared_prefix")
    run_benchmark(args.sizes, doc_chars=args.doc_chars, repeat=args.repeat, mode="diverse_prefix")


if __name__ == "__main__":
    main()
