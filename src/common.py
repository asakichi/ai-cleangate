"""AI CleanGate 共通インフラ基盤（時刻・操作者コンテキスト・SQLite接続・ハッシュ・ファイル出力・USB探索）.

複数モジュールに分散していた低レベル処理の単一信頼源（SSOT）。
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence, Set as AbstractSet
import contextlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import tempfile

from src.config import find_usb_mounts

JST = timezone(timedelta(hours=9))

# 日本語文書・Word・PDF で混入しやすいハイフン／ダッシュ類（〜・～ の波ダッシュは対象外）
HYPHEN_CHAR_CLASS = r"[-\u2010\u2011\u2012\u2013\u2014\u2015\u2212\u30fc\uff0d]"
HSPACE_CHAR_CLASS = r"[ \t\u3000]"
ZERO_DIGIT_CLASS = r"[0０]"

# 敬称チェック（rechecker.py / dictionary.py 共通 SSOT）
RECHECK_HONORIFIC_TERM_PATTERN = (
    r"[一-龥々]{1,5}(?:[ \u3000][一-龥々]{1,4})?[ \u3000]?(?:様|さん|氏|くん|ちゃん)"
)

# 日本の 47 都道府県名パターン（SSOT：.{2,3}県 による直前数字・空白の誤取り込みを防止）
JP_PREFECTURE_PATTERN = (
    r"(?:北海道|東京都|(?:京都|大阪)府|"
    r"(?:青森|岩手|宮城|秋田|山形|福島|茨城|栃木|群馬|埼玉|千葉|神奈川|"
    r"新潟|富山|石川|福井|山梨|長野|岐阜|静岡|愛知|三重|滋賀|兵庫|奈良|"
    r"和歌山|鳥取|島根|岡山|広島|山口|徳島|香川|愛媛|高知|福岡|佐賀|長崎|"
    r"熊本|大分|宮崎|鹿児島|沖縄)県)"
)


def format_anonymized_tag(entity_type: str, counter: int) -> str:
    """匿名化エンジンと要確認ジャンプ位置計算で共有する決定論的タグ形式（SSOT）."""
    return f"[{entity_type}_{int(counter):03d}]"


@dataclass(frozen=True)
class OperatorContext:
    """監査ログおよび各サービス呼び出しで共有する操作者情報."""

    operator_id: str = "SYSTEM"
    operator_name: str = "システム"
    operator_role: str = "system"

    def normalized(self) -> OperatorContext:
        """空文字を既定値（SYSTEM / システム / system）へ正規化したインスタンスを返す."""
        op_id = (self.operator_id or "SYSTEM").strip() or "SYSTEM"
        default_name = "システム" if op_id == "SYSTEM" else op_id
        op_name = (self.operator_name or default_name).strip() or default_name
        op_role = (self.operator_role or "system").strip() or "system"
        return OperatorContext(
            operator_id=op_id,
            operator_name=op_name,
            operator_role=op_role,
        )

    def as_kwargs(self) -> dict[str, str]:
        """既存のキーワード引数（operator_id / operator_name / operator_role）辞書へ展開する."""
        return {
            "operator_id": self.operator_id,
            "operator_name": self.operator_name,
            "operator_role": self.operator_role,
        }


def resolve_operator(
    operator: OperatorContext | None = None,
    *,
    operator_id: str = "",
    operator_name: str = "",
    operator_role: str = "",
    normalize: bool = True,
) -> OperatorContext:
    """OperatorContext または個別 3 引数から操作者情報を解決する（後方互換対応）."""
    ctx = (
        operator
        if operator is not None
        else OperatorContext(
            operator_id=operator_id,
            operator_name=operator_name,
            operator_role=operator_role,
        )
    )
    return ctx.normalized() if normalize else ctx


def now_jst(now: datetime | None = None) -> datetime:
    """現在時刻（または指定日時）を JST タイムゾーン付き datetime として返す."""
    if now is None:
        return datetime.now(JST)
    if now.tzinfo is None:
        return now.replace(tzinfo=JST)
    return now.astimezone(JST)


def format_iso(dt: datetime) -> str:
    """datetime を JST の ISO-8601（秒精度）文字列へ整形する."""
    return now_jst(dt).isoformat(timespec="seconds")


def now_jst_iso(now: datetime | None = None) -> str:
    """現在時刻（または指定日時）を JST の ISO-8601（秒精度）文字列で返す."""
    return format_iso(now_jst(now))


def parse_iso(value: str | None) -> datetime | None:
    """ISO-8601 文字列を JST datetime へ変換する。空値・不正形式時は None を返す."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=JST)
    return dt.astimezone(JST)


def parse_release_info_built_at_text(raw: str) -> datetime | None:
    """RELEASE_INFO.txt の Built At 値（秒省略 JST 形式含む）を JST datetime へ変換する."""
    cleaned = str(raw or "").strip()
    if not cleaned:
        return None
    normalized = cleaned
    if normalized.endswith(" JST"):
        normalized = normalized[:-4].strip() + "+09:00"
    # "2026-12-25 14:17:14 +09:00" -> "2026-12-25 14:17:14+09:00"
    normalized = re.sub(r"\s+([+-]\d{2}:?\d{2})$", r"\1", normalized)
    # Python 3.10 互換: 秒省略 "YYYY-MM-DD HH:MM+09:00" へ ":00" を補完
    normalized = re.sub(
        r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2})([+-]\d{2}:?\d{2})$",
        r"\1:00\2",
        normalized,
    )
    try:
        dt = datetime.fromisoformat(normalized)
        return now_jst(dt)
    except ValueError:
        pass
    for fmt in (
        "%Y-%m-%d %H:%M:%S%z",
        "%Y-%m-%d %H:%M%z",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
    ):
        try:
            dt = datetime.strptime(normalized, fmt)
            return now_jst(dt)
        except ValueError:
            continue
    return None


