"""AI CleanGate MVP 設定・ディレクトリ定義."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
import re

APP_VERSION = "1.47"
APP_BUILD_NUMBER = "2027010212"
BUILD_TIMESTAMP = "2027-01-02 17:04 JST"

# プロジェクトルート（src/ の親ディレクトリ）
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 作業用 DATA ルート（環境変数 CLEANGATE_DATA_DIR で上書き可能）
DATA_ROOT = Path(os.environ.get("CLEANGATE_DATA_DIR", str(PROJECT_ROOT / "DATA")))

# 地元辞書パス
LOCAL_DICT_PATH = PROJECT_ROOT / "config" / "local_dictionary.json"

# プラン別監査ログ保持ポリシー設定（納品時固定・UI 変更不可）
PLAN_POLICY_PATH = PROJECT_ROOT / "config" / "plan_policy.json"

# 隠し機能フラグ：管理者向けカスタム辞書カテゴリ管理
# （ファイル存在 ＋ JSON 内 "allow_custom_dictionary_categories": true の二重条件で有効化）
CUSTOM_DICT_CATEGORIES_FLAG_PATH = PROJECT_ROOT / "config" / ".custom_dict_categories"
CUSTOM_DICT_CATEGORIES_DEFAULT_MAX = 12
CUSTOM_DICT_CATEGORIES_HARD_MAX = 50

# 対応拡張子（MVP 段階）
SUPPORTED_EXTENSIONS = {".txt", ".csv", ".docx", ".xlsx", ".pdf"}

# USB 保存時の自動作成フォルダ名（フォルダ前提なし・自動生成）
USB_OUTPUT_DIRNAME = "安全化済み"
USB_ERROR_DIRNAME = "要確認_隔離"
USB_AUDIT_EXPORT_DIRNAME = "監査ログ_出力"
USB_DICT_EXPORT_DIRNAME = "辞書_出力"
USB_BACKUP_EXPORT_DIRNAME = "バックアップ_出力"

# USB 入力ファイル探索・元ファイル自動削除で常に除外するシステム／出力フォルダ名（SSOT）
USB_EXCLUDED_SCAN_DIRS: frozenset[str] = frozenset(
    {
        USB_OUTPUT_DIRNAME,
        USB_ERROR_DIRNAME,
        USB_AUDIT_EXPORT_DIRNAME,
        USB_DICT_EXPORT_DIRNAME,
        USB_BACKUP_EXPORT_DIRNAME,
        "辞書_更新",
        "UPDATE_DICT",
        "UPDATE",
        "04_CleanData",
        "05_Error_Files",
        "System Volume Information",
        "$RECYCLE.BIN",
    }
)

# オフライン時刻校正の許容年範囲（SSOT）
VALID_CLOCK_YEAR_MIN = 2020
VALID_CLOCK_YEAR_MAX = 2099

# 暗号化バックアップ・任意暗号化辞書のパスフレーズ長規定（案A①: 最低 12 文字以上）
MIN_PASSPHRASE_LENGTH = 12
MAX_PASSPHRASE_LENGTH = 256

# 無操作自動ロック時間（分：既定 3 分、管理者が 1〜10 分で変更可）
IDLE_TIMEOUT_DEFAULT_MINUTES = 3
IDLE_TIMEOUT_MIN_MINUTES = 1
IDLE_TIMEOUT_MAX_MINUTES = 10

# オフライン時刻防衛設定（audit_and_auth_spec.md §5）
CLOCK_FUTURE_JUMP_DAYS = 30
CLOCK_REMINDER_DAYS = 30
CLOCK_LARGE_ROLLBACK_SECONDS = 60
CLOCK_LARGE_DELTA_SECONDS = 86400
CLOCK_HELPER_PATH = Path("/usr/local/sbin/cleangate-set-time")
_DEFAULT_PRIVD_SOCKET_STR = "/run/cleangate-privd/control.sock"
PRIVD_SOCKET_PATH = Path(os.environ.get("CLEANGATE_PRIVD_SOCKET", _DEFAULT_PRIVD_SOCKET_STR))


def get_privd_socket_path() -> Path:
    """特権ヘルパーソケットパスを環境変数 CLEANGATE_PRIVD_SOCKET から動的解決する."""
    override = os.environ.get("CLEANGATE_PRIVD_SOCKET", "").strip()
    return Path(override) if override else Path(_DEFAULT_PRIVD_SOCKET_STR)
KIOSK_USB_MOUNT_BASE = Path("/run/cleangate-usb")
RELEASE_INFO_FILENAME = "RELEASE_INFO.txt"
LOCAL_RELEASE_INFO_PATH = PROJECT_ROOT / RELEASE_INFO_FILENAME


@dataclass(frozen=True)
class DataPaths:
    """DATA 配下の 5 フォルダおよび内部管理領域のパス群をカプセル化する."""

    root: Path

    @property
    def raw(self) -> Path:
        return self.root / "01_RawData"

    @property
    def processing(self) -> Path:
        return self.root / "02_Processing"

    @property
    def anonymized(self) -> Path:
        return self.root / "03_Anonymized"

    @property
    def clean(self) -> Path:
        return self.root / "04_CleanData"

    @property
    def error(self) -> Path:
        return self.root / "05_Error_Files"

    @property
    def mappings(self) -> Path:
        return self.processing / "mappings"

    @property
    def db_dir(self) -> Path:
        return self.root / "db"

    @property
    def dictionary_db(self) -> Path:
        return self.db_dir / "dictionary.db"

    @property
    def audit_db(self) -> Path:
        return self.db_dir / "audit.db"

    @property
    def pre_restore_backup_dir(self) -> Path:
        return self.db_dir / "_pre_restore_backups"

    @property
    def legacy_audit_db(self) -> Path:
        return self.processing / "audit_log.db"

    def ensure_dirs(self) -> None:
        """DATA 配下の 5 フォルダと内部管理ディレクトリ・永続 DB 領域を作成する."""
        for d in (
            self.raw,
            self.processing,
            self.anonymized,
            self.clean,
            self.error,
            self.mappings,
            self.db_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)


DEFAULT_PATHS = DataPaths(DATA_ROOT)

# 永続 DB パス定数
AUDIT_DB_PATH = DEFAULT_PATHS.audit_db
LEGACY_AUDIT_DB_PATH = DEFAULT_PATHS.legacy_audit_db
DICTIONARY_DB_PATH = DEFAULT_PATHS.dictionary_db


def read_release_info_field(
    release_info_path: Path,
    field_name: str,
) -> str | None:
    """RELEASE_INFO.txt から指定フィールド（例: 'Built At', 'Build No'）の値を取得する（SSOT）."""
    path = Path(release_info_path)
    if not path.is_file():
        return None
    pattern = re.compile(rf"^\s*{re.escape(field_name)}\s*:\s*(.+?)\s*$", re.IGNORECASE)
    try:
        content = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    for line in content.splitlines():
        m = pattern.match(line)
        if m and m.group(1).strip():
            return m.group(1).strip()
    return None


def get_build_timestamp(release_info_path: Path = LOCAL_RELEASE_INFO_PATH) -> str:
    """ローカル控え RELEASE_INFO.txt の Built At を動的取得し、未存在時は既定 BUILD_TIMESTAMP を返す."""
    val = read_release_info_field(release_info_path, "Built At")
    return val if val else BUILD_TIMESTAMP


def get_build_number(release_info_path: Path = LOCAL_RELEASE_INFO_PATH) -> str:
    """ローカル控え RELEASE_INFO.txt の Build No（YYYYMMDD+2桁）を動的取得し、未存在時は APP_BUILD_NUMBER を返す."""
    val = read_release_info_field(release_info_path, "Build No")
    if val and re.fullmatch(r"[0-9]{10}", val):
        return val
    return APP_BUILD_NUMBER


def format_app_version(release_info_path: Path = LOCAL_RELEASE_INFO_PATH) -> str:
    """アプリケーションのバージョン＋ビルド番号表記（例: Version 1.01 (Build 2026122701)）を返す."""
    return f"Version {APP_VERSION} (Build {get_build_number(release_info_path)})"


def resolve_custom_dict_categories_flag_path() -> Path:
    """カスタム辞書カテゴリ隠し機能フラグファイルのパスを返す（環境変数上書き対応）."""
    override = os.environ.get("CLEANGATE_CUSTOM_CATEGORIES_FLAG_PATH", "").strip()
    if override:
        return Path(override)
    return CUSTOM_DICT_CATEGORIES_FLAG_PATH


def load_custom_dict_categories_feature(
    flag_path: Path | None = None,
) -> tuple[bool, int]:
    """カスタム辞書カテゴリ管理の有効状態と追加上限数を返す.

    以下の二重条件を両方満たす場合のみ True を返す（それ以外は安全側 False）:
      1. 対象フラグファイル（既定: config/.custom_dict_categories）が存在すること
      2. ファイル内容が JSON オブジェクトであり、
         "allow_custom_dictionary_categories" が厳密に boolean True であること
    """
    path = Path(flag_path) if flag_path is not None else resolve_custom_dict_categories_flag_path()
    if not path.is_file():
        return False, CUSTOM_DICT_CATEGORIES_DEFAULT_MAX
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return False, CUSTOM_DICT_CATEGORIES_DEFAULT_MAX
    if not isinstance(raw, dict):
        return False, CUSTOM_DICT_CATEGORIES_DEFAULT_MAX
    if raw.get("allow_custom_dictionary_categories") is not True:
        return False, CUSTOM_DICT_CATEGORIES_DEFAULT_MAX

    max_val = raw.get("max_categories", CUSTOM_DICT_CATEGORIES_DEFAULT_MAX)
    if (
        isinstance(max_val, bool)
        or not isinstance(max_val, int)
        or not (1 <= max_val <= CUSTOM_DICT_CATEGORIES_HARD_MAX)
    ):
        max_val = CUSTOM_DICT_CATEGORIES_DEFAULT_MAX
    return True, max_val


def ensure_data_dirs() -> None:
    """既定の DATA 配下ディレクトリを作成する."""
    DEFAULT_PATHS.ensure_dirs()


def find_usb_mounts(*, require_writable: bool = True) -> list[Path]:
    """フォルダ構成を問わず、マウント中の USB ドライブ一覧を返す.

    環境変数 CLEANGATE_USB_ROOT が指定されている場合は単一 USB ディレクトリとして最優先する。
    環境変数 CLEANGATE_USB_MOUNT_BASE が指定されている場合はその配下の全マウントディレクトリを探索する。
    未指定時はキオスク自動マウント先（/run/cleangate-usb）および通常デスクトップ先（/run/media/$USER, /media/$USER）を探索する。
    require_writable=False を指定すると読み取り専用の更新 USB も検出対象に含める。
    """
    override = os.environ.get("CLEANGATE_USB_ROOT", "").strip()
    if override:
        override_path = Path(override)
        if override_path.is_dir():
            return [override_path]

    base_override = os.environ.get("CLEANGATE_USB_MOUNT_BASE", "").strip()
    if base_override:
        base_dirs: list[Path] = [Path(base_override)]
    else:
        user = os.environ.get("USER", "").strip()
        base_dirs = [KIOSK_USB_MOUNT_BASE]
        if user:
            base_dirs.extend([Path(f"/run/media/{user}"), Path(f"/media/{user}")])

    seen: set[Path] = set()
    candidates: list[Path] = []
    for base in base_dirs:
        if not base.is_dir():
            continue
        try:
            mounts = sorted(base.iterdir())
        except OSError:
            continue
        for mount in mounts:
            if not mount.is_dir() or mount.name.startswith("."):
                continue
            try:
                resolved = mount.resolve()
            except OSError:
                resolved = mount
            if resolved in seen:
                continue
            if (not require_writable) or os.access(mount, os.W_OK):
                seen.add(resolved)
                candidates.append(mount)
    return candidates
