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
    dataframe_stretch_kwargs,
    item_status,
    operator_kwargs,
    render_hidden_html_script,
    resolve_safe_clock_input_date,
    sanitize_uploaded_filename,
    sort_items,
    stage_uploaded_payloads,
    summarize_pending_counts,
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
    """投入時の要確認先頭＋ファイル名昇順を維持し、確認未／済で並び順が変わらないことを検証."""
    it_done = {"filename": "a_done.txt", "reviewed": True, "recheck_warnings": [], "initial_warn": False}
    it_done_with_warn = {
        "filename": "z_done_warn.txt",
        "reviewed": True,
        "recheck_warnings": [{"rule": "JP_PHONE"}],
        "initial_warn": True,
    }
    it_auto_b = {"filename": "b_auto.txt", "reviewed": False, "recheck_warnings": [], "initial_warn": False}
    it_auto_a = {"filename": "a_auto.txt", "reviewed": False, "recheck_warnings": [], "initial_warn": False}
    it_warn_b = {
        "filename": "z_warn.txt",
        "reviewed": False,
        "recheck_warnings": [{"rule": "JP_PHONE"}],
        "initial_warn": True,
    }
    it_warn_a = {
        "filename": "a_warn.txt",
        "reviewed": False,
        "recheck_warnings": [{"rule": "LOCAL_DICT"}],
        "initial_warn": True,
    }

    assert item_status(it_warn_a) == "warn"
    assert item_status(it_warn_b) == "warn"
    assert item_status(it_auto_a) == "auto"
    assert item_status(it_done) == "done"
    assert item_status(it_done_with_warn) == "done"

    ordered = sort_items([it_done_with_warn, it_done, it_auto_b, it_warn_b, it_auto_a, it_warn_a])
    expected_names = [
        "a_warn.txt",
        "z_done_warn.txt",
        "z_warn.txt",
        "a_auto.txt",
        "a_done.txt",
        "b_auto.txt",
    ]
    assert [it["filename"] for it in ordered] == expected_names

    # 要確認・自動チェック済のいずれを確認済にしても、並び順が一切変わらないこと（空間記憶保護）
    it_warn_a["recheck_warnings"] = []
    it_warn_a["reviewed"] = True
    it_auto_a["reviewed"] = True
    assert [it["filename"] for it in sort_items(ordered)] == expected_names

    # 100件すべて自動チェック済みのあと 1件目視確認しても、自動チェック済は 100件のまま・確認済が 1件になること
    hundred_items = [
        {"filename": f"f_{i:03d}.txt", "reviewed": False, "recheck_warnings": [], "initial_warn": False}
        for i in range(100)
    ]
    assert summarize_pending_counts(hundred_items) == (100, 0, 100, 0)
    hundred_items[0]["reviewed"] = True
    assert summarize_pending_counts(hundred_items) == (100, 0, 100, 1)
    assert sort_items(hundred_items)[0]["filename"] == "f_000.txt"

    # 要確認・自動チェック済・確認済が混在していても独立軸で正しく集計されること
    assert summarize_pending_counts(ordered) == (6, 1, 5, 4)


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
        excluded_local_dirs = (
            "docs/KIOSK_PREP_REPORT/",
            "docs/KIOSK_SETUP_REPORT/",
            "tests/営業報告書/",
            "tests/就労支援記録/",
            "tests/日報/",
        )
        assert '"tests"' not in bundle_text
        for rel_dir in excluded_local_dirs:
            assert rel_dir.rstrip("/") not in bundle_text, f"Local-only dir leaked into bundle script: {rel_dir}"
        gitignore_path = root / ".gitignore"
        if gitignore_path.is_file():
            gi_lines = {ln.strip() for ln in gitignore_path.read_text(encoding="utf-8").splitlines()}
            for rel_dir in excluded_local_dirs:
                assert rel_dir in gi_lines, f"Missing from .gitignore: {rel_dir}"


def test_narrow_field_columns_centered_and_dict_tab_unrestricted() -> None:
    """管理モーダル内フォーム列が左右対称中央配置（76%）であり、地元辞書タブ用の幅制限定数が存在しないこと."""
    assert len(NARROW_FIELD_COLUMNS) == 3
    left, center, right = NARROW_FIELD_COLUMNS
    assert left == right
    assert abs((left + center + right) - 10.0) < 1e-9
    assert center == 7.6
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

    assert total_buttons >= 35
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

    # dataframe_stretch_kwargs / render_hidden_html_script の新旧 Streamlit 互換と直接非推奨呼出 0 件を検証
    assert dataframe_stretch_kwargs() in ({"width": "stretch"}, {"use_container_width": True})
    orig_dataframe = ui_helpers_mod.st.dataframe
    try:
        ui_helpers_mod.st.dataframe = lambda data=None, width="stretch", *, use_container_width=None: None  # type: ignore[assignment]
        assert dataframe_stretch_kwargs() == {"width": "stretch"}
        ui_helpers_mod.st.dataframe = lambda data=None, width=None, *, use_container_width=False: None  # type: ignore[assignment]
        assert dataframe_stretch_kwargs() == {"use_container_width": True}
    finally:
        ui_helpers_mod.st.dataframe = orig_dataframe  # type: ignore[assignment]

    _MISSING = object()
    recorded_iframe: list[tuple[str, dict[str, object]]] = []
    orig_iframe = getattr(ui_helpers_mod.st, "iframe", _MISSING)
    try:
        def _fake_iframe(src: str, *, width="stretch", height="content", tab_index=None, alt=None) -> None:
            recorded_iframe.append((src, {"width": width, "height": height, "tab_index": tab_index, "alt": alt}))

        ui_helpers_mod.st.iframe = _fake_iframe  # type: ignore[attr-defined]
        render_hidden_html_script("<script>1</script>", title="要確認箇所ジャンプ連動")
        assert recorded_iframe == [
            ("<script>1</script>", {"width": 1, "height": 1, "tab_index": -1, "alt": "要確認箇所ジャンプ連動"})
        ]
    finally:
        if orig_iframe is _MISSING:
            delattr(ui_helpers_mod.st, "iframe")
        else:
            ui_helpers_mod.st.iframe = orig_iframe  # type: ignore[attr-defined]

    import streamlit.components.v1 as st_components_v1

    recorded_legacy: list[tuple[str, int, bool]] = []
    orig_comp_html = st_components_v1.html
    try:
        ui_helpers_mod.st.iframe = None  # type: ignore[attr-defined]
        st_components_v1.html = lambda html_doc, height=0, scrolling=False: recorded_legacy.append((html_doc, height, scrolling))  # type: ignore[assignment]
        render_hidden_html_script("<script>2</script>", title="fallback")
        assert recorded_legacy == [("<script>2</script>", 0, False)]
    finally:
        st_components_v1.html = orig_comp_html  # type: ignore[assignment]
        if orig_iframe is _MISSING:
            delattr(ui_helpers_mod.st, "iframe")
        else:
            ui_helpers_mod.st.iframe = orig_iframe  # type: ignore[attr-defined]

    for path in files:
        if path == root / "src" / "ui" / "helpers.py":
            continue
        txt = path.read_text(encoding="utf-8")
        assert "use_container_width=" not in txt, f"Deprecated use_container_width found in {path}"
        assert "components.html(" not in txt, f"Deprecated components.html found in {path}"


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
    assert "cg-auth-sub" in hero_html

    hero_no_sub = render_auth_hero("ユーザーログイン")
    assert app_icon_svg in hero_no_sub
    assert "cg-auth-sub" not in hero_no_sub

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
    assert "function Wait-ExitEnter" in text
    assert 'Read-Host "終了するには Enter キーを押してください"' in text
    # 最新のキオスク評価機インストール手順（cg-admin 運用）が案内されていること
    assert "sudo cleangate-usb mount" in text
    assert "sudo bash /opt/ai-cleangate/cleangate-install.sh" in text
    assert "cd ~ && sudo cleangate-usb umount" in text
    assert "sudo cleangate-exit-maintenance" in text
    assert "sudo reboot" in text

    # 3. ランチャー bat が pwsh (7.x) と powershell (5.1) の両方をサポートしていること
    if bundle_bat.is_file():
        bat_text = bundle_bat.read_text(encoding="ascii")
        assert "pwsh" in bat_text
        assert "powershell" in bat_text


