"""AI CleanGate MVP ユニット・統合テスト."""

from __future__ import annotations

import json
import os
from pathlib import Path

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger
from src.auth import AuthStore
from src.config import LOCAL_DICT_PATH, USB_ERROR_DIRNAME, USB_OUTPUT_DIRNAME, DataPaths, find_usb_mounts
from src.dictionary import LocalDictionary
from src.loaders import extract_text, extract_text_with_info, write_utf8_lf
from src.network_status import _check_linux_status, check_network_status
from src.pipeline import (
    add_recheck_exclusion_with_audit,
    approve_to_clean,
    disable_recheck_exclusion_with_audit,
    discard_pending_items,
    enable_recheck_exclusion_with_audit,
    export_clean_to_usb,
    export_errors_to_usb,
    export_quarantined_to_usb_root,
    finalize_and_collect_downloads,
    finalize_and_export_to_usb,
    import_from_usb,
    ingest_uploaded_file,
    item_needs_attention,
    list_clean_files,
    list_pending_reviews,
    list_raw_files,
    process_raw_file,
    quarantine_item,
    save_item_review,
)
from src.rechecker import recheck_anonymized_text
from src.ui_components import (
    render_complete_card,
    render_file_row_label,
    render_highlighted_anonymized,
    render_highlighted_original,
    render_minimal_brand,
    render_network_warning_banner,
    render_stepper,
)


def test_regex_and_local_dict_anonymization() -> None:
    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    sample = (
        "連絡先: 090-1234-5678 / test@example.jp / 〒665-0035 "
        "兵庫県宝塚市逆瀬川1-2-3 の宝塚NPOセンターへ。マイナンバー: 1234-5678-9012"
    )
    res = engine.anonymize(sample)

    assert "090-1234-5678" not in res.anonymized_text
    assert "test@example.jp" not in res.anonymized_text
    assert "665-0035" not in res.anonymized_text
    assert "1234-5678-9012" not in res.anonymized_text
    assert "宝塚NPOセンター" not in res.anonymized_text
    assert "[JP_PHONE_001]" in res.anonymized_text
    assert "[EMAIL_ADDRESS_001]" in res.anonymized_text

    warnings = recheck_anonymized_text(res.anonymized_text, engine.dictionary)
    assert warnings == []


def test_consistent_tag_replacement() -> None:
    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    sample = "電話1: 090-1111-2222、再掲: 090-1111-2222、別番号: 080-3333-4444"
    res = engine.anonymize(sample)
    assert res.anonymized_text.count("[JP_PHONE_001]") == 2
    assert "[JP_PHONE_002]" in res.anonymized_text
    assert res.mapping["[JP_PHONE_001]"] == "090-1111-2222"


def test_rechecker_detects_remaining_pii() -> None:
    dirty = "担当者: 山田太郎さん、連絡先: 090-9999-8888、場所: 宝塚市役所"
    warnings = recheck_anonymized_text(dirty, LOCAL_DICT_PATH)
    rule_names = {w.rule_name for w in warnings}
    assert "REMAINING_PHONE" in rule_names
    assert "REMAINING_HONORIFIC_NAME" in rule_names
    assert any(r.startswith("REMAINING_LOCAL_DICT") for r in rule_names)

    # スペース区切りの氏名・敬称（「山崎剛 様」「山田 太郎 様」）も捕捉し、マスク済みタグ「[PERSON_001] 様」は誤検出しない
    spaced_dirty = "相談者: 山崎剛 様 / 保護者: 山田 太郎 様 / 確認済み: [PERSON_001] 様"
    spaced_warns = [
        w.matched_text
        for w in recheck_anonymized_text(spaced_dirty, LOCAL_DICT_PATH)
        if w.rule_name == "REMAINING_HONORIFIC_NAME"
    ]
    assert "山崎剛 様" in spaced_warns
    assert "山田 太郎 様" in spaced_warns
    assert len(spaced_warns) == 2


def test_utf8_no_bom_and_lf_output(tmp_path: Path) -> None:
    out_file = tmp_path / "sample.txt"
    write_utf8_lf(out_file, "あいう\r\nえお\rかきく")
    raw = out_file.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in raw
    assert extract_text(out_file) == "あいう\nえお\nかきく"


def test_audit_logger_records_without_raw_body(tmp_path: Path) -> None:
    db = tmp_path / "audit.db"
    logger = AuditLogger(db)
    logger.log_event(
        filename="dummy.txt",
        file_sha256="abc123",
        action="ANONYMIZE",
        status="PASS",
        entity_counts={"JP_PHONE": 1},
        recheck_warnings_count=0,
        processing_ms=12,
    )
    rows = logger.fetch_recent(10)
    assert len(rows) == 1
    assert rows[0]["filename"] == "dummy.txt"
    assert rows[0]["status"] == "PASS"


