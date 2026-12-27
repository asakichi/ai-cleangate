"""Phase 3: UI 純粋ロジック・CSS 外出し・監査分割ファサード・ビルド情報・配布同期テスト."""

from __future__ import annotations

import ast
from datetime import date
import io
from pathlib import Path
import zipfile

import app as app_mod
import src.audit_log as audit_log_mod
import src.audit_migration as audit_migration_mod
import src.audit_policy as audit_policy_mod
import src.audit_verify as audit_verify_mod
from src.auth import AuthUser
from src.clock_guard import ClockStatus, ReleaseFloorInfo
from src.config import (
    APP_BUILD_NUMBER,
    APP_VERSION,
    BUILD_TIMESTAMP,
    format_app_version,
    get_build_number,
    get_build_timestamp,
)
import src.ui.helpers as ui_helpers_mod
from src.ui.helpers import (
    NARROW_FIELD_COLUMNS,
    build_download_payload,
    container_align_kwargs,
    item_status,
    operator_kwargs,
    resolve_safe_clock_input_date,
    sanitize_uploaded_filename,
    sort_items,
    stage_uploaded_payloads,
)
from src.ui_components import (
    BRAND_APP_ICON_SVG_PATH,
    BRAND_FAVICON_PNG_PATH,
    BRAND_MARK_SVG_PATH,
    MINIMAL_CSS,
    MINIMAL_CSS_PATH,
    load_brand_app_icon_svg,
    load_brand_mark_svg,
    load_minimal_css,
    render_auth_hero,
    render_minimal_brand,
    resolve_page_icon,
)


def test_build_download_payload_single_and_zip() -> None:
    """単体ファイルは text/plain、複数ファイルは ZIP へ正しく構築されること."""
    single_name, single_bytes, single_mime = build_download_payload([("doc1.txt", b"hello\n")])
    assert single_name == "doc1.txt"
    assert single_bytes == b"hello\n"
    assert single_mime == "text/plain; charset=utf-8"

    zip_name, zip_bytes, zip_mime = build_download_payload(
        [("a.txt", "あいう\n".encode("utf-8")), ("b.txt", b"123\n")]
    )
    assert zip_name == "安全化済みファイル.zip"
    assert zip_mime == "application/zip"
    with zipfile.ZipFile(io.BytesIO(zip_bytes), mode="r") as zf:
        assert sorted(zf.namelist()) == ["a.txt", "b.txt"]
        assert zf.read("a.txt") == "あいう\n".encode("utf-8")
        assert zf.read("b.txt") == b"123\n"


def test_item_status_and_sort_items_priority() -> None:
    """warn → auto → done の優先順（警告あり確認済は done）および同順位のファイル名昇順を検証."""
    it_done = {"filename": "a_done.txt", "reviewed": True, "recheck_warnings": []}
    it_done_with_warn = {
        "filename": "z_done_warn.txt",
        "reviewed": True,
        "recheck_warnings": [{"rule": "JP_PHONE"}],
    }
    it_auto_b = {"filename": "b_auto.txt", "reviewed": False, "recheck_warnings": []}
    it_auto_a = {"filename": "a_auto.txt", "reviewed": False, "recheck_warnings": []}
    it_warn_b = {
        "filename": "z_warn.txt",
        "reviewed": False,
        "recheck_warnings": [{"rule": "JP_PHONE"}],
    }
    it_warn_a = {
        "filename": "a_warn.txt",
        "reviewed": False,
        "recheck_warnings": [{"rule": "LOCAL_DICT"}],
    }

    assert item_status(it_warn_a) == "warn"
    assert item_status(it_warn_b) == "warn"
    assert item_status(it_auto_a) == "auto"
    assert item_status(it_done) == "done"
    assert item_status(it_done_with_warn) == "done"

    ordered = sort_items([it_done_with_warn, it_done, it_auto_b, it_warn_b, it_auto_a, it_warn_a])
    assert [it["filename"] for it in ordered] == [
        "a_warn.txt",
        "z_warn.txt",
        "a_auto.txt",
        "b_auto.txt",
        "a_done.txt",
        "z_done_warn.txt",
    ]