def normalize_newlines_lf(text: str) -> str:
    """CRLF / CR をすべて LF へ正規化する（SSOT）."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def decode_text_bytes(raw: bytes, *, source_name: str = "") -> tuple[str, str, bool]:
    """バイト列を UTF-8(BOM)/UTF-8/Shift-JIS(cp932) でデコードし (文字列, 文字コード名, 変換要否) を返す."""
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            return raw.decode("utf-8-sig"), "UTF-8 (BOMあり)", True
        except UnicodeDecodeError:
            pass

    for enc, label, converted in (
        ("utf-8", "UTF-8", False),
        ("cp932", "Shift-JIS", True),
    ):
        try:
            return raw.decode(enc), label, converted
        except UnicodeDecodeError:
            continue

    suffix = f": {source_name}" if source_name else ""
    raise ValueError(f"文字コードを判別できませんでした{suffix}")


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """バイト列を同一ディレクトリ一時ファイル＋fsync＋os.replace で原子的に書き出す."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as f:
            tmp_path = Path(f.name)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def connect_sqlite(
    db_path: Path,
    *,
    timeout: float = 5.0,
    manual_tx: bool = False,
) -> sqlite3.Connection:
    """WAL・外部キー・busy_timeout を統一設定した SQLite 接続を返す."""
    conn = sqlite3.connect(
        str(db_path),
        timeout=timeout,
        isolation_level=None if manual_tx else "",
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute(f"PRAGMA busy_timeout={int(timeout * 1000)};")
    return conn


@contextlib.contextmanager
def sqlite_immediate_tx(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """SQLite 接続上で BEGIN IMMEDIATE の原子的書き込みトランザクションを実行する."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    else:
        if conn.in_transaction:
            conn.execute("COMMIT")


def compute_file_sha256(path: Path) -> str:
    """ファイルの SHA-256（小文字 16 進 64 文字）をチャンク読み取りで算出する."""
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_bytes_sha256(data: bytes) -> str:
    """バイト列の SHA-256（小文字 16 進 64 文字）を算出する."""
    return hashlib.sha256(data).hexdigest()


def compute_text_sha256(text: str) -> str:
    """改行を LF へ正規化した UTF-8 テキストの SHA-256 を算出する."""
    return compute_bytes_sha256(normalize_newlines_lf(text).encode("utf-8"))


def parse_sha256_sidecar_text(content: str, *, source_name: str = "") -> str:
    """sha256sum -c 互換または単体ハッシュ文字列から 64 桁 hex を抽出・検証する."""
    stripped = content.strip()
    suffix = f": {source_name}" if source_name else ""
    if not stripped:
        raise ValueError(f".sha256 ファイルが空です{suffix}")
    token = stripped.splitlines()[0].strip().split()[0].lower()
    if len(token) != 64 or any(c not in "0123456789abcdef" for c in token):
        raise ValueError(f".sha256 ファイルの形式が不正です{suffix}")
    return token


def write_utf8_lf(path: Path, text: str) -> None:
    """UTF-8（BOMなし）・改行コード LF でテキストファイルを原子的に書き出す."""
    atomic_write_bytes(path, normalize_newlines_lf(text).encode("utf-8"))


def unique_path(dest_dir: Path, stem: str, suffix: str) -> Path:
    """出力先に同名ファイルが存在する場合は連番（_2, _3, ...）を付与して衝突を防ぐ."""
    base_dir = Path(dest_dir)
    candidate = base_dir / f"{stem}{suffix}"
    if not candidate.exists():
        return candidate
    idx = 2
    while True:
        candidate = base_dir / f"{stem}_{idx}{suffix}"
        if not candidate.exists():
            return candidate
        idx += 1


def unique_paired_paths(
    dest_dir: Path,
    stem: str,
    suffix_a: str,
    suffix_b: str,
    *,
    extra_suffixes: Sequence[str] = (),
) -> tuple[Path, Path]:
    """対になる 2 ファイル（＋付随サイドカー等）が常に同じ連番になるよう一括採番する."""
    base_dir = Path(dest_dir)
    all_suffixes = (suffix_a, suffix_b, *extra_suffixes)
    idx = 1
    while True:
        cur_stem = stem if idx == 1 else f"{stem}_{idx}"
        if not any((base_dir / f"{cur_stem}{suf}").exists() for suf in all_suffixes):
            return base_dir / f"{cur_stem}{suffix_a}", base_dir / f"{cur_stem}{suffix_b}"
        idx += 1


def iter_usb_candidate_files(
    *,
    subdirs: Sequence[str],
    suffixes: AbstractSet[str],
    usb_mounts: Sequence[Path] | None = None,
    reverse: bool = False,
) -> list[Path]:
    """マウント中 USB（読み取り専用含む）の対象サブディレクトリ配下から重複除外済みファイル一覧を返す."""
    mounts = list(find_usb_mounts(require_writable=False)) if usb_mounts is None else list(usb_mounts)
    normalized_suffixes = {s.lower() for s in suffixes}
    found: list[Path] = []
    seen: set[Path] = set()

    for mount in mounts:
        mount_path = Path(mount)
        for sub in subdirs:
            search_dir = mount_path / sub if sub else mount_path
            if not search_dir.is_dir():
                continue
            try:
                entries = sorted(search_dir.iterdir(), reverse=reverse)
            except OSError:
                continue
            for entry in entries:
                if not entry.is_file() or entry.suffix.lower() not in normalized_suffixes:
                    continue
                try:
                    resolved = entry.resolve()
                except OSError:
                    resolved = entry
                if resolved in seen:
                    continue
                seen.add(resolved)
                found.append(entry)
    return found