def test_usability_helpers_normalization_labels_and_usb_picker(tmp_path: Path) -> None:
    """全角PIN/ID正規化・平易日本語変換・3段階感度・USB直接ファイル走査・ドラフト保護を検証."""
    from src.config import DataPaths
    from src.pipeline import clear_item_draft, load_item_draft, save_item_draft
    from src.ui.helpers import (
        discover_usb_input_files,
        format_audit_action_label,
        format_dict_category_label,
        normalize_id_input,
        normalize_pin_input,
        preset_key_to_threshold,
        threshold_to_preset_key,
    )
    from src.ui_components import ENTITY_STYLES, render_complete_card, render_file_row_label

    # 1. 全角→半角正規化
    assert normalize_pin_input(" １２３４ ") == "1234"
    assert normalize_pin_input("０９８７６５") == "098765"
    assert normalize_id_input("　ａｄｍｉｎ＿０１ ") == "admin_01"

    # 2. 平易日本語ラベルと DATE_TIME 定義・新規辞書カテゴリ（全8種）の検証
    from src.anonymizer import JapaneseAnonymizer
    from src.ui.helpers import build_dict_category_options
    from src.ui_components import render_highlighted_anonymized, render_highlighted_original

    assert "施設" in format_dict_category_label("LOCAL_FACILITY")
    assert "団体" in format_dict_category_label("LOCAL_ORG")
    assert "地域" in format_dict_category_label("LOCAL_AREA")
    assert "人名" in format_dict_category_label("PERSON")
    assert "商品名" in format_dict_category_label("LOCAL_PRODUCT")
    assert "プロジェクト" in format_dict_category_label("LOCAL_PROJECT")
    assert "部署" in format_dict_category_label("LOCAL_DEPT")
    assert "その他" in format_dict_category_label("LOCAL_OTHER")
    assert format_audit_action_label("ANONYMIZE") == "匿名化の実行"
    assert format_audit_action_label("APPROVE_EXPORT") == "USB へ保存"
    assert format_audit_action_label("RECHECK_EXCL_ADD") == "誤検出除外リストへ追加"
    assert format_audit_action_label("RECHECK_EXCL_DELETE") == "誤検出除外リストから解除"
    assert "DATE_TIME" in ENTITY_STYLES and ENTITY_STYLES["DATE_TIME"][2] == "日時"
    for cat_key, expected_short in (
        ("PERSON", "氏名"),
        ("LOCAL_PRODUCT", "商品"),
        ("LOCAL_PROJECT", "案件"),
        ("LOCAL_DEPT", "部署"),
        ("LOCAL_OTHER", "その他"),
    ):
        assert cat_key in ENTITY_STYLES and ENTITY_STYLES[cat_key][2] == expected_short

    cat_opts = build_dict_category_options(["LOCAL_AREA", "CUSTOM_EXTRA"])
    assert cat_opts[:8] == [
        "LOCAL_FACILITY",
        "LOCAL_ORG",
        "LOCAL_AREA",
        "PERSON",
        "LOCAL_PRODUCT",
        "LOCAL_PROJECT",
        "LOCAL_DEPT",
        "LOCAL_OTHER",
    ]
    assert cat_opts[-1] == "CUSTOM_EXTRA"

    dict_db = tmp_path / "dict_cats_test.db"
    anon = JapaneseAnonymizer(dict_db, use_presidio=False, seed_json_path=None)
    assert anon.dictionary.add_term("PERSON", "難読 太郎", added_by="admin01") is True
    assert anon.dictionary.add_term("LOCAL_PRODUCT", "クリーンゲートPro", added_by="admin01") is True
    assert anon.dictionary.add_term("LOCAL_PROJECT", "次世代DX計画", added_by="admin01") is True
    assert anon.dictionary.add_term("LOCAL_DEPT", "デジタル推進課", added_by="admin01") is True
    assert anon.dictionary.add_term("LOCAL_OTHER", "暗号コードZ9", added_by="admin01") is True
    res = anon.anonymize(
        "デジタル推進課の難読 太郎が次世代DX計画でクリーンゲートProと暗号コードZ9を確認した。"
    )
    assert "[PERSON_001]" in res.anonymized_text
    assert "[LOCAL_PRODUCT_001]" in res.anonymized_text
    assert "[LOCAL_PROJECT_001]" in res.anonymized_text
    assert "[LOCAL_DEPT_001]" in res.anonymized_text
    assert "[LOCAL_OTHER_001]" in res.anonymized_text
    hl_orig = render_highlighted_original(
        res.original_text,
        [{"start": m.start, "end": m.end, "entity_type": m.entity_type} for m in res.matches],
    )
    for label in ("氏名", "商品", "案件", "部署", "その他"):
        assert label in hl_orig
    hl_anon = render_highlighted_anonymized(res.anonymized_text, [])
    assert "[PERSON_001]" in hl_anon and "[LOCAL_PROJECT_001]" in hl_anon

    # 3. 3段階感度プリセット相互変換
    assert threshold_to_preset_key(0.30) == "strict"
    assert threshold_to_preset_key(0.50) == "standard"
    assert threshold_to_preset_key(0.70) == "relaxed"
    assert preset_key_to_threshold("strict") == 0.30
    assert preset_key_to_threshold("standard") == 0.50
    assert preset_key_to_threshold("relaxed") == 0.70

    # 4. 一覧行の 2 軸バッジ（左: 自動チェック状態 / 右: 未確認・確認済）と UTF-8/LF 表示制御
    plain_row = render_file_row_label("report.txt", "auto", "変換: CRLF → LF", converted=True)
    assert "CRLF" not in plain_row
    assert "自動チェック済" in plain_row and "未確認" in plain_row
    assert plain_row.index("自動チェック済") < plain_row.index("未確認")

    done_row = render_file_row_label("report.txt", "done")
    assert "自動チェック済" in done_row and "確認済" in done_row
    assert done_row.index("自動チェック済") < done_row.index("確認済")
    assert "未確認" not in done_row

    warn_row = render_file_row_label("report.txt", "warn")
    assert "要確認" in warn_row and "未確認" in warn_row
    assert warn_row.index("要確認") < warn_row.index("未確認")

    tech_row = render_file_row_label("report.txt", "auto", "変換: CRLF → LF", converted=True, show_conversion=True)
    assert "CRLF" in tech_row

    # 5. 完了画面の USB 安全取り外し案内
    eject_card = render_complete_card(1, "USB / 安全化済み", show_usb_eject_hint=True)
    assert "取り外して" in eject_card

    # 6. USB 直接ファイル走査（除外フォルダ・隠しファイル・非対応拡張子を除外）
    usb = tmp_path / "MY_USB"
    (usb / "相談記録").mkdir(parents=True)
    (usb / "安全化済み").mkdir(parents=True)
    (usb / "バックアップ_出力").mkdir(parents=True)
    (usb / "root_doc.txt").write_text("ok", encoding="utf-8")
    (usb / "相談記録" / "memo.docx").write_bytes(b"dummy")
    (usb / ".hidden.txt").write_text("skip", encoding="utf-8")
    (usb / "installer.exe").write_bytes(b"skip")
    (usb / "安全化済み" / "done.txt").write_text("skip", encoding="utf-8")
    (usb / "バックアップ_出力" / "b.txt").write_text("skip", encoding="utf-8")

    found = discover_usb_input_files(usb_mounts=[usb])
    found_names = [p.name for _, p in found]
    assert found_names == ["root_doc.txt", "memo.docx"]

    # 7. 手動修正ドラフトの一時保護（同一担当者のみ復元・別担当者へ非露出・削除可）
    paths = DataPaths(tmp_path / "LOCAL_DATA")
    save_item_draft("item_01", "修正中テキスト", "emp001", paths=paths)
    assert load_item_draft("item_01", "emp001", paths=paths) == "修正中テキスト"
    assert load_item_draft("item_01", "emp002", paths=paths) is None
    clear_item_draft("item_01", paths=paths)
    assert load_item_draft("item_01", "emp001", paths=paths) is None

    # 8. アクセシビリティ CSS ＆ 起動ランチャー LF・UTF-8(BOMなし)・待機プログレス検証
    assert ":focus-visible" in MINIMAL_CSS
    assert "prefers-reduced-motion" in MINIMAL_CSS
    assert "prefers-contrast" in MINIMAL_CSS
    assert "cg-confirm-box" in MINIMAL_CSS
    assert "cg-lock-warn-bar" in MINIMAL_CSS
    assert ".cg-usb-sel-summary" in MINIMAL_CSS
    assert ".cg-usb-limit-warn" in MINIMAL_CSS
    assert ".cg-usb-empty-card" in MINIMAL_CSS
    assert ".cg-review-workspace" in MINIMAL_CSS
    assert ".cg-pane-list-scope" in MINIMAL_CSS
    assert ".cg-pane-detail-header" in MINIMAL_CSS

    # 9. USB 一括選択（フォルダ絞り込み連動・再帰選択・番号範囲選択・上限超過検知・タブ統合配置）を検証
    from src.ui.helpers import (
        USB_ALL_FOLDERS_KEY,
        USB_PICKER_MAX_FILES,
        apply_usb_range_selection,
        build_usb_folder_options,
        build_usb_picker_rows,
        discover_usb_input_files_with_limit,
        filter_usb_files_by_folder,
    )

    assert USB_PICKER_MAX_FILES == 1000

    bulk_usb = tmp_path / "BULK_USB"
    (bulk_usb / "日報" / "12月").mkdir(parents=True)
    (bulk_usb / "相談記録").mkdir(parents=True)
    (bulk_usb / "top.txt").write_text("top", encoding="utf-8")
    for idx in range(1, 106):
        (bulk_usb / "日報" / "12月" / f"DAY-{idx:03d}.txt").write_text(f"day {idx}", encoding="utf-8")
    for idx in range(1, 16):
        (bulk_usb / "相談記録" / f"CASE-{idx:03d}.txt").write_text(f"case {idx}", encoding="utf-8")

    bulk_files, truncated_default = discover_usb_input_files_with_limit(usb_mounts=[bulk_usb])
    assert len(bulk_files) == 121
    assert truncated_default is False

    limited_files, truncated_small = discover_usb_input_files_with_limit(usb_mounts=[bulk_usb], max_files=50)
    assert len(limited_files) == 50
    assert truncated_small is True

    folder_opts = build_usb_folder_options(bulk_files)
    opt_by_label = {label: paths for _, label, paths in folder_opts}
    assert folder_opts[0][0] == USB_ALL_FOLDERS_KEY
    assert len(folder_opts[0][2]) == 121
    assert any("日報（105件）" in lbl and len(ps) == 105 for lbl, ps in opt_by_label.items())
    assert any("日報/12月（105件）" in lbl and len(ps) == 105 for lbl, ps in opt_by_label.items())
    assert any("相談記録（15件）" in lbl and len(ps) == 15 for lbl, ps in opt_by_label.items())
    assert any("(直下のみ)（1件）" in lbl and len(ps) == 1 for lbl, ps in opt_by_label.items())

    # フォルダ絞り込みがサブフォルダ配下を含めて正確に機能すること
    nippo_key = next(k for k, lbl, _ in folder_opts if "日報（105件）" in lbl)
    soudan_key = next(k for k, lbl, _ in folder_opts if "相談記録（15件）" in lbl)
    assert len(filter_usb_files_by_folder(bulk_files, folder_opts, USB_ALL_FOLDERS_KEY)) == 121
    assert len(filter_usb_files_by_folder(bulk_files, folder_opts, nippo_key)) == 105
    assert len(filter_usb_files_by_folder(bulk_files, folder_opts, soudan_key)) == 15

    ordered_paths = [p for _, p in bulk_files]
    sel_100 = apply_usb_range_selection(ordered_paths, set(), 1, 100, select=True)
    assert len(sel_100) == 100
    assert str(ordered_paths[0]) in sel_100
    assert str(ordered_paths[99]) in sel_100
    assert str(ordered_paths[100]) not in sel_100

    # 開始 > 終了の逆順指定でも自動補正して解除できること
    sel_after_deselect = apply_usb_range_selection(ordered_paths, sel_100, 10, 1, select=False)
    assert len(sel_after_deselect) == 90
    assert str(ordered_paths[0]) not in sel_after_deselect
    assert str(ordered_paths[10]) in sel_after_deselect

    picker_rows = build_usb_picker_rows(bulk_files, sel_100)
    assert len(picker_rows) == 121
    assert picker_rows[0]["No."] == 1
    assert picker_rows[0]["選択"] is True
    assert picker_rows[0]["フォルダ"] == "(直下)"
    assert picker_rows[100]["選択"] is False

    root = Path(__file__).resolve().parent.parent
    ws_src = (root / "src" / "ui" / "workspace_views.py").read_text(encoding="utf-8")
    usb_picker_src = (root / "src" / "ui" / "usb_picker_view.py").read_text(encoding="utf-8")
    review_ws_src = (root / "src" / "ui" / "review_workspace.py").read_text(encoding="utf-8")
    complete_ws_src = (root / "src" / "ui" / "complete_view.py").read_text(encoding="utf-8")
    combined_ws_src = "\n".join((ws_src, usb_picker_src, review_ws_src, complete_ws_src))

    reload_pos = usb_picker_src.index("_usb_reload_btn")
    select_vis_pos = usb_picker_src.index("_usb_select_visible_btn")
    clear_vis_pos = usb_picker_src.index("_usb_clear_visible_btn")
    table_pos = usb_picker_src.index("st.data_editor(")
    import_pos = usb_picker_src.index("_usb_import_btn")
    assert reload_pos < select_vis_pos < clear_vis_pos < table_pos < import_pos
    assert "_usb_range_select_btn" in usb_picker_src
    # UI 総点検 #1/#5: PC ダウンロード画面と PC ファイルアップロードタブが廃止され USB 専用であること
    assert "render_download_ready_screen" not in combined_ws_src
    assert "fallback_download_btn" not in combined_ws_src
    assert "st.file_uploader(" not in combined_ws_src
    assert 'st.tabs(["💾 USB メモリから選ぶ"' not in combined_ws_src
    assert "render_detail_pane(" in review_ws_src
    assert "中身を見る" not in combined_ws_src
    # 確認画面下部アクション（保存・追加・最初からやり直す）が1行左右分離カラムへ統合されていること
    act_row_pos = review_ws_src.index("act_left, act_right = st.columns(")
    save_pos = review_ws_src.index('key="save_to_usb_btn"')
    add_more_pos = review_ws_src.index('key="toggle_add_more"')
    discard_pos = review_ws_src.index('key="discard_all_btn"')
    assert act_row_pos < save_pos < add_more_pos < discard_pos

    # 10. 2 ペイン確認画面の選択・絞り込み・2系統（次の未確認／次の要確認）自動遷移ロジックを検証
    from src.ui.helpers import (
        filter_pending_items,
        find_next_item_id,
        format_pane_list_item_label,
        resolve_selected_pending_id,
    )

    pane_items = sort_items(
        [
            {"item_id": "w1", "filename": "a_warn.txt", "reviewed": False, "recheck_warnings": [{"rule": "R"}], "initial_warn": True},
            {"item_id": "w2", "filename": "b_warn.txt", "reviewed": False, "recheck_warnings": [{"rule": "R"}], "initial_warn": True},
            {"item_id": "a1", "filename": "c_auto.txt", "reviewed": False, "recheck_warnings": [], "initial_warn": False},
            {"item_id": "d1", "filename": "d_done.txt", "reviewed": True, "recheck_warnings": [], "initial_warn": False},
        ]
    )
    assert [it["item_id"] for it in pane_items] == ["w1", "w2", "a1", "d1"]
    assert resolve_selected_pending_id(pane_items, None) == "w1"
    assert resolve_selected_pending_id(pane_items, "a1") == "a1"
    assert resolve_selected_pending_id(pane_items, "missing") == "w1"
    assert resolve_selected_pending_id([], None) is None

    assert [it["item_id"] for it in filter_pending_items(pane_items, "all")] == ["w1", "w2", "a1", "d1"]
    assert [it["item_id"] for it in filter_pending_items(pane_items, "unreviewed")] == ["w1", "w2", "a1"]
    assert [it["item_id"] for it in filter_pending_items(pane_items, "warn")] == ["w1", "w2"]

    assert find_next_item_id(pane_items, "w1", mode="warn") == "w2"
    assert find_next_item_id(pane_items, "w2", mode="warn") == "w1"  # 折り返し探索
    assert find_next_item_id(pane_items, "w1", mode="unreviewed") == "w2"
    assert find_next_item_id(pane_items, "w2", mode="unreviewed") == "a1"
    assert find_next_item_id(pane_items, "a1", mode="unreviewed") == "w1"  # 折り返し探索
    assert find_next_item_id(pane_items, "w1", mode="prev") is None
    assert find_next_item_id(pane_items, "w1", mode="next") == "w2"
    assert find_next_item_id(pane_items, "d1", mode="next") is None
    assert find_next_item_id(pane_items, "w1", mode="after_remove") == "w2"
    assert find_next_item_id(pane_items, "d1", mode="after_remove") == "w1"
    assert find_next_item_id([pane_items[0]], "w1", mode="warn") is None
    assert find_next_item_id([pane_items[0]], "w1", mode="unreviewed") is None
    assert find_next_item_id([pane_items[0]], "w1", mode="after_remove") is None

    assert format_pane_list_item_label(1, pane_items[0]) == "⚠️ 1. a_warn.txt"
    assert format_pane_list_item_label(3, pane_items[2]) == "○ 3. c_auto.txt"
    assert format_pane_list_item_label(4, pane_items[3]) == "✓ 4. d_done.txt"

    # UI 総点検 #8/#9/#11/#12: 監査結果日本語化・時計カード正常時簡素化・UI 用語統一を検証
    from src.ui.helpers import format_audit_status_label
    from src.ui_components import render_clock_status_card

    assert format_audit_status_label("PASS") == "正常"
    assert format_audit_status_label("WARN") == "注意"
    assert format_audit_status_label("INFO") == "記録"
    assert format_audit_status_label("BLOCKED") == "制限中"

    ok_card = render_clock_status_card(
        status_ok=True,
        now_iso="2026-12-25T14:00:00+09:00",
        trusted_latest_iso="2026-12-25T13:00:00+09:00",
        last_check_iso="2026-12-20T09:00:00+09:00",
        last_check_action="TIME_CHECK",
        release_floor_text="2026-12-25T14:17:14+09:00",
        helper_available=True,
        helper_message="利用可能",
    )
    assert "2026年12月25日 14:00:00" in ok_card
    assert "2026年12月20日 09:00:00" in ok_card
    assert "+09:00" not in ok_card
    assert "リリース下限日時" not in ok_card
    assert "OS 時刻校正ヘルパー" not in ok_card

    ng_card = render_clock_status_card(
        status_ok=False,
        now_iso="1970-01-01T09:00:00+09:00",
        trusted_latest_iso="2026-12-25T13:00:00+09:00",
        release_floor_text="2026-12-25T14:17:14+09:00",
        helper_available=False,
        helper_message="未設置",
    )
    assert "リリース下限日時" in ng_card
    assert "OS 時刻校正ヘルパー" in ng_card

    for ui_file in sorted((root / "src" / "ui").rglob("*.py")):
        ui_txt = ui_file.read_text(encoding="utf-8")
        assert "パスフレーズ" not in ui_txt, f"Unexpected 'パスフレーズ' in {ui_file}"
        assert "エアギャップ" not in ui_txt, f"Forbidden term in {ui_file}"
        assert "st.file_uploader(" not in ui_txt, f"Unexpected file_uploader in {ui_file}"

    launch_sh = root / "scripts" / "launch-cleangate-ui.sh"
    if launch_sh.is_file():
        raw_sh = launch_sh.read_bytes()
        assert not raw_sh.startswith(b"\xef\xbb\xbf"), "launch-cleangate-ui.sh must not have UTF-8 BOM"
        assert b"\r\n" not in raw_sh, "launch-cleangate-ui.sh must use LF line endings"
        assert "zenity --progress" in raw_sh.decode("utf-8")