def test_resolve_safe_clock_input_date_all_fallbacks(make_jst) -> None:
    """正常範囲・trusted_latest・release_floor・最終既定値 2026-01-01 の全分岐と app 互換を検証."""
    now_dt = make_jst(2026, 12, 25, 10, 0, 0)
    floor = ReleaseFloorInfo(
        built_at=make_jst(2026, 12, 20, 9, 0, 0),
        source_path=Path("RELEASE_INFO.txt"),
        source_kind="local",
    )

    def _status(*, trusted=None, rel_floor=None) -> ClockStatus:
        return ClockStatus(
            ok=False,
            now=now_dt,
            anomaly_kind="rollback",
            message="",
            trusted_latest=trusted,
            release_floor=rel_floor,
            last_check_or_adjust=None,
            last_check_or_adjust_action="",
            days_since_last_check=None,
            reminder_due=False,
            can_resolve_by_time_check=False,
        )

    # 1. 有効レンジ内はそのまま返却
    assert resolve_safe_clock_input_date(date(2026, 12, 25), _status()) == date(2026, 12, 25)
    # 2. 範囲外 → trusted_latest 優先
    assert (
        resolve_safe_clock_input_date(date(1970, 1, 1), _status(trusted=make_jst(2026, 12, 24), rel_floor=floor))
        == date(2026, 12, 24)
    )
    # 3. trusted_latest なし（または範囲外）→ release_floor
    assert (
        resolve_safe_clock_input_date(date(2105, 5, 1), _status(trusted=make_jst(1999, 1, 1), rel_floor=floor))
        == date(2026, 12, 20)
    )
    # 4. どちらもなし → 既定 2026-01-01
    assert resolve_safe_clock_input_date(date(1970, 1, 1), _status()) == date(2026, 1, 1)
    # 5. app._resolve_safe_clock_input_date 互換エイリアス
    assert app_mod._resolve_safe_clock_input_date is resolve_safe_clock_input_date


def test_sanitize_and_stage_uploaded_payloads_and_operator_kwargs() -> None:
    """アップロード名のパストラバーサル除去・一時書き出し自動掃除・operator_kwargs 変換を検証."""
    assert sanitize_uploaded_filename("../../etc/passwd", "fallback.json") == "passwd"
    assert sanitize_uploaded_filename(r"C:\evil\pack.json", "fallback.json") == "pack.json"
    assert sanitize_uploaded_filename("", "fallback.json") == "fallback.json"
    assert sanitize_uploaded_filename("..", "fallback.json") == "fallback.json"

    with stage_uploaded_payloads(
        [("../pack.json", b'{"a":1}'), ("pack.json.sha256", b"abcd")],
        prefix="cg_test_up_",
    ) as staged:
        assert len(staged) == 2
        assert staged[0].name == "pack.json"
        assert staged[1].name == "pack.json.sha256"
        assert staged[0].read_bytes() == b'{"a":1}'
        assert staged[1].read_bytes() == b"abcd"
        tmp_parent = staged[0].parent
        assert tmp_parent.is_dir()
    assert not tmp_parent.exists()

    user = AuthUser(
        operator_id="admin01",
        display_name="管理 太郎",
        role="admin",
        is_active=True,
        failed_attempts=0,
        locked_until="",
        created_at="",
        updated_at="",
    )
    assert operator_kwargs(user) == {
        "operator_id": "admin01",
        "operator_name": "管理 太郎",
        "operator_role": "admin",
    }


def test_minimal_css_externalized_and_cached() -> None:
    """src/ui/minimal.css からの外出し読込・デザインシステム・スピンボタン CSS・完全オフライン・禁止用語不在を検証."""
    assert MINIMAL_CSS_PATH.is_file()
    assert MINIMAL_CSS_PATH.name == "minimal.css"
    assert MINIMAL_CSS == load_minimal_css()
    assert MINIMAL_CSS.strip().startswith("<style>")
    assert MINIMAL_CSS.strip().endswith("</style>")
    assert ":root" in MINIMAL_CSS
    assert "--cg-primary" in MINIMAL_CSS
    assert ".cg-min-topbar" in MINIMAL_CSS
    assert ".cg-bcp-card" in MINIMAL_CSS
    assert "stFormSubmitButton" in MINIMAL_CSS
    assert "stPopoverButton" in MINIMAL_CSS
    assert "stNumberInputField" in MINIMAL_CSS
    assert "inner-spin-button" in MINIMAL_CSS
    assert "stNumberInputStepDown" in MINIMAL_CSS
    assert "http://" not in MINIMAL_CSS
    assert "https://" not in MINIMAL_CSS
    assert "エアギャップ" not in MINIMAL_CSS


