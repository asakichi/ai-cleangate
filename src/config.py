"""AI CleanGate MVP 設定・ディレクトリ定義."""

from __future__ import annotations

import os
from pathlib import Path

# プロジェクトルート（src/ の親ディレクトリ）
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# 作業用 DATA ルート（環境変数 CLEANGATE_DATA_DIR で上書き可能）
DATA_ROOT = Path(os.environ.get("CLEANGATE_DATA_DIR", str(PROJECT_ROOT / "DATA")))

DIR_RAW = DATA_ROOT / "01_RawData"
DIR_PROCESSING = DATA_ROOT / "02_Processing"
DIR_ANONYMIZED = DATA_ROOT / "03_Anonymized"
DIR_CLEAN = DATA_ROOT / "04_CleanData"
DIR_ERROR = DATA_ROOT / "05_Error_Files"

# ローカル専用：監査ログ DB・対照表（USB には絶対に書き出さない）
AUDIT_DB_PATH = DIR_PROCESSING / "audit_log.db"
MAPPING_DIR = DIR_PROCESSING / "mappings"

# 地元辞書パス
LOCAL_DICT_PATH = PROJECT_ROOT / "config" / "local_dictionary.json"

# 対応拡張子（MVP 段階）
SUPPORTED_EXTENSIONS = {".txt", ".csv", ".docx", ".xlsx", ".pdf"}


def ensure_data_dirs() -> None:
    """DATA 配下の 5 フォルダと内部管理ディレクトリを作成する."""
    for d in (DIR_RAW, DIR_PROCESSING, DIR_ANONYMIZED, DIR_CLEAN, DIR_ERROR, MAPPING_DIR):
        d.mkdir(parents=True, exist_ok=True)


def find_usb_data_roots() -> list[Path]:
    """Ubuntu (/run/media/$USER/*, /media/$USER/*) 配下の USB DATA フォルダ候補を探索する."""
    user = os.environ.get("USER", "")
    candidates: list[Path] = []
    for base_str in (f"/run/media/{user}", f"/media/{user}"):
        base = Path(base_str)
        if not base.is_dir():
            continue
        for mount in sorted(base.iterdir()):
            if mount.is_dir():
                data_dir = mount / "DATA"
                if data_dir.is_dir():
                    candidates.append(data_dir)
                else:
                    # DATA フォルダがまだ無ければマウントルート自体も候補に含める
                    candidates.append(mount)
    return candidates