def test_warning_jump_mapping_html_and_script_safety(tmp_path: Path) -> None:
    """要確認ジャンプの2段階原文位置マッピング・重複排除・非交差HTML・空行保護・XSS安全性を検証."""
    from html.parser import HTMLParser
    from src.anonymizer import JapaneseAnonymizer
    from src.rechecker import RecheckWarning, recheck_anonymized_text
    from src.ui.warning_jump import (
        build_warning_jump_script,
        build_warning_jump_targets,
        deduplicate_warnings,
        render_warning_jump_bar,
        render_warning_jump_chips,
    )
    from src.ui_components import render_highlighted_anonymized, render_highlighted_original

    class _TagStackValidator(HTMLParser):
        def __init__(self) -> None:
            super().__init__()
            self.stack: list[str] = []
            self.errors: list[str] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            self.stack.append(tag)

        def handle_endtag(self, tag: str) -> None:
            if not self.stack or self.stack[-1] != tag:
                self.errors.append(f"Unexpected </{tag}> (stack={self.stack})")
            else:
                self.stack.pop()

    # 1. 未編集長文（複数置換＋空行＋同名語句3回出現）：各要確認が対応する原文位置へ1文字精度で一致すること
    original = (
        "相談日: 2026年12月10日\n"
        "電話: 090-1111-2222 / メール: test@example.jp\n\n"
        "1件目: 担当者様へ初回の連絡を実施した。\n\n"
        "住所: 〒665-0035 兵庫県宝塚市逆瀬川1-2-3\n"
        "2件目: 担当者様と進捗を確認した。\n\n"
        "3件目: 担当者様へ最終報告を送付した。"
    )
    anon = JapaneseAnonymizer(tmp_path / "dict_jump_test.db", use_presidio=False, seed_json_path=None)
    res = anon.anonymize(original)
    matches_dicts = [
        {"start": m.start, "end": m.end, "entity_type": m.entity_type, "text": m.text}
        for m in res.matches
    ]
    warnings = recheck_anonymized_text(res.anonymized_text, anon.dictionary)
    targets = build_warning_jump_targets(original, matches_dicts, res.anonymized_text, warnings)
    assert len(targets) == 3

    expected_orig_positions: list[int] = []
    pos = 0
    while True:
        found = original.find("担当者様", pos)
        if found == -1:
            break
        expected_orig_positions.append(found)
        pos = found + 1
    assert len(expected_orig_positions) == 3

    for idx, t in enumerate(targets):
        assert t.index == idx
        assert t.matched_text == "担当者様"
        assert res.anonymized_text[t.anon_start : t.anon_end] == "担当者様"
        assert t.orig_start == expected_orig_positions[idx]
        assert original[t.orig_start : t.orig_end] == "担当者様"

    # 2. 手動修正で1件目を書き換えた後も、残り2件が原文の2回目・3回目に正確に写像されること
    edited_after_fix = res.anonymized_text.replace("1件目: 担当者様", "1件目: [氏名]", 1)
    warnings_after = recheck_anonymized_text(edited_after_fix, anon.dictionary)
    targets_after = build_warning_jump_targets(original, matches_dicts, edited_after_fix, warnings_after)
    assert len(targets_after) == 2
    assert targets_after[0].orig_start == expected_orig_positions[1]
    assert original[targets_after[0].orig_start : targets_after[0].orig_end] == "担当者様"
    assert targets_after[1].orig_start == expected_orig_positions[2]
    assert original[targets_after[1].orig_start : targets_after[1].orig_end] == "担当者様"

    # 3. 手動追記で原文に存在しない要確認語句を挿入した場合、原文側に挿入点ピンが出力されること
    inserted_text = res.anonymized_text.replace("実施した。", "実施した（追記: 090-9999-8888）。", 1)
    warnings_ins = recheck_anonymized_text(inserted_text, anon.dictionary)
    targets_ins = build_warning_jump_targets(original, matches_dicts, inserted_text, warnings_ins)
    phone_target = next(t for t in targets_ins if t.matched_text == "090-9999-8888")
    assert phone_target.orig_start == phone_target.orig_end
    assert 0 < phone_target.orig_start < len(original)
    orig_ins_html = render_highlighted_original(
        original, matches_dicts, jump_targets=targets_ins, pane_item_id="item_ins"
    )
    assert f'class="cg-orig-jump-pin" data-cg-orig-warn-idx="{phone_target.index}"' in orig_ins_html

    # 4. 重複スパンの排除（長いスパン優先・重なり統合）
    dup_text = "山田太郎様へ連絡"
    dup_warnings = [
        RecheckWarning("R1", "山田太郎様", 0, 5, "長い警告"),
        RecheckWarning("R2", "太郎様", 2, 5, "重なる短い警告"),
        RecheckWarning("R3", "山田", 0, 2, "同開始の短い警告"),
    ]
    deduped = deduplicate_warnings(dup_text, dup_warnings)
    assert len(deduped) == 1
    assert deduped[0][:3] == (0, 5, "R1")

    # 5. 原文の既存ハイライトとジャンプ対象が部分重複してもHTMLタグ非交差・空行分断なしであること
    overlap_orig = "連絡先:\n\n山田太郎様 090-1234-5678"
    p_start = overlap_orig.index("山田太郎")
    p_end = p_start + len("山田太郎")
    overlap_matches = [{"start": p_start, "end": p_end, "entity_type": "PERSON", "text": "山田太郎"}]
    overlap_anon = "連絡先:\n\n[PERSON_001]様 090-1234-5678"
    w_start = overlap_anon.index("[PERSON_001]様")
    w_end = w_start + len("[PERSON_001]様")
    overlap_targets = build_warning_jump_targets(
        overlap_orig,
        overlap_matches,
        overlap_anon,
        [RecheckWarning("R_MIX", "[PERSON_001]様", w_start, w_end, "タグ跨ぎ警告")],
    )
    assert len(overlap_targets) == 1
    assert overlap_orig[overlap_targets[0].orig_start : overlap_targets[0].orig_end] == "山田太郎様"
    orig_html = render_highlighted_original(
        overlap_orig,
        overlap_matches,
        jump_targets=overlap_targets,
        pane_item_id="item_overlap",
    )
    anon_html = render_highlighted_anonymized(
        overlap_anon,
        [],
        jump_targets=overlap_targets,
        pane_item_id="item_overlap",
    )
    assert "\n\n" not in orig_html
    assert "\n\n" not in anon_html
    assert "&#10;&#10;" in orig_html
    assert 'data-cg-pane="original"' in orig_html
    assert 'data-cg-pane="anonymized"' in anon_html
    assert 'data-cg-orig-warn-idx="0"' in orig_html
    assert 'data-cg-anon-warn-idx="0"' in anon_html
    assert orig_html.count("cg-hl-tag") == 1  # 分割されてもラベルタグが重複しないこと

    for rendered in (orig_html, anon_html):
        parser = _TagStackValidator()
        parser.feed(rendered)
        assert parser.errors == [] and parser.stack == [], f"Invalid HTML nesting: {parser.errors}, {parser.stack}"

    # 6. ジャンプバー（0件非表示・1件単一ボタン・複数件前後ボタン）・チップ上限・XSS安全性
    assert render_warning_jump_bar("it0", []) == ""
    assert render_warning_jump_chips("it0", []) == ""

    bar_single = render_warning_jump_bar("it1", [targets[0]])
    assert 'data-cg-jump-action="goto"' in bar_single
    assert "要確認箇所へ移動" in bar_single

    bar_multi = render_warning_jump_bar("it2", targets)
    assert 'data-cg-jump-action="prev"' in bar_multi
    assert 'data-cg-jump-action="next"' in bar_multi
    assert "1 / 3" in bar_multi

    many_targets = [
        build_warning_jump_targets("担当者様", [], "担当者様", [RecheckWarning("R", "担当者様", 0, 4, "m")])[0]
        for _ in range(25)
    ]
    from dataclasses import replace

    many_targets = [replace(t, index=i) for i, t in enumerate(many_targets)]
    chips_html = render_warning_jump_chips("it_many", many_targets, max_visible=20)
    assert chips_html.count("cg-warn-chip-btn") == 20
    assert 'data-cg-jump-idx="0"' in chips_html
    assert 'data-cg-jump-idx="19"' in chips_html
    assert 'data-cg-jump-idx="20"' not in chips_html

    # 改行を含む警告語句（複数行スパン警告等）でも単一行 HTML が保たれること
    nl_text = "郵便: 〒\n123-4567 / 番号: 1234\n5678\n9012"
    nl_p_start = nl_text.index("〒\n123-4567")
    nl_m_start = nl_text.index("1234\n5678\n9012")
    nl_warnings = [
        RecheckWarning(
            "R_NL_POSTAL",
            "〒\n123-4567",
            nl_p_start,
            nl_p_start + len("〒\n123-4567"),
            "改行を含む警告1",
        ),
        RecheckWarning(
            "R_NL_12DIGITS",
            "1234\n5678\n9012",
            nl_m_start,
            nl_m_start + len("1234\n5678\n9012"),
            "改行を含む警告2",
        ),
    ]
    nl_targets = build_warning_jump_targets(nl_text, [], nl_text, nl_warnings)
    assert len(nl_targets) == 2
    nl_bar = render_warning_jump_bar("it_nl", nl_targets)
    nl_chips = render_warning_jump_chips("it_nl", nl_targets)
    assert "\n" not in nl_bar and "\r" not in nl_bar
    assert "\n" not in nl_chips and "\r" not in nl_chips

    # 先頭半角/全角スペースや改行を含む item_id でも、バー・チップ・左右ペイン・JS の itemId が完全一致すること
    import json
    import re
    from src.ui.warning_jump import normalize_jump_item_id

    for tricky_id in (" 相談記録_145977d2", "\u3000相談記録_145977d2", "line1\nline2_id"):
        expected_id = normalize_jump_item_id(tricky_id)
        assert "\n" not in expected_id and "\r" not in expected_id
        t_bar = render_warning_jump_bar(tricky_id, nl_targets)
        t_chips = render_warning_jump_chips(tricky_id, nl_targets)
        t_orig = render_highlighted_original(nl_text, [], jump_targets=nl_targets, pane_item_id=tricky_id)
        t_anon = render_highlighted_anonymized(nl_text, nl_warnings, jump_targets=nl_targets, pane_item_id=tricky_id)
        t_script = build_warning_jump_script(tricky_id, nl_targets, edit_mode=False)
        for frag in (t_bar, t_chips, t_orig, t_anon):
            assert f'data-cg-item-id="{expected_id}"' in frag
            assert "\n" not in frag and "\r" not in frag
        m_cfg = re.search(r"var cfg = (\{.*?\});", t_script)
        assert m_cfg is not None
        assert json.loads(m_cfg.group(1))["itemId"] == expected_id

    # XSS インジェクション耐性（語句・item_id・</script> 破壊試行）
    evil_text = "</script><img src=x onerror=alert(1)>様"
    evil_targets = build_warning_jump_targets(
        evil_text,
        [],
        evil_text,
        [RecheckWarning("EVIL", evil_text, 0, len(evil_text), "</script><b>msg</b>")],
    )
    evil_bar = render_warning_jump_bar('id" onclick="alert(1)', evil_targets)
    evil_chips = render_warning_jump_chips('id" onclick="alert(1)', evil_targets)
    evil_script = build_warning_jump_script('id"</script>', evil_targets, edit_mode=False)
    assert "<img" not in evil_bar and "<img" not in evil_chips
    assert "&lt;/script&gt;" in evil_bar
    assert "</script><img" not in evil_script
    assert "<\\/script>" in evil_script
    assert "http://" not in evil_script and "https://" not in evil_script

    # CSS トークン存在検証
    for selector in (".cg-jump-bar", ".cg-warn-chip-btn", ".cg-orig-warn-target", ".is-jump-active"):
        assert selector in MINIMAL_CSS