def test_get_build_timestamp_and_audit_facade_and_bundle_whitelist(
    tmp_path: Path,
    terminal_factory,
    stores_factory,
    make_jst,
) -> None:
    """ビルド日時動的取得・audit_log 分割再エクスポート互換・conftest フィクスチャ・配布リスト同期を検証."""
    # 1. get_build_timestamp()
    assert get_build_timestamp(tmp_path / "missing_release.txt") == BUILD_TIMESTAMP
    rel_file = tmp_path / "RELEASE_INFO.txt"
    rel_file.write_text("Built At : 2026-12-26 01:30:00 +09:00\n", encoding="utf-8")
    assert get_build_timestamp(rel_file) == "2026-12-26 01:30:00 +09:00"
    broken_file = tmp_path / "BROKEN_INFO.txt"
    broken_file.write_text("Summary : no built line\n", encoding="utf-8")
    assert get_build_timestamp(broken_file) == BUILD_TIMESTAMP

    # 2. audit_log ファサード再エクスポート同一性
    assert audit_log_mod.PlanPolicy is audit_policy_mod.PlanPolicy
    assert audit_log_mod.load_plan_policy is audit_policy_mod.load_plan_policy
    assert audit_log_mod.resolve_export_date_range is audit_policy_mod.resolve_export_date_range
    assert audit_log_mod.LEGACY_MARKER == audit_migration_mod.LEGACY_MARKER
    assert audit_log_mod.compute_entry_hash is audit_verify_mod.compute_entry_hash
    assert audit_log_mod.verify_audit_rows is audit_verify_mod.verify_audit_rows
    assert audit_log_mod.AuditVerificationResult is audit_verify_mod.AuditVerificationResult
    assert audit_log_mod.AuditExportResult is audit_verify_mod.AuditExportResult

    # 3. conftest フィクスチャ疎通
    env = terminal_factory(tmp_path / "term", create_default_users=True, initial_time=make_jst(2026, 12, 1, 9, 0))
    assert env.auth.has_any_active_admin() is True
    assert env.usb.is_dir()
    logger, auth = stores_factory(tmp_path / "stores")
    assert auth.has_any_active_admin() is True
    assert logger.verify_chain(record_audit=False).ok is True

    # 4. cleangate-bundle.ps1 配布ホワイトリスト同期（開発リポジトリのみ検証）
    root = Path(__file__).resolve().parent.parent
    bundle_path = root / "scripts" / "cleangate-bundle.ps1"
    if bundle_path.is_file() or (root / ".git").exists():
        bundle_text = bundle_path.read_text(encoding="utf-8")
        assert '"src"' in bundle_text
        assert '"tests/conftest.py"' in bundle_text
        assert '"tests/test_ui_helpers.py"' in bundle_text


def test_narrow_field_columns_centered_and_dict_tab_unrestricted() -> None:
    """幅狭化対象タブの入力列が中央配置（左右対称 48%）であり、地元辞書タブ用の幅制限定数が存在しないこと."""
    assert len(NARROW_FIELD_COLUMNS) == 3
    left, center, right = NARROW_FIELD_COLUMNS
    assert left == right
    assert abs((left + center + right) - 10.0) < 1e-9
    assert center == 4.8
    assert not hasattr(ui_helpers_mod, "DICT_TAB_COLUMNS")


