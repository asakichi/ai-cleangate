"""AI CleanGate MVP 設定・ディレクトリ定義."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_VERSION = "0.5.0-mvp"
BUILD_TIMESTAMP = "2026-12-12 21:30 JST"

# プロジェクトルート（src/ の親ディレクトリ）
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 作業用 DATA ルート（環境変数 CLEANGATE_DATA_DIR で上書き可能）
DATA_ROOT = Path(os.environ.get("CLEANGATE_DATA_DIR", str(PROJECT_ROOT / "DATA")))

# 地元辞書パス
LOCAL_DICT_PATH = PROJECT_ROOT / "config" / "local_dictionary.json"

# プラン別監査ログ保持ポリシー設定（納品時固定・UI 変更不可）
PLAN_POLICY_PATH = PROJECT_ROOT / "config" / "plan_policy.json"

# 対応拡張子（MVP 段階）
SUPPORTED_EXTENSIONS = {".txt", ".csv", ".docx", ".xlsx", ".pdf"}

# USB 保存時の自動作成フォルダ名（フォルダ前提なし・自動生成）
USB_OUTPUT_DIRNAME = "安全化済み"
USB_ERROR_DIRNAME = "要確認_隔離"
USB_AUDIT_EXPORT_DIRNAME = "監査ログ_出力"
USB_DICT_EXPORT_DIRNAME = "辞書_出力"
USB_BACKUP_EXPORT_DIRNAME = "バックアップ_出力"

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

# 後方互換用定数
DIR_RAW = DEFAULT_PATHS.raw
DIR_PROCESSING = DEFAULT_PATHS.processing
DIR_ANONYMIZED = DEFAULT_PATHS.anonymized
DIR_CLEAN = DEFAULT_PATHS.clean
DIR_ERROR = DEFAULT_PATHS.error
MAPPING_DIR = DEFAULT_PATHS.mappings
AUDIT_DB_PATH = DEFAULT_PATHS.audit_db
LEGACY_AUDIT_DB_PATH = DEFAULT_PATHS.legacy_audit_db
DICTIONARY_DB_PATH = DEFAULT_PATHS.dictionary_db


def ensure_data_dirs() -> None:
    """既定の DATA 配下ディレクトリを作成する."""
    DEFAULT_PATHS.ensure_dirs()


def find_usb_mounts(*, require_writable: bool = True) -> list[Path]:
    """フォルダ構成を問わず、マウント中の USB ドライブ一覧を返す.

    環境変数 CLEANGATE_USB_ROOT が指定されている場合はそのディレクトリを優先する。
    require_writable=False を指定すると読み取り専用の更新 USB も検出対象に含める。
    """
    override = os.environ.get("CLEANGATE_USB_ROOT", "").strip()
    if override:
        override_path = Path(override)
        if override_path.is_dir():
            return [override_path]

    user = os.environ.get("USER", "")
    seen: set[Path] = set()
    candidates: list[Path] = []
    for base_str in (f"/run/media/{user}", f"/media/{user}"):
        base = Path(base_str)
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


def find_usb_data_roots() -> list[Path]:
    """後方互換用: Ubuntu (/run/media/$USER/*, /media/$USER/*) 配下の USB DATA フォルダ候補を探索する."""
    user = os.environ.get("USER", "")
    candidates: list[Path] = []
    for base_str in (f"/run/media/{user}", f"/media/{user}"):
        base = Path(base_str)
        if not base.is_dir():
            continue
        try:
            mounts = sorted(base.iterdir())
        except OSError:
            continue
        for mount in mounts:
            if mount.is_dir():
                data_dir = mount / "DATA"
                if data_dir.is_dir():
                    candidates.append(data_dir)
    return candidates