def test_local_dictionary_add_and_dedup(tmp_path: Path) -> None:
    dict_file = tmp_path / "dict.json"
    dict_file.write_text(
        json.dumps({"description": "test", "categories": {"LOCAL_FACILITY": ["逆瀬川駅"]}}, ensure_ascii=False),
        encoding="utf-8",
    )
    ld = LocalDictionary(dict_file)
    assert ld.add_term("LOCAL_FACILITY", "宝塚大劇場") is True
    assert ld.add_term("LOCAL_FACILITY", "宝塚大劇場") is False  # 重複追加は拒否
    assert ld.add_term("LOCAL_FACILITY", "   ") is False

    reloaded = LocalDictionary(dict_file)
    assert "宝塚大劇場" in reloaded.categories["LOCAL_FACILITY"]
    assert reloaded.compiled_patterns()["LOCAL_FACILITY"].search("昨日、宝塚大劇場へ行きました") is not None


def test_quarantine_saves_raw_and_anonymized(tmp_path: Path) -> None:
    paths = DataPaths(tmp_path / "LOCAL_DATA")
    paths.ensure_dirs()
    raw_file = paths.raw / "sample_ng.txt"
    write_utf8_lf(raw_file, "担当者: 山田太郎 電話: 090-1234-5678")

    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    logger = AuditLogger(paths.audit_db)
    outcome = process_raw_file(raw_file, engine, logger, paths=paths)
    assert outcome.success

    quarantine_item(outcome.item_id, "人名漏れ調査用", logger, paths=paths)
    assert (paths.error / f"{outcome.item_id}_raw.txt").exists()
    assert (paths.error / f"{outcome.item_id}_anonymized.txt").exists()
    assert (paths.error / f"{outcome.item_id}_reason.txt").exists()

    usb_root = tmp_path / "USB_DATA"
    exported_err = export_errors_to_usb(usb_root, paths=paths)
    assert exported_err == 3
    assert (usb_root / "05_Error_Files" / f"{outcome.item_id}_raw.txt").exists()


def test_full_usb_roundtrip_pipeline(tmp_path: Path) -> None:
    """USB 取込 ➔ 匿名化 ➔ 承認 ➔ USB 搬出＆ローカル消去の一貫フローを検証."""
    usb_data = tmp_path / "USB" / "DATA"
    (usb_data / "01_RawData").mkdir(parents=True)
    write_utf8_lf(usb_data / "01_RawData" / "case01.txt", "電話: 090-1234-5678 / 施設: 逆瀬川駅")

    paths = DataPaths(tmp_path / "LOCAL_DATA")
    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    logger = AuditLogger(paths.audit_db)

    # STEP 1: USB 取込（元データ削除）
    assert import_from_usb(usb_data, remove_source=True, paths=paths) == 1
    assert not (usb_data / "01_RawData" / "case01.txt").exists()
    raws = list_raw_files(paths)
    assert len(raws) == 1

    # STEP 2: 匿名化
    outcome = process_raw_file(raws[0], engine, logger, paths=paths)
    assert outcome.success
    assert outcome.recheck_warnings == []

    # STEP 3: 承認
    anon_text = (paths.anonymized / f"{outcome.item_id}_anonymized.txt").read_text(encoding="utf-8")
    out_clean = approve_to_clean(outcome.item_id, anon_text, logger, local_dict_source=engine.dictionary, paths=paths)
    assert out_clean.exists()

    # STEP 4: USB 搬出＆ローカル自動消去
    assert export_clean_to_usb(usb_data, remove_local=True, paths=paths) == 1
    assert list_clean_files(paths) == []
    usb_out = usb_data / "04_CleanData" / out_clean.name
    assert usb_out.exists()
    content = usb_out.read_text(encoding="utf-8")
    assert "090-1234-5678" not in content
    assert "逆瀬川駅" not in content


def test_ui_highlight_escapes_html_and_marks_entities() -> None:
    text = "<script>山田太郎</script> 090-1234-5678"
    matches = [
        {"start": 8, "end": 12, "entity_type": "PERSON"},
        {"start": 22, "end": 35, "entity_type": "JP_PHONE"},
    ]
    out_html = render_highlighted_original(text, matches)
    assert "<script>" not in out_html
    assert "&lt;script&gt;" in out_html
    assert "山田太郎" in out_html
    assert "氏名" in out_html
    assert "電話" in out_html

    stepper_html = render_stepper(
        active_step=2,
        recommended_step=2,
        raw_count=3,
        pending_count=0,
        clean_count=0,
    )
    assert "is-recommended" in stepper_html
    assert "3 件" in stepper_html

    anon_html = render_highlighted_anonymized(
        "担当: [PERSON_001] / 残存: 090-1234-5678 <tag>",
        recheck_anonymized_text("担当: [PERSON_001] / 残存: 090-1234-5678 <tag>", LOCAL_DICT_PATH),
    )
    assert "cg-hl-masked" in anon_html
    assert "cg-hl-danger" in anon_html
    assert "&lt;tag&gt;" in anon_html

    row_html = render_file_row_label("報告<1>.txt", "warn")
    assert "要確認" in row_html
    assert "&lt;1&gt;" in row_html

    done_html = render_complete_card(2, "USB / 安全化済み", deleted_src=1)
    assert "保存しました" in done_html
    assert "2件" in done_html
    assert "1 件" in done_html