def test_no_stretched_buttons_across_all_ui_screens() -> None:
    """全画面の button / form_submit_button / download_button / popover で強制幅拡張を行わないこと."""
    root = Path(__file__).resolve().parent.parent
    files = [root / "app.py"] + sorted((root / "src").rglob("*.py"))
    button_calls = {"button", "form_submit_button", "download_button", "popover"}
    total_buttons = 0
    stretched: list[str] = []

    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (
                isinstance(func, ast.Attribute)
                and isinstance(func.value, ast.Name)
                and func.value.id == "st"
                and func.attr in button_calls
            ):
                continue
            total_buttons += 1
            for kw in node.keywords:
                if kw.arg == "use_container_width" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    stretched.append(f"{path.relative_to(root)}:{node.lineno} (use_container_width=True)")
                if kw.arg == "width" and isinstance(kw.value, ast.Constant) and kw.value.value == "stretch":
                    stretched.append(f"{path.relative_to(root)}:{node.lineno} (width='stretch')")

    assert total_buttons >= 40
    assert stretched == [], f"Stretched buttons found: {stretched}"

    # container_align_kwargs が現在の Streamlit シグネチャと整合し、旧シグネチャでも安全にフォールバックすること
    kwargs = container_align_kwargs(horizontal=True, horizontal_alignment="center", vertical_alignment="center")
    assert isinstance(kwargs, dict)
    orig_container = ui_helpers_mod.st.container
    try:
        ui_helpers_mod.st.container = lambda *, border=None: None  # type: ignore[assignment]
        assert container_align_kwargs(horizontal=True, horizontal_alignment="right") == {}
    finally:
        ui_helpers_mod.st.container = orig_container  # type: ignore[assignment]


def test_official_brand_logo_assets_and_rendering(tmp_path: Path) -> None:
    """トップバー・認証ヒーロー・favicon・Ubuntuデスクトップ定義が公式 AI CleanGate ロゴを使用していること."""
    assert BRAND_MARK_SVG_PATH.is_file()
    assert BRAND_APP_ICON_SVG_PATH.is_file()
    assert BRAND_FAVICON_PNG_PATH.is_file()

    mark_svg = load_brand_mark_svg()
    app_icon_svg = load_brand_app_icon_svg()
    assert "<svg" in mark_svg and "#125440" in mark_svg and "#D93848" in mark_svg
    assert "<svg" in app_icon_svg and "#125440" in app_icon_svg and "#D93848" in app_icon_svg

    assert resolve_page_icon() == BRAND_FAVICON_PNG_PATH
    assert resolve_page_icon(tmp_path / "missing.png") == "🛡️"

    brand_html = render_minimal_brand(is_isolated=True)
    assert mark_svg in brand_html
    assert "cg-min-brand-ai" in brand_html
    assert "CleanGate" in brand_html

    hero_html = render_auth_hero("ユーザーログイン", "PIN を入力してください。")
    assert app_icon_svg in hero_html

    root = Path(__file__).resolve().parent.parent
    desktop_raw = (root / "scripts" / "desktop" / "cleangate-ui.desktop").read_bytes()
    assert b"\r\n" not in desktop_raw
    desktop_text = desktop_raw.decode("utf-8")
    assert "Icon=/home/$USER/ai-cleangate/assets/brand/cleangate-app-icon-green-256.png" in desktop_text