def test_ui_accessibility_contrast_and_form_safety() -> None:
    """WCAG 2.2 AA コントラスト・SC 2.5.7 ドラッグ回避・フォーム保持・一括置換安全性を検証."""
    import re
    from src.ui_components import MINIMAL_CSS

    def _rel_lum(hex_color: str) -> float:
        h = hex_color.lstrip("#")
        rgb = [int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    def _contrast(c1: str, c2: str) -> float:
        l1, l2 = _rel_lum(c1), _rel_lum(c2)
        return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)

    root_block = MINIMAL_CSS.split("}", 1)[0]
    tokens = dict(re.findall(r"(--cg-[a-z0-9-]+)\s*:\s*(#[0-9A-Fa-f]{6})\s*;", root_block))

    # 1. 赤テキスト・操作部品境界線・警告境界線の WCAG 2.2 AA コントラスト比検証
    assert _contrast(tokens["--cg-danger-text"], tokens["--cg-danger-bg"]) >= 4.5
    assert _contrast(tokens["--cg-control-border"], tokens["--cg-surface"]) >= 3.0
    assert _contrast(tokens["--cg-control-border"], tokens["--cg-surface-subtle"]) >= 3.0
    assert _contrast(tokens["--cg-control-border"], tokens["--cg-border"]) >= 3.0
    assert _contrast(tokens["--cg-warn-border"], tokens["--cg-warn-bg"]) >= 3.0
    assert _contrast(tokens["--cg-warn-border"], "#FEF3C7") >= 3.0
    assert re.search(r"(?<![a-z-])color\s*:\s*#DC2626", MINIMAL_CSS, re.IGNORECASE) is None

    root = Path(__file__).resolve().parent.parent
    ui_py_files = [root / "app.py", root / "src" / "ui_components.py"] + sorted((root / "src" / "ui").rglob("*.py"))
    for p in ui_py_files:
        txt = p.read_text(encoding="utf-8")
        assert "st.slider(" not in txt, f"Drag-only st.slider found in {p}"
        assert "color:#DC2626" not in txt and "color: #DC2626" not in txt, f"Low-contrast #DC2626 text in {p}"

    # 2. エラー時入力保持が必要な設定フォームで clear_on_submit=True が残存していないこと
    for tab_name in ("dictionary_tab.py", "dictionary_admin_sections.py", "clock_tab.py"):
        tab_src = (root / "src" / "ui" / "settings_tabs" / tab_name).read_text(encoding="utf-8")
        assert "clear_on_submit=True" not in tab_src, f"Unexpected clear_on_submit=True in {tab_name}"

    # 3. detail_dialog の一括置換が st.text_area 生成後の直接代入ではなく予約キー経由かつ高さ 300px 統一であること
    detail_src = (root / "src" / "ui" / "detail_dialog.py").read_text(encoding="utf-8")
    bulk_section = detail_src.split('key=f"bulk_mask_btn_{item_id}"', 1)[1].split("recheck_btn_", 1)[0]
    assert 'st.session_state[f"_pending_edit_text_{item_id}"] = new_text' in bulk_section
    assert "st.session_state[edit_key] = new_text" not in bulk_section
    assert "height=300," in detail_src
    assert "height=360," not in detail_src
    assert "height=330," not in detail_src

    # 4. CSS デザイントークン衛生・レスポンシブ・ターゲットサイズ・静的インラインstyle排除の回帰検証
    after_root = MINIMAL_CSS.split("}", 1)[1]
    assert re.findall(r"#[0-9A-Fa-f]{3,6}", after_root) == [], "Raw hex color found outside :root"
    assert "@media (max-width: 1180px)" in MINIMAL_CSS
    assert "@media (max-width: 900px)" in MINIMAL_CSS
    for target_cls in (".cg-jump-nav-btn", ".cg-warn-chip-btn"):
        cls_block = MINIMAL_CSS.split(f"{target_cls} {{", 1)[1].split("}", 1)[0]
        assert "min-height: 36px;" in cls_block, f"Missing min-height: 36px in {target_cls}"

    # padding/margin/gap に 4px グリッド外れの px 値が存在しないこと
    px_props = re.findall(r"(?:padding|margin|gap)[^:;]*:\s*([^;]+);", after_root)
    off4 = [
        float(m.group(1))
        for val in px_props
        for m in re.finditer(r"(-?\d+(?:\.\d+)?)px", val)
        if float(m.group(1)) != 0 and abs(float(m.group(1))) % 4 != 0
    ]
    assert off4 == [], f"Off-4px spacing values found: {off4}"

    # Python UI ファイルのインライン style= は動的エンティティ配色のみ許容（静的スタイル 0 件）
    for p in ui_py_files:
        txt = p.read_text(encoding="utf-8")
        for m in re.finditer(r'style="([^"]*)"', txt):
            assert m.group(1) == "background:{bg};color:{fg};", (
                f"Static inline style found in {p}: style=\"{m.group(1)}\""
            )

    # 5. 辞書タブのカテゴリは検索ヒット時のみ自動展開（通常時初期折りたたみ）・事前確認必須表記
    dict_src = (root / "src" / "ui" / "settings_tabs" / "dictionary_tab.py").read_text(encoding="utf-8")
    assert "expanded_default = bool(search_kw) and bool(filtered)" in dict_src
    assert "len(filtered) <= 15" not in dict_src
    auth_src = (root / "src" / "ui" / "auth_views.py").read_text(encoding="utf-8")
    common_flows_src = (root / "src" / "ui" / "common_flows.py").read_text(encoding="utf-8")
    assert "render_bcp_restore_flow(" in auth_src
    assert "バックアップ用パスワード（事前確認・必須）" in common_flows_src
    # 6. ログイン 1 パス認証コールバック・固定スロットおよび管理・保守モーダル分離の回帰検証
    assert "on_click=_handle_login_submit" in auth_src
    assert "on_click=_handle_initial_admin_submit" in auth_src
    assert "notice_slot = st.empty()" in auth_src
    assert "err_slot = st.empty()" in auth_src

    app_src = (root / "app.py").read_text(encoding="utf-8")
    assert "is_anonymizer_warmed()" in app_src
    assert "bootkey_flash_slot = st.empty()" in app_src
    assert "main_body_slot = st.empty()" in app_src

    dlg_src = (root / "src" / "ui" / "settings_dialog.py").read_text(encoding="utf-8")
    assert "def show_dictionary_dialog(" in dlg_src
    assert "def show_admin_dialog(" in dlg_src
    assert '"動作設定・隔離"' in dlg_src
    assert '"端末保守"' in dlg_src

    opt_src = (root / "src" / "ui" / "settings_tabs" / "options_tab.py").read_text(encoding="utf-8")
    assert "admin_maintenance_mode_form" not in opt_src
    maint_src = (root / "src" / "ui" / "settings_tabs" / "maintenance_tab.py").read_text(encoding="utf-8")
    assert "admin_maintenance_mode_form" in maint_src
    assert 'has_permission(current_user.role, "manage_maintenance")' in maint_src
    assert maint_src.count("disabled=not priv_ok") >= 3

    # 7. 全画面幅・左ペインReact Ariaラジオ非表示・WCAG 2.2 2.5.8 ターゲットサイズ・辞書0件リセット・キーボード操作
    assert "max-width: 1040px !important;" in MINIMAL_CSS
    assert "max-width: 100% !important;" in MINIMAL_CSS
    assert 'label[data-testid="stRadioOption"] > div > div:not([data-testid="stMarkdownContainer"])' in MINIMAL_CSS
    assert '[role="dialog"] button[aria-label="Close"]' in MINIMAL_CSS
    assert '[data-testid="stTextInput"] button[aria-pressed]' in MINIMAL_CSS
    assert "dict_clear_search_btn" in dict_src
    assert 'iframe[title="要確認箇所ジャンプ連動"]' in MINIMAL_CSS
    # 8. 14〜16インチ向け高視認性タイポグラフィ（ルート18px・濃色キャプション・プレビュー19px・ボタン色継承）
    st_cfg = (root / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    assert "baseFontSize = 18" in st_cfg
    assert "font-size: 18px;" in MINIMAL_CSS
    assert "--cg-text-base: 1rem;" in MINIMAL_CSS
    assert "--cg-text-md: 1.0556rem;" in MINIMAL_CSS
    assert '[data-testid="stCaptionContainer"]' in MINIMAL_CSS
    assert '[data-testid="stWidgetLabel"]' in MINIMAL_CSS
    assert 'button [data-testid="stMarkdownContainer"] p' in MINIMAL_CSS
    assert 'font-feature-settings: "palt" 0;' in MINIMAL_CSS
    jump_js_path = root / "src" / "ui" / "assets" / "warning_jump.js"
    assert jump_js_path.is_file()
    jump_js = jump_js_path.read_text(encoding="utf-8")
    assert "__cgWarnJumpKeyListenerInstalled" in jump_js
    assert "__cgWarnJumpClickHandler" in jump_js and "__cgWarnJumpKeyHandler" in jump_js
    assert "removeEventListener" in jump_js
    assert "MutationObserver" in jump_js
    assert "ArrowDown" in jump_js and "ArrowUp" in jump_js