def test_minimal_ingest_review_reedit_and_folder_free_usb_export(tmp_path: Path) -> None:
    """ドロップ投入 ➔ 詳細確認・再修正 ➔ フォルダ不問 USB 出力の一貫フローを検証."""
    paths = DataPaths(tmp_path / "LOCAL_DATA")
    usb_mount = tmp_path / "PLAIN_USB"
    usb_mount.mkdir()  # DATA/ フォルダは一切作らない

    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    logger = AuditLogger(paths.audit_db)

    # 1. 警告が出るファイル（敬称付き人名が残存）と自動PASSファイルの2件を投入
    o1 = ingest_uploaded_file(
        "相談記録.txt",
        "同席した 佐藤さん に連絡: 090-1234-5678".encode("utf-8"),
        engine,
        logger,
        paths=paths,
    )
    o2 = ingest_uploaded_file(
        "議事録.txt",
        "場所: 宝塚NPOセンター / 電話: 080-5555-6666".encode("utf-8"),
        engine,
        logger,
        paths=paths,
    )
    assert o1.success and o2.success

    pending = {it["item_id"]: it for it in list_pending_reviews(paths)}
    assert item_needs_attention(pending[o1.item_id]) is True
    assert item_needs_attention(pending[o2.item_id]) is False

    # 2. 詳細ウィンドウで手動修正 ➔ 確認OK（警告解消）
    warns = save_item_review(
        o1.item_id,
        "同席した [PERSON_001] に連絡: [JP_PHONE_001]",
        local_dict_source=engine.dictionary,
        paths=paths,
    )
    assert warns == []

    # 3. 自動PASSファイルも保存前なら詳細確認・再修正できる
    save_item_review(
        o2.item_id,
        "場所: [LOCAL_FACILITY_001]（目視確認追記） / 電話: [JP_PHONE_001]",
        local_dict_source=engine.dictionary,
        paths=paths,
    )

    pending_after = {it["item_id"]: it for it in list_pending_reviews(paths)}
    assert item_needs_attention(pending_after[o1.item_id]) is False
    assert pending_after[o1.item_id]["reviewed"] is True
    assert "目視確認追記" in pending_after[o2.item_id]["anonymized_text"]

    # 4. 既存同名ファイルを置いて衝突回避（連番付与）も検証
    out_dir = usb_mount / USB_OUTPUT_DIRNAME
    out_dir.mkdir(parents=True)
    write_utf8_lf(out_dir / "相談記録_安全化.txt", "既存ファイル")

    summary = finalize_and_export_to_usb(
        usb_mount,
        logger,
        local_dict_source=engine.dictionary,
        delete_usb_source=False,
        paths=paths,
    )
    assert summary.exported_count == 2
    assert summary.dest_dir == out_dir
    assert (out_dir / "相談記録_安全化.txt").read_text(encoding="utf-8") == "既存ファイル"
    assert (out_dir / "相談記録_安全化_2.txt").exists()
    assert "目視確認追記" in (out_dir / "議事録_安全化.txt").read_text(encoding="utf-8")
    # 保存後はローカル一時ファイルが完全消去されていること
    assert list_pending_reviews(paths) == []


def test_usb_source_auto_delete_requires_exact_hash_match(tmp_path: Path) -> None:
    """元ファイル自動削除ON時、同名かつSHA-256一致ファイルのみが削除されることを検証."""
    paths = DataPaths(tmp_path / "LOCAL_DATA")
    usb_mount = tmp_path / "USB_ROOT"
    sub_match = usb_mount / "2026案件"
    sub_other = usb_mount / "別案件"
    sub_match.mkdir(parents=True)
    sub_other.mkdir(parents=True)

    source_bytes = "電話: 090-7777-8888 / 施設: 逆瀬川駅".encode("utf-8")
    matched_file = sub_match / "memo.txt"
    matched_file.write_bytes(source_bytes)
    same_name_diff_content = sub_other / "memo.txt"
    same_name_diff_content.write_bytes("別の内容です".encode("utf-8"))

    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    logger = AuditLogger(paths.audit_db)

    out = ingest_uploaded_file("memo.txt", source_bytes, engine, logger, paths=paths)
    assert out.success

    summary = finalize_and_export_to_usb(
        usb_mount,
        logger,
        local_dict_source=engine.dictionary,
        delete_usb_source=True,
        paths=paths,
    )
    assert summary.exported_count == 1
    assert summary.deleted_source_count == 1
    assert not matched_file.exists()
    assert same_name_diff_content.exists()
    assert (usb_mount / USB_OUTPUT_DIRNAME / "memo_安全化.txt").exists()


