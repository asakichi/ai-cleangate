"""Streamlit UI 実画面スモークテスト（streamlit.testing.v1.AppTest による隔離実行）.

src/pipeline.py 等の既定引数（DEFAULT_PATHS）を本番 DATA/ から完全に切り離すため、
独立した子プロセスで tests/_ui_smoke_driver.py を実行し、
初回管理者セットアップ → メイン作業画面 → 2 ペイン確認 → 設定モーダル → ロック → 再ログイン
の実画面遷移をブラウザ不要・完全オフラインで検証する。
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DRIVER_PATH = Path(__file__).resolve().parent / "_ui_smoke_driver.py"


def test_streamlit_app_ui_smoke_isolated_lifecycle(tmp_path: Path) -> None:
    """隔離された一時 DATA/USB 環境で app.py の実画面ライフサイクルが例外なく完走することを検証する."""
    assert DRIVER_PATH.is_file(), f"Smoke driver missing: {DRIVER_PATH}"
    tmp_data = tmp_path / "DATA"
    tmp_usb = tmp_path / "USB"
    tmp_usb.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env["CLEANGATE_DATA_DIR"] = str(tmp_data)
    env["CLEANGATE_USB_ROOT"] = str(tmp_usb)
    env["CLEANGATE_CUSTOM_CATEGORIES_FLAG_PATH"] = str(tmp_path / ".custom_dict_categories")
    # 実機 Ubuntu（cleangate-privd 稼働中・root 実行等）でも本番ソケットへ接続せず完全隔離する
    env["CLEANGATE_PRIVD_SOCKET"] = str(tmp_path / "nonexistent-privd.sock")
    env["PYTHONUTF8"] = "1"

    proc = subprocess.run(
        [sys.executable, str(DRIVER_PATH), str(PROJECT_ROOT)],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert proc.returncode == 0, (
        f"AppTest smoke failed (code={proc.returncode})\n"
        f"--- STDOUT ---\n{proc.stdout}\n"
        f"--- STDERR ---\n{proc.stderr}"
    )
    assert "use_container_width" not in proc.stderr, (
        f"Unexpected deprecated use_container_width warning in stderr:\n{proc.stderr}"
    )
    assert "st.components.v1.html" not in proc.stderr, (
        f"Unexpected deprecated st.components.v1.html warning in stderr:\n{proc.stderr}"
    )
    assert "UI_APPTEST_SMOKE_OK" in proc.stdout
    assert (tmp_data / "db" / "audit.db").is_file()
    assert (tmp_data / "db" / "dictionary.db").is_file()
