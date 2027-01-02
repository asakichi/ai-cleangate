"""配布ホワイトリスト整合・エンコーディング/改行規約・UI 禁止用語の一元回帰テスト."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BUNDLE_PS1 = PROJECT_ROOT / "scripts" / "cleangate-bundle.ps1"


def test_shell_unit_desktop_files_utf8_no_bom_lf() -> None:
    """全シェルスクリプト・systemd ユニット・.desktop ファイルが UTF-8(BOMなし)・LF 改行であること."""
    targets: list[Path] = [PROJECT_ROOT / "cleangate-install.sh"]
    for pattern in ("*.sh", "*.service", "*.desktop"):
        targets.extend(sorted((PROJECT_ROOT / "scripts").rglob(pattern)))

    assert len(targets) >= 20
    for path in targets:
        raw = path.read_bytes()
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"UTF-8 BOM detected: {rel}"
        assert b"\r\n" not in raw, f"CRLF detected: {rel}"
        raw.decode("utf-8")


def test_powershell_scripts_utf8_with_bom() -> None:
    """全 PowerShell スクリプト (.ps1) が UTF-8 BOM 付きで保存されていること."""
    ps1_files = sorted((PROJECT_ROOT / "scripts").glob("*.ps1"))
    if not ps1_files:
        return
    for path in ps1_files:
        raw = path.read_bytes()
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        assert raw.startswith(b"\xef\xbb\xbf"), f"Missing UTF-8 BOM in PowerShell script: {rel}"
        raw.decode("utf-8-sig")


def test_bundle_whitelist_covers_all_tests_and_kiosk_assets() -> None:
    """開発リポジトリ時に全テストモジュール・補助ドライバー・キオスク資産が cleangate-bundle.ps1 に登録済みであること."""
    if not BUNDLE_PS1.is_file():
        return
    bundle_text = BUNDLE_PS1.read_text(encoding="utf-8-sig")

    for py_path in sorted((PROJECT_ROOT / "tests").glob("*.py")):
        rel = py_path.relative_to(PROJECT_ROOT).as_posix()
        assert f'"{rel}"' in bundle_text, f"Unregistered test file in cleangate-bundle.ps1: {rel}"

    for kiosk_path in sorted((PROJECT_ROOT / "scripts" / "kiosk").iterdir()):
        if not kiosk_path.is_file():
            continue
        rel = kiosk_path.relative_to(PROJECT_ROOT).as_posix()
        assert f'"{rel}"' in bundle_text, f"Unregistered kiosk file in cleangate-bundle.ps1: {rel}"


def test_ui_and_src_forbidden_terms_absent() -> None:
    """UI・アプリコード全体に禁止用語「エアギャップ」および UI 内「パスフレーズ」が存在しないこと."""
    app_files = [
        PROJECT_ROOT / "app.py",
        *sorted((PROJECT_ROOT / "src").rglob("*.py")),
        *sorted((PROJECT_ROOT / "src" / "ui").rglob("*.css")),
        *sorted((PROJECT_ROOT / "src" / "ui").rglob("*.js")),
    ]
    for path in app_files:
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        assert "エアギャップ" not in text, f"Forbidden term 'エアギャップ' found in {rel}"

    ui_dir = PROJECT_ROOT / "src" / "ui"
    for path in sorted(ui_dir.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(PROJECT_ROOT).as_posix()
        assert "パスフレーズ" not in text, f"Forbidden UI term 'パスフレーズ' found in {rel}"