def test_fallback_download_discard_quarantine_and_usb_env(tmp_path: Path) -> None:
    """ダウンロードフォールバック・やり直し破棄・隔離USB書き出し・USB環境変数検出を検証."""
    paths = DataPaths(tmp_path / "LOCAL_DATA")
    usb_mount = tmp_path / "MOCK_USB"
    usb_mount.mkdir()

    prev_env = os.environ.get("CLEANGATE_USB_ROOT")
    try:
        os.environ["CLEANGATE_USB_ROOT"] = str(usb_mount)
        assert find_usb_mounts() == [usb_mount]
    finally:
        if prev_env is None:
            os.environ.pop("CLEANGATE_USB_ROOT", None)
        else:
            os.environ["CLEANGATE_USB_ROOT"] = prev_env

    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    logger = AuditLogger(paths.audit_db)

    # ダウンロードフォールバック
    o1 = ingest_uploaded_file("dl_test.txt", "連絡先: 090-0000-1111".encode("utf-8"), engine, logger, paths=paths)
    assert o1.success
    downloads = finalize_and_collect_downloads(logger, local_dict_source=engine.dictionary, paths=paths)
    assert len(downloads) == 1
    assert downloads[0][0] == "dl_test_安全化.txt"
    assert b"090-0000-1111" not in downloads[0][1]
    assert list_pending_reviews(paths) == []

    # 隔離 ➔ USB/要確認_隔離 へ書き出し
    o2 = ingest_uploaded_file("ng_case.txt", "担当: 山田太郎さん".encode("utf-8"), engine, logger, paths=paths)
    quarantine_item(o2.item_id, "テスト隔離", logger, paths=paths)
    cnt, err_dest = export_quarantined_to_usb_root(usb_mount, paths=paths)
    assert cnt == 3
    assert err_dest == usb_mount / USB_ERROR_DIRNAME
    assert (err_dest / f"{o2.item_id}_raw.txt").exists()

    # やり直し破棄（隔離ファイルと監査ログは保持）
    o3 = ingest_uploaded_file("discard_me.txt", "テスト本文".encode("utf-8"), engine, logger, paths=paths)
    assert o3.success
    assert discard_pending_items(paths) == 1
    assert list_pending_reviews(paths) == []
    assert len(logger.fetch_recent(20)) >= 3


def test_sjis_crlf_and_bom_conversion_metadata(tmp_path: Path) -> None:
    """Shift-JIS / CRLF および UTF-8 BOM からの変換判定・控えめ表示文言を検証."""
    paths = DataPaths(tmp_path / "LOCAL_DATA")
    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    logger = AuditLogger(paths.audit_db)

    # 1. Shift-JIS + CRLF
    sjis_bytes = "担当者: 鈴木一郎\r\n電話: 090-1234-5678\r\n".encode("cp932")
    o_sjis = ingest_uploaded_file("sjis_crlf.txt", sjis_bytes, engine, logger, paths=paths)
    assert o_sjis.success
    assert "Shift-JIS → UTF-8" in o_sjis.conversion_summary
    assert "CRLF → LF" in o_sjis.conversion_summary

    pending = {it["item_id"]: it for it in list_pending_reviews(paths)}
    assert pending[o_sjis.item_id]["encoding_converted"] is True
    assert pending[o_sjis.item_id]["newline_converted"] is True
    assert "\r" not in pending[o_sjis.item_id]["anonymized_text"]

    # 2. UTF-8 BOM あり + LF
    bom_file = tmp_path / "bom.txt"
    bom_file.write_bytes(b"\xef\xbb\xbf" + "テスト行1\nテスト行2\n".encode("utf-8"))
    info_bom = extract_text_with_info(bom_file)
    assert info_bom.encoding_converted is True
    assert info_bom.newline_converted is False
    assert "UTF-8 (BOM)" in info_bom.conversion_summary

    # 3. 変換なし (UTF-8 BOMなし + LF)
    clean_file = tmp_path / "clean.txt"
    write_utf8_lf(clean_file, "テスト行1\nテスト行2\n")
    info_clean = extract_text_with_info(clean_file)
    assert info_clean.encoding_converted is False
    assert info_clean.newline_converted is False
    assert "変換なし" in info_clean.conversion_summary