def test_app_version_build_number_and_bump_script(tmp_path: Path) -> None:
    """Version 1.01・ビルド番号（YYYYMMDD+2桁）・RELEASE_INFO連動・自動カウントアップを検証."""
    import importlib.util
    import re
    from src.ui_components import render_app_footer

    assert re.fullmatch(r"[0-9]+\.[0-9]{2}", APP_VERSION)
    assert tuple(int(p) for p in APP_VERSION.split(".")) >= (1, 1)
    assert re.fullmatch(r"[0-9]{10}", APP_BUILD_NUMBER)

    # RELEASE_INFO.txt 未存在・破損時は APP_BUILD_NUMBER にフォールバック、正常時は Build No を優先
    assert get_build_number(tmp_path / "missing.txt") == APP_BUILD_NUMBER
    assert format_app_version(tmp_path / "missing.txt") == f"Version {APP_VERSION} (Build {APP_BUILD_NUMBER})"

    rel_file = tmp_path / "RELEASE_INFO.txt"
    rel_file.write_text("Version  : 1.01\nBuild No : 2026122803\n", encoding="utf-8")
    assert get_build_number(rel_file) == "2026122803"
    assert format_app_version(rel_file) == f"Version {APP_VERSION} (Build 2026122803)"

    bad_rel = tmp_path / "BAD_INFO.txt"
    bad_rel.write_text("Build No : invalid\n", encoding="utf-8")
    assert get_build_number(bad_rel) == APP_BUILD_NUMBER

    footer_html = render_app_footer(format_app_version(tmp_path / "missing.txt"))
    assert "cg-app-footer" in footer_html
    assert f"Version {APP_VERSION} (Build {APP_BUILD_NUMBER})" in footer_html

    # 開発リポジトリのみ scripts/bump_version.py のカウントアップ挙動を検証
    root = Path(__file__).resolve().parent.parent
    bump_path = root / "scripts" / "bump_version.py"
    if bump_path.is_file():
        spec = importlib.util.spec_from_file_location("bump_version_mod", bump_path)
        assert spec is not None and spec.loader is not None
        bump_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bump_mod)

        assert bump_mod.bump_version_str("1.01") == "1.02"
        assert bump_mod.bump_version_str("1.99") == "2.00"
        assert bump_mod.bump_build_number("2026122701", "20261227") == "2026122702"
        assert bump_mod.bump_build_number("2026122709", "20261228") == "2026122801"

        tmp_cfg = tmp_path / "config.py"
        tmp_cfg.write_text(
            'APP_VERSION = "1.01"\nAPP_BUILD_NUMBER = "2026122701"\nBUILD_TIMESTAMP = "2026-12-27 22:38 JST"\n',
            encoding="utf-8",
        )
        # dry-run はファイルを変更しない
        old_v, new_v, old_b, new_b = bump_mod.bump_config_file(tmp_cfg, date_yyyymmdd="20261227", dry_run=True)
        assert (old_v, new_v, old_b, new_b) == ("1.01", "1.02", "2026122701", "2026122702")
        assert 'APP_VERSION = "1.01"' in tmp_cfg.read_text(encoding="utf-8")

        # 同日更新: 1.01 -> 1.02, 2026122701 -> 2026122702
        bump_mod.bump_config_file(tmp_cfg, date_yyyymmdd="20261227", dry_run=False)
        txt1 = tmp_cfg.read_text(encoding="utf-8")
        assert 'APP_VERSION = "1.02"' in txt1
        assert 'APP_BUILD_NUMBER = "2026122702"' in txt1

        # 翌日更新: 1.02 -> 1.03, 2026122702 -> 2026122801
        bump_mod.bump_config_file(tmp_cfg, date_yyyymmdd="20261228", dry_run=False)
        txt2 = tmp_cfg.read_text(encoding="utf-8")
        assert 'APP_VERSION = "1.03"' in txt2
        assert 'APP_BUILD_NUMBER = "2026122801"' in txt2


def test_powershell_scripts_dual_compatible_5x_and_7x() -> None:
    """PowerShell スクリプトとバッチランチャーが PowerShell 5.1 / 7.x 両対応の要件を満たすこと."""
    root = Path(__file__).resolve().parent.parent
    bundle_ps1 = root / "scripts" / "cleangate-bundle.ps1"
    bundle_bat = root / "cleangate-bundle.bat"
    if not bundle_ps1.is_file():
        return

    # 1. 日本語を含む .ps1 が PowerShell 5.1 でも文字化けしない UTF-8 BOM 付きであること
    raw = bundle_ps1.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "cleangate-bundle.ps1 must keep UTF-8 BOM for PowerShell 5.1"
    text = raw.decode("utf-8-sig")

    # 2. PowerShell 5.1 / 7.x 両対応の必須ガードが入っていること
    assert "#Requires -Version 5.1" in text
    assert "PSNativeCommandUseErrorActionPreference" in text
    assert "[System.IO.DriveInfo]::GetDrives()" in text
    assert "Get-Volume" not in text
    assert "[System.Globalization.CultureInfo]::InvariantCulture" in text

    # 3. ランチャー bat が pwsh (7.x) と powershell (5.1) の両方をサポートしていること
    if bundle_bat.is_file():
        bat_text = bundle_bat.read_text(encoding="ascii")
        assert "pwsh" in bat_text
        assert "powershell" in bat_text