def test_five_format_sample_files_integrity() -> None:
    """tests/sample_data の 5 形式サンプルが UTF-8(BOMなし)/LF かつ読み込み可能であることを検証."""
    sample_dir = Path(__file__).resolve().parent / "sample_data"
    for name in ("sample_01_consultation.txt", "sample_02_report.csv"):
        raw = (sample_dir / name).read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"BOM found in {name}"
        assert b"\r" not in raw, f"CR found in {name}"
        raw.decode("utf-8")

    for name in (
        "sample_01_consultation.txt",
        "sample_02_report.csv",
        "sample_03_interview.xlsx",
        "sample_04_record.docx",
    ):
        doc = extract_text_with_info(sample_dir / name)
        assert doc.text.strip(), f"Empty text extracted from {name}"

    pdf_path = sample_dir / "sample_05_notice.pdf"
    assert pdf_path.exists() and pdf_path.read_bytes().startswith(b"%PDF-1.4")
    try:
        import pypdf  # type: ignore  # noqa: F401
        pdf_doc = extract_text_with_info(pdf_path)
        assert "宝塚NPOセンター" in pdf_doc.text
    except ImportError:
        pass


def test_linux_network_status_detection_and_header_ui(tmp_path: Path) -> None:
    """Linux 通信遮断判定・ヘッダ表示・利用者画面への専門用語非露出を検証."""
    # 1. 完全遮断状態（lo のみ・通信モジュールなし・デフォルトルートなし）
    net_dir = tmp_path / "sys_net_safe"
    (net_dir / "lo").mkdir(parents=True)
    (net_dir / "lo" / "operstate").write_text("unknown\n", encoding="utf-8")
    mod_safe = tmp_path / "modules_safe"
    mod_safe.write_text("ext4 1024 1 - Live 0x0\n", encoding="utf-8")
    route_safe = tmp_path / "route_safe"
    route_safe.write_text("Iface\tDestination\tGateway\tFlags\n", encoding="utf-8")

    st_safe = _check_linux_status(
        sys_class_net=net_dir,
        proc_modules=mod_safe,
        proc_net_route=route_safe,
    )
    assert st_safe.is_isolated is True
    assert "遮断中" in st_safe.summary

    # 2. NIC が up の場合 ➔ 通信可（要注意）
    (net_dir / "wlan0").mkdir()
    (net_dir / "wlan0" / "operstate").write_text("up\n", encoding="utf-8")
    st_up = _check_linux_status(
        sys_class_net=net_dir,
        proc_modules=mod_safe,
        proc_net_route=route_safe,
    )
    assert st_up.is_isolated is False
    assert any("wlan0" in r for r in st_up.reasons)

    # 3. NIC が down でも通信モジュール（iwlwifi）がロード済み ➔ 通信可（要注意）
    (net_dir / "wlan0" / "operstate").write_text("down\n", encoding="utf-8")
    mod_net = tmp_path / "modules_net"
    mod_net.write_text("iwlwifi 4096 1 iwlmvm, Live 0x0\n", encoding="utf-8")
    st_mod = _check_linux_status(
        sys_class_net=net_dir,
        proc_modules=mod_net,
        proc_net_route=route_safe,
    )
    assert st_mod.is_isolated is False
    assert any("iwlwifi" in r for r in st_mod.reasons)

    # 4. デフォルトルートあり ➔ 通信可（要注意）
    route_up = tmp_path / "route_up"
    route_up.write_text("Iface\tDestination\tGateway\tFlags\neth0\t00000000\t0101A8C0\t0003\n", encoding="utf-8")
    st_route = _check_linux_status(
        sys_class_net=net_dir,
        proc_modules=mod_safe,
        proc_net_route=route_up,
    )
    assert st_route.is_isolated is False

    # 5. 環境変数オーバーライド
    prev = os.environ.get("CLEANGATE_FORCE_NET_STATUS")
    try:
        os.environ["CLEANGATE_FORCE_NET_STATUS"] = "offline"
        assert check_network_status().is_isolated is True
        os.environ["CLEANGATE_FORCE_NET_STATUS"] = "online"
        assert check_network_status().is_isolated is False
    finally:
        if prev is None:
            os.environ.pop("CLEANGATE_FORCE_NET_STATUS", None)
        else:
            os.environ["CLEANGATE_FORCE_NET_STATUS"] = prev

    # 6. ヘッダ HTML 表示（遮断中＝緑／通信可＝赤文字・赤警告バー）
    safe_html = render_minimal_brand(is_isolated=True)
    assert "cg-net-pill-safe" in safe_html
    assert "外部通信 遮断中" in safe_html
    assert "エアギャップ" not in safe_html

    danger_html = render_minimal_brand(is_isolated=False)
    assert "cg-net-pill-danger" in danger_html
    assert "外部通信が有効です" in danger_html
    assert "エアギャップ" not in danger_html

    warn_banner = render_network_warning_banner(["<wlan0> 接続中"])
    assert "cg-net-alert" in warn_banner
    assert "&lt;wlan0&gt;" in warn_banner
    assert "エアギャップ" not in warn_banner

    # 7. 利用者の目に触れる UI コードに「エアギャップ」が含まれていないこと
    root = Path(__file__).resolve().parent.parent
    ui_targets = [
        root / "app.py",
        root / "src/ui_components.py",
        root / "src/network_status.py",
        root / "scripts/desktop/cleangate-ui.desktop",
        root / "scripts/desktop/cleangate-shutdown.desktop",
        *sorted((root / "src/ui").rglob("*.py")),
        *sorted((root / "src/ui").rglob("*.css")),
    ]
    assert any(p.suffix == ".css" for p in ui_targets)
    assert any(p.parent.name == "settings_tabs" for p in ui_targets)
    for target in ui_targets:
        body = target.read_text(encoding="utf-8")
        rel = target.relative_to(root).as_posix()
        assert "エアギャップ" not in body, f"Client-facing file contains jargon: {rel}"


def test_mapping_files_deleted_on_all_exit_paths_and_errors(tmp_path: Path) -> None:
    """平文 PII 対照表 (mappings/*.mapping.json) が全出口経路・途中例外時に完全消去されることを検証."""
    paths = DataPaths(tmp_path / "LOCAL_DATA")
    usb_mount = tmp_path / "USB"
    usb_mount.mkdir()
    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    logger = AuditLogger(paths.audit_db)

    # 1. USB 承認出力
    o1 = ingest_uploaded_file("u1.txt", "電話: 090-1111-2222".encode("utf-8"), engine, logger, paths=paths)
    assert (paths.mappings / f"{o1.item_id}.mapping.json").exists()
    finalize_and_export_to_usb(usb_mount, logger, local_dict_source=engine.dictionary, paths=paths)
    assert list(paths.mappings.glob("*.mapping.json")) == []

    # 2. ダウンロード出力
    o2 = ingest_uploaded_file("u2.txt", "電話: 090-2222-3333".encode("utf-8"), engine, logger, paths=paths)
    assert (paths.mappings / f"{o2.item_id}.mapping.json").exists()
    finalize_and_collect_downloads(logger, local_dict_source=engine.dictionary, paths=paths)
    assert list(paths.mappings.glob("*.mapping.json")) == []

    # 3. 隔離
    o3 = ingest_uploaded_file("u3.txt", "担当: 山田太郎さん".encode("utf-8"), engine, logger, paths=paths)
    assert (paths.mappings / f"{o3.item_id}.mapping.json").exists()
    quarantine_item(o3.item_id, "テスト隔離", logger, paths=paths)
    assert list(paths.mappings.glob("*.mapping.json")) == []

    # 4. やり直し破棄
    o4 = ingest_uploaded_file("u4.txt", "施設: 宝塚NPOセンター".encode("utf-8"), engine, logger, paths=paths)
    assert (paths.mappings / f"{o4.item_id}.mapping.json").exists()
    assert discard_pending_items(paths, logger=logger) == 1
    assert list(paths.mappings.glob("*.mapping.json")) == []

    # 5. 旧互換 approve_to_clean
    o5 = ingest_uploaded_file("u5.txt", "電話: 090-3333-4444".encode("utf-8"), engine, logger, paths=paths)
    assert (paths.mappings / f"{o5.item_id}.mapping.json").exists()
    approve_to_clean(o5.item_id, "電話: [JP_PHONE_001]", logger, local_dict_source=engine.dictionary, paths=paths)
    assert list(paths.mappings.glob("*.mapping.json")) == []

    # 6. process_raw_file 途中例外時（log_event で失敗した場合も中間ファイル・対照表が孤児残存しないこと）
    class _FailingLogger(AuditLogger):
        def log_event(self, *args, **kwargs):
            if kwargs.get("action") == "ANONYMIZE" and kwargs.get("status") != "ERROR":
                raise RuntimeError("simulated log_event failure")
            return super().log_event(*args, **kwargs)

    failing_logger = _FailingLogger(paths.audit_db)
    o6 = ingest_uploaded_file("u6.txt", "電話: 090-4444-5555".encode("utf-8"), engine, failing_logger, paths=paths)
    assert o6.success is False
    assert list(paths.mappings.glob("*.mapping.json")) == []
    assert list(paths.anonymized.glob("*_anonymized.txt")) == []
    assert list(paths.processing.glob("*.meta.json")) == []


def test_cleangate_install_sh_has_venv_dep_check_and_lf_encoding() -> None:
    """cleangate-install.sh が UTF-8(BOMなし)/LF かつ必須パッケージ依存チェックを備えることを検証."""
    script_path = Path(__file__).resolve().parent.parent / "cleangate-install.sh"
    raw = script_path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), "cleangate-install.sh must not have BOM"
    assert b"\r\n" not in raw, "cleangate-install.sh must use LF line endings"
    text = raw.decode("utf-8")
    assert "cryptography" in text
    assert "MISSING_DEPS" in text


def test_same_filename_across_subfolders_no_collision(tmp_path: Path) -> None:
    """サブフォルダ横断の同名ファイル（内容違い・内容同一）を同時投入しても衝突・上書きしないことを検証."""
    paths = DataPaths(tmp_path / "LOCAL_DATA")
    usb_mount = tmp_path / "USB"
    usb_mount.mkdir()
    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    logger = AuditLogger(paths.audit_db)

    # 1. 同名・内容違い（report.txt × 2）と 同名・内容同一（report.txt × 1）の計 3 件を連続投入
    o1 = ingest_uploaded_file("report.txt", "連絡先A: 090-1111-1111\n".encode("utf-8"), engine, logger, paths=paths)
    o2 = ingest_uploaded_file("report.txt", "連絡先B: 090-2222-2222\n".encode("utf-8"), engine, logger, paths=paths)
    o3 = ingest_uploaded_file("report.txt", "連絡先A: 090-1111-1111\n".encode("utf-8"), engine, logger, paths=paths)

    assert o1.success and o2.success and o3.success
    assert len({o1.item_id, o2.item_id, o3.item_id}) == 3

    pending = list_pending_reviews(paths)
    assert len(pending) == 3

    # 2. 1件を隔離しても残り 2 件の生データコピーが消えず、隔離先にも正しい生データが保存されること
    quarantine_item(o1.item_id, "同名ファイル隔離テスト", logger, paths=paths)
    assert (paths.error / f"{o1.item_id}_raw.txt").read_text(encoding="utf-8") == "連絡先A: 090-1111-1111\n"

    remaining = list_pending_reviews(paths)
    assert len(remaining) == 2
    for rem in remaining:
        proc_name = rem.get("proc_filename", "")
        assert proc_name and (paths.processing / proc_name).is_file()

    # 3. 残り 2 件を USB へ一括保存すると連番で両方書き出され、一時ファイルが完全に消去されること
    summary = finalize_and_export_to_usb(usb_mount, logger, local_dict_source=engine.dictionary, paths=paths)
    assert summary.exported_count == 2
    assert len(set(summary.exported_names)) == 2
    out_dir = usb_mount / USB_OUTPUT_DIRNAME
    assert len(list(out_dir.glob("report_安全化*.txt"))) == 2
    assert list(paths.processing.glob("*_raw.*")) == []
    assert list(paths.processing.glob("*.meta.json")) == []


def test_recheck_exclusions_exact_match_admin_audit_and_pending_sync(tmp_path: Path) -> None:
    """敬称チェック誤検出の除外リストが完全一致・管理者専用・平文非記録・保留中警告同期を満たすことを検証."""
    import pytest

    paths = DataPaths(tmp_path / "LOCAL_DATA")
    paths.ensure_dirs()
    auth_store = AuthStore(paths.audit_db)
    admin_user = auth_store.create_initial_admin("admin01", "管理 太郎", "1234")
    op_user = auth_store.add_user("emp001", "業務 花子", "operator", "5678", actor_id="admin01")
    logger = AuditLogger(paths.audit_db, enforce_clock_guard=False)
    engine = JapaneseAnonymizer(paths.dictionary_db, use_presidio=False, seed_json_path=LOCAL_DICT_PATH)

    # 1. 一般ユーザーおよびロール偽装呼び出しは管理者権限ガードで拒否されること
    with pytest.raises(PermissionError):
        add_recheck_exclusion_with_audit(
            engine.dictionary,
            "同様",
            logger,
            auth_store=auth_store,
            operator=op_user.to_context(),
        )
    with pytest.raises(PermissionError):
        add_recheck_exclusion_with_audit(
            engine.dictionary,
            "同様",
            logger,
            auth_store=auth_store,
            operator_id="emp001",
            operator_name="業務 花子",
            operator_role="admin",
        )

    # 2. 保留中ファイル投入時は「同様」が要確認として検出されること
    outcome = ingest_uploaded_file(
        "memo_doyo.txt",
        "前回と同様に対応します。\n".encode("utf-8"),
        engine,
        logger,
        paths=paths,
        operator=admin_user.to_context(),
    )
    assert outcome.success is True
    assert [w.matched_text for w in outcome.recheck_warnings] == ["同様"]
    pending_before = list_pending_reviews(paths)
    assert len(pending_before) == 1
    assert item_needs_attention(pending_before[0]) is True

    # 3. 管理者が「同様」「一様」を除外登録すると保留中ファイルの警告が即時解消すること
    assert (
        add_recheck_exclusion_with_audit(
            engine.dictionary,
            "同様",
            logger,
            auth_store=auth_store,
            paths=paths,
            operator=admin_user.to_context(),
        )
        is True
    )
    assert (
        add_recheck_exclusion_with_audit(
            engine.dictionary,
            "一様",
            logger,
            auth_store=auth_store,
            paths=paths,
            operator=admin_user.to_context(),
        )
        is True
    )
    pending_after_add = list_pending_reviews(paths)
    assert pending_after_add[0]["recheck_warnings"] == []
    assert item_needs_attention(pending_after_add[0]) is False

    # 4. 完全一致と安全境界：
    #    - 「同様」「一様」は抑止
    #    - 「前回同様」は完全一致ではないため残る
    #    - 「太一様」「健一様」「誠一様」は末尾が「一様」でも実在人名として必ず残る
    #    - 電話・メール・住所・地元辞書・匿名化本体は一切抑止されない
    boundary_text = (
        "前回と同様に処理し、一様に配布した。"
        "なお前回同様の件で太一様・健一様・誠一様へ連絡: "
        "090-1234-5678 / test@example.jp / 東京都新宿区 / 宝塚市役所"
    )
    warns = recheck_anonymized_text(boundary_text, engine.dictionary)
    honorific_hits = [w.matched_text for w in warns if w.rule_name == "REMAINING_HONORIFIC_NAME"]
    assert "同様" not in honorific_hits
    assert "一様" not in honorific_hits
    assert "前回同様" in honorific_hits
    assert {"太一様", "健一様", "誠一様"}.issubset(set(honorific_hits))

    rule_names = {w.rule_name for w in warns}
    assert "REMAINING_PHONE" in rule_names
    assert "REMAINING_EMAIL" in rule_names
    assert "REMAINING_PREFECTURE_CITY" in rule_names
    assert any(r.startswith("REMAINING_LOCAL_DICT") for r in rule_names)

    # 匿名化本体（LocalDictionary）および REMAINING_LOCAL_DICT 警告は除外リストの影響を受けないこと
    assert engine.dictionary.add_term("PERSON", "同様", added_by="admin01") is True
    anon_res = engine.anonymize("同様の記載")
    assert "[PERSON_001]" in anon_res.anonymized_text
    local_dict_warns = recheck_anonymized_text("同様の記載", engine.dictionary)
    assert [w.rule_name for w in local_dict_warns] == ["REMAINING_LOCAL_DICT(PERSON)"]
    assert engine.dictionary.disable_term("PERSON", "同様", operator_id="admin01") is True

    # 5. 除外解除 → 保留中ファイルの警告が再び立ち上がり、再有効化で再び解消すること
    assert (
        disable_recheck_exclusion_with_audit(
            engine.dictionary,
            "同様",
            logger,
            auth_store=auth_store,
            paths=paths,
            operator=admin_user.to_context(),
        )
        is True
    )
    pending_after_disable = list_pending_reviews(paths)
    assert any(w["matched_text"] == "同様" for w in pending_after_disable[0]["recheck_warnings"])
    assert item_needs_attention(pending_after_disable[0]) is True

    assert (
        enable_recheck_exclusion_with_audit(
            engine.dictionary,
            "同様",
            logger,
            auth_store=auth_store,
            paths=paths,
            operator=admin_user.to_context(),
        )
        is True
    )
    pending_after_enable = list_pending_reviews(paths)
    assert pending_after_enable[0]["recheck_warnings"] == []

    # 6. 監査ログのハッシュチェーン健全性および語句本文の平文非保存を検証
    assert logger.verify_chain(record_audit=False).ok is True
    excl_logs = [
        row for row in logger.fetch_recent(30) if row["action"] in {"RECHECK_EXCL_ADD", "RECHECK_EXCL_DELETE"}
    ]
    assert len(excl_logs) == 4
    assert any(r["action"] == "RECHECK_EXCL_DELETE" for r in excl_logs)
    assert any("reactivated=1" in str(r["note"]) for r in excl_logs)
    for row in excl_logs:
        joined = " ".join(str(v) for v in row.values())
        assert "同様" not in joined
        assert "一様" not in joined
        assert "exclusions_sha256=" in str(row["note"])
