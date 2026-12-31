"""AI CleanGate MVP ユニット・統合テスト."""

from __future__ import annotations

import json
import os
from pathlib import Path

from src.anonymizer import (
    JapaneseAnonymizer,
    SpanMatch,
    _extract_doc_person_stems,
    _propagate_doc_persons,
    _resolve_overlaps,
)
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


def test_resolve_overlaps_prevents_domino_eviction_and_preserves_structured_pii() -> None:
    """Presidio の誤結合スパンによる連鎖押し出し（DAY-021.txt / CSV 再現）が起きないことを検証."""
    # 1. DAY-021.txt 3行目再現: JP_PHONE(13) <- DATE_TIME(19) <- EMAIL_ADDRESS(21)
    day021_spans = [
        SpanMatch(96, 104, "JP_POSTAL_CODE", 0.85, "090-1721", "regex"),
        SpanMatch(96, 109, "JP_PHONE", 0.90, "090-1721-4680", "regex"),
        SpanMatch(100, 119, "DATE_TIME", 0.85, "1721-4680 / member.", "presidio"),
        SpanMatch(112, 133, "EMAIL_ADDRESS", 0.95, "member.021@example.jp", "regex"),
        SpanMatch(119, 133, "ORGANIZATION", 0.85, "021@example.jp", "presidio"),
    ]
    resolved_day = _resolve_overlaps(day021_spans)
    assert [(m.entity_type, m.text) for m in resolved_day] == [
        ("JP_PHONE", "090-1721-4680"),
        ("EMAIL_ADDRESS", "member.021@example.jp"),
    ]

    # 2. 短いメール隣接時でも DATE_TIME(18) が JP_PHONE(13) / EMAIL(6) を切断しないこと
    short_email_spans = [
        SpanMatch(0, 13, "JP_PHONE", 0.90, "090-1721-4680", "regex"),
        SpanMatch(4, 22, "DATE_TIME", 0.85, "1721-4680 / a@b.jp", "presidio"),
        SpanMatch(16, 22, "EMAIL_ADDRESS", 0.95, "a@b.jp", "regex"),
    ]
    resolved_short = _resolve_overlaps(short_email_spans)
    assert [(m.entity_type, m.text) for m in resolved_short] == [
        ("JP_PHONE", "090-1721-4680"),
        ("EMAIL_ADDRESS", "a@b.jp"),
    ]

    # 3. dummy_daily_reports_50.csv 再現: 同長スパン衝突でも電話が消えないこと
    csv_spans = [
        SpanMatch(82, 94, "JP_PHONE", 0.90, "0798-26-5638", "regex"),
        SpanMatch(82, 110, "DATE_TIME", 0.85, "0798-26-5638 / daily.client.", "presidio"),
        SpanMatch(97, 125, "EMAIL_ADDRESS", 0.95, "daily.client.032@example.org", "regex"),
    ]
    resolved_csv = _resolve_overlaps(csv_spans)
    assert [(m.entity_type, m.text) for m in resolved_csv] == [
        ("JP_PHONE", "0798-26-5638"),
        ("EMAIL_ADDRESS", "daily.client.032@example.org"),
    ]

    # 4. 非定型スパン同士（地元辞書の短い語句 vs Presidio の長い人名）では長い方が優先されること
    name_spans = [
        SpanMatch(0, 2, "LOCAL_AREA", 0.95, "宝塚", "local_dict"),
        SpanMatch(0, 4, "PERSON", 0.85, "宝塚太郎", "presidio"),
    ]
    resolved_name = _resolve_overlaps(name_spans)
    assert [(m.entity_type, m.text) for m in resolved_name] == [("PERSON", "宝塚太郎")]

    # 5. 実エンジン（Presidio有効時含む）で DAY-021.txt 再現行・スラッシュ隣接住所・同梱サンプルを検証
    eng = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=True)
    day_line = "氏名: 池田さくら（社員番号: EMP-2021 / 連絡先: 090-1721-4680 / member.021@example.jp）"
    res_line = eng.anonymize(day_line)
    assert "090-1721-4680" not in res_line.anonymized_text
    assert "member.021@example.jp" not in res_line.anonymized_text
    assert "[JP_PHONE_001]" in res_line.anonymized_text
    assert "[EMAIL_ADDRESS_001]" in res_line.anonymized_text

    slash_addr = eng.anonymize("兵庫県宝塚市逆瀬川1-2-3/090-1721-4680")
    assert slash_addr.anonymized_text == "[JP_ADDRESS_001]/[JP_PHONE_001]"

    # 5.5 スペースなし郵便番号＋2文字県名住所でも数字の誤取り込み・住所脱落が起きないこと
    for tight_addr in (
        "〒460-0008愛知県名古屋市中区栄1-2-3",
        "〒665-0035兵庫県宝塚市逆瀬川1-2-3",
    ):
        for active_eng in (eng, JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)):
            tight_res = active_eng.anonymize(tight_addr)
            assert "460-0008" not in tight_res.anonymized_text
            assert "665-0035" not in tight_res.anonymized_text
            assert "愛知県" not in tight_res.anonymized_text
            assert "兵庫県" not in tight_res.anonymized_text
            assert recheck_anonymized_text(tight_res.anonymized_text, active_eng.dictionary) == []

    # 6. 3桁-4桁地番を含む住所が裸の JP_POSTAL_CODE に負けて都道府県・市区町村が露出しないこと
    addr_3_4_cases = [
        ("住所: 東京都新宿区西新宿100-1234", "東京都新宿区"),
        ("住所: 大阪府大阪市北区梅田105-0001", "大阪府大阪市北区"),
        ("住所: 愛知県名古屋市中区栄123-4567", "愛知県名古屋市中区"),
        ("住所: 兵庫県西宮市甲子園口321-4321", "兵庫県西宮市"),
        ("住所: 東京都渋谷区恵比寿123-4567", "東京都渋谷区"),
    ]
    eng_regex_only = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)
    for addr_text, must_hide in addr_3_4_cases:
        for active_eng in (eng, eng_regex_only):
            addr_res = active_eng.anonymize(addr_text)
            assert must_hide not in addr_res.anonymized_text, (
                f"Address leaked ({active_eng.engine_mode}): {addr_text} -> {addr_res.anonymized_text}"
            )
            assert not any(
                w.rule_name == "REMAINING_PREFECTURE_CITY"
                for w in recheck_anonymized_text(addr_res.anonymized_text, active_eng.dictionary)
            )

    # 都道府県なし住所（Presidio LOCATION）と裸の 3桁-4桁地番の衝突でも住所全体が優先されること
    loc_3_4 = _resolve_overlaps(
        [
            SpanMatch(4, 18, "LOCATION", 0.85, "渋谷区恵比寿123-4567", "presidio"),
            SpanMatch(10, 18, "JP_POSTAL_CODE", 0.85, "123-4567", "regex"),
        ]
    )
    assert [(m.entity_type, m.text) for m in loc_3_4] == [("LOCATION", "渋谷区恵比寿123-4567")]

    # 7. 建物名・部屋番号まで含む長い Presidio LOCATION が、空白終端の短い JP_ADDRESS に潰されないこと
    #    一方、都道府県を欠落させて部分重複する Presidio LOCATION は JP_ADDRESS を潰さないこと
    apt_spans = _resolve_overlaps(
        [
            SpanMatch(0, 14, "JP_ADDRESS", 0.85, "兵庫県宝塚市逆瀬川1-2-3", "regex"),
            SpanMatch(0, 29, "LOCATION", 0.85, "兵庫県宝塚市逆瀬川1-2-3 宝塚グランドハイツ301号室", "presidio"),
        ]
    )
    assert [(m.entity_type, m.text) for m in apt_spans] == [
        ("LOCATION", "兵庫県宝塚市逆瀬川1-2-3 宝塚グランドハイツ301号室")
    ]
    partial_loc_spans = _resolve_overlaps(
        [
            SpanMatch(0, 15, "JP_ADDRESS", 0.85, "兵庫県宝塚市逆瀬川6-13-3", "regex"),
            SpanMatch(3, 19, "LOCATION", 0.85, "宝塚市逆瀬川6-13-3（最寄駅", "presidio"),
        ]
    )
    assert [(m.entity_type, m.text) for m in partial_loc_spans] == [
        ("JP_ADDRESS", "兵庫県宝塚市逆瀬川6-13-3")
    ]
    bracket_overflow_spans = _resolve_overlaps(
        [
            SpanMatch(0, 15, "JP_ADDRESS", 0.85, "兵庫県宝塚市逆瀬川6-13-3", "regex"),
            SpanMatch(0, 16, "LOCATION", 0.85, "兵庫県宝塚市逆瀬川6-13-3（", "presidio"),
        ]
    )
    assert [(m.entity_type, m.text) for m in bracket_overflow_spans] == [
        ("JP_ADDRESS", "兵庫県宝塚市逆瀬川6-13-3")
    ]
    merged_apt_spans = _resolve_overlaps(
        [
            SpanMatch(0, 14, "JP_ADDRESS", 0.85, "兵庫県伊丹市中央4-1-12", "regex"),
            SpanMatch(3, 26, "LOCATION", 0.85, "伊丹市中央4-1-12 メゾンさくら240号室", "presidio"),
        ]
    )
    assert [(m.entity_type, m.text) for m in merged_apt_spans] == [
        ("LOCATION", "兵庫県伊丹市中央4-1-12 メゾンさくら240号室")
    ]
    if eng._analyzer is not None:
        apt_res = eng.anonymize("現住所: 〒664-0851 兵庫県伊丹市中央4-1-12 ハイム中山320号室")
        assert "ハイム中山320号室" not in apt_res.anonymized_text
        assert "664-0851" not in apt_res.anonymized_text

    sample_csv = Path(__file__).resolve().parent / "sample_data" / "dummy_daily_reports_50.csv"
    if sample_csv.is_file():
        csv_out = eng.anonymize(sample_csv.read_text(encoding="utf-8"))
        assert "0798-26-5638" not in csv_out.anonymized_text


def test_phone_postal_mynumber_unicode_hyphen_and_fullwidth_variants() -> None:
    """全角数字・各種Unicodeハイフン・括弧・国際表記の電話番号等を匿名化・再検査双方で捕捉することを検証."""
    engine = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=False)

    phone_variants = [
        "090-1721-4680",
        "090\u20101721\u20104680",  # Unicode hyphen
        "090\u20111721\u20114680",  # Non-breaking hyphen
        "090\u22121721\u22124680",  # Minus sign
        "090\u20131721\u20134680",  # En dash
        "090\u20151721\u20154680",  # Horizontal bar
        "090\u30fc1721\u30fc4680",  # Katakana prolonged sound mark
        "090\uff0d1721\uff0d4680",  # Full-width hyphen-minus
        "０９０－１７２１－４６８０",
        "０９０-１７２１-４６８０",
        "090(1721)4680",
        "03（1234）5678",
        "+81-90-1721-4680",
        "＋８１－９０－１７２１－４６８０",
        "０９０１７２１４６８０",
    ]
    for raw_phone in phone_variants:
        res = engine.anonymize(f"連絡先: {raw_phone} まで")
        assert raw_phone not in res.anonymized_text, f"Phone leaked: {raw_phone!r} -> {res.anonymized_text!r}"
        assert "[JP_PHONE_001]" in res.anonymized_text, f"Expected JP_PHONE for {raw_phone!r}: {res.anonymized_text!r}"
        assert recheck_anonymized_text(res.anonymized_text, engine.dictionary) == []
        # 未マスク時は rechecker.py 側でも確実に REMAINING_PHONE で捕捉すること
        warns = recheck_anonymized_text(f"連絡先: {raw_phone} まで", engine.dictionary)
        assert any(w.rule_name == "REMAINING_PHONE" for w in warns), f"Rechecker missed {raw_phone!r}: {warns}"

    # 郵便番号・マイナンバーの全角ハイフンおよび同一行スペース区切りも匿名化・再検査双方で捕捉すること
    res_other = engine.anonymize(
        "郵便: 〒６６５－００３５ / 〒 665-0035 / 番号: １２３４－５６７８－９０１２ / 1234 5678 9012"
    )
    assert "[JP_POSTAL_CODE_001]" in res_other.anonymized_text
    assert "[JP_POSTAL_CODE_002]" in res_other.anonymized_text
    assert "[JP_MY_NUMBER_001]" in res_other.anonymized_text
    assert "[JP_MY_NUMBER_002]" in res_other.anonymized_text
    assert recheck_anonymized_text(res_other.anonymized_text, engine.dictionary) == []
    warns_other = recheck_anonymized_text(
        "郵便: 〒６６５－００３５ / 〒 665-0035 / 番号: １２３４－５６７８－９０１２ / 1234 5678 9012",
        engine.dictionary,
    )
    assert {"REMAINING_POSTAL", "REMAINING_12DIGITS"}.issubset({w.rule_name for w in warns_other})
    assert sum(1 for w in warns_other if w.rule_name == "REMAINING_POSTAL") == 2
    assert sum(1 for w in warns_other if w.rule_name == "REMAINING_12DIGITS") == 2

    # 勤務時間（波ダッシュ）・一般日付・改行を跨ぐ括弧付き数値・改行区切り4桁×3行・〒\n郵便番号を改行跨ぎ誤結合しないこと
    safe_text = (
        "日付: 2026-02-17 / 勤務時間: 09:00〜18:00（休憩 12:00〜13:00）\n"
        "合計: 0100\n(2026) 1000円\n"
        "コード: 0123\n(4567)\n8901\n"
        "行数: 1234\n5678\n9012"
    )
    res_safe = engine.anonymize(safe_text)
    assert "JP_PHONE" not in res_safe.entity_counts
    assert "JP_MY_NUMBER" not in res_safe.entity_counts
    assert "0100\n(2026) 1000円" in res_safe.anonymized_text
    assert "0123\n(4567)\n8901" in res_safe.anonymized_text
    assert "1234\n5678\n9012" in res_safe.anonymized_text
    safe_warns = recheck_anonymized_text(safe_text, engine.dictionary)
    assert not any(w.rule_name in ("REMAINING_PHONE", "REMAINING_12DIGITS") for w in safe_warns)

    res_postal_nl = engine.anonymize("郵便: 〒\n665-0035")
    assert res_postal_nl.anonymized_text == "郵便: 〒\n[JP_POSTAL_CODE_001]"
    warns_postal_nl = recheck_anonymized_text("郵便: 〒\n665-0035", engine.dictionary)
    assert [(w.rule_name, w.matched_text) for w in warns_postal_nl] == [("REMAINING_POSTAL", "665-0035")]


def test_doc_person_propagation_catches_missed_honorifics_without_false_positives() -> None:
    """同一文書内の既出 PERSON 伝播が敬称付き再出現を補完しつつ、一般語・曜日・他姓への誤伝播を防ぐことを検証."""
    # 1. 語幹抽出の境界条件（フルネーム・々含む3文字姓・空白区切り・1文字姓＋ひらがな・曜日/一般語除外）
    stems = _extract_doc_person_stems(
        [
            SpanMatch(0, 4, "PERSON", 0.85, "山田拓也", "presidio"),
            SpanMatch(5, 10, "PERSON", 0.85, "佐々木健太", "presidio"),
            SpanMatch(11, 15, "PERSON", 0.85, "森 花子", "presidio"),
            SpanMatch(16, 20, "PERSON", 0.85, "林さくら", "presidio"),
            SpanMatch(21, 25, "PERSON", 0.85, "同前太郎", "presidio"),
            SpanMatch(26, 27, "PERSON", 0.85, "金", "presidio"),  # 曜日誤検出ノイズ
            SpanMatch(28, 31, "PERSON", 0.85, "担当者", "presidio"),  # 一般役職ノイズ
            SpanMatch(32, 36, "PERSON", 0.85, "山本部長", "presidio"),  # 「〜本＋部長」の姓破壊防止
            SpanMatch(37, 41, "PERSON", 0.85, "藤本部長", "presidio"),
            SpanMatch(42, 47, "PERSON", 0.85, "山田本部長", "presidio"),
            SpanMatch(48, 53, "PERSON", 0.85, "たけちゃん", "presidio"),  # ひらがな愛称の途中誤伝播防止
            SpanMatch(54, 59, "PERSON", 0.85, "あやちゃん", "presidio"),
            SpanMatch(60, 64, "PERSON", 0.85, "ひろくん", "presidio"),
            SpanMatch(65, 68, "PERSON", 0.85, "支店長", "presidio"),  # 単独役職の1文字ノイズ防止
            SpanMatch(69, 72, "PERSON", 0.85, "本部長", "presidio"),
            SpanMatch(73, 76, "PERSON", 0.85, "副部長", "presidio"),
            SpanMatch(77, 80, "PERSON", 0.85, "副社長", "presidio"),
            SpanMatch(81, 85, "PERSON", 0.85, "森支店長", "presidio"),
            SpanMatch(86, 89, "PERSON", 0.85, "林陽子", "presidio"),
        ]
    )
    assert "山田" in stems and "山田拓也" in stems
    assert "佐々木" in stems and "佐々" not in stems
    assert "森" in stems and "林" in stems
    assert "同前" in stems and "同" not in stems  # 「同様」への誤伝播を防ぐ
    assert "金" not in stems
    assert "担当者" not in stems
    assert "山本" in stems and "山" not in stems
    assert "藤本" in stems and "藤" not in stems
    assert "山田本" not in stems
    assert "支" not in stems and "副" not in stems and "森支" not in stems
    assert "たけ" not in stems and "あや" not in stems and "ひろ" not in stems

    # 2. 左境界（小山田様）・右境界（山田太郎様）・一般語（同様）・ひらがな途中語（しいたけさん等）・既存スパン非破壊を検証
    sample = (
        "担当は山田拓也・佐々木健太・同前太郎・林さくら・藤本部長・たけちゃん・あやちゃん・ひろくんです。"
        "なお株式会社の山田様、佐々木様、林さん、藤本様へ連絡済み。"
        "別件の小山田様、山田太郎様、しいたけさん、さあやちゃん、ちひろくん、山様、および同様の対応については確認中。"
    )
    seed_matches = [
        SpanMatch(sample.index("山田拓也"), sample.index("山田拓也") + 4, "PERSON", 0.85, "山田拓也", "presidio"),
        SpanMatch(sample.index("佐々木健太"), sample.index("佐々木健太") + 5, "PERSON", 0.85, "佐々木健太", "presidio"),
        SpanMatch(sample.index("同前太郎"), sample.index("同前太郎") + 4, "PERSON", 0.85, "同前太郎", "presidio"),
        SpanMatch(sample.index("林さくら"), sample.index("林さくら") + 4, "PERSON", 0.85, "林さくら", "presidio"),
        SpanMatch(sample.index("藤本部長"), sample.index("藤本部長") + 4, "PERSON", 0.85, "藤本部長", "presidio"),
        SpanMatch(sample.index("たけちゃん"), sample.index("たけちゃん") + 5, "PERSON", 0.85, "たけちゃん", "presidio"),
        SpanMatch(sample.index("あやちゃん"), sample.index("あやちゃん") + 5, "PERSON", 0.85, "あやちゃん", "presidio"),
        SpanMatch(sample.index("ひろくん"), sample.index("ひろくん") + 4, "PERSON", 0.85, "ひろくん", "presidio"),
    ]
    propagated = _propagate_doc_persons(sample, seed_matches)
    added_texts = [m.text for m in propagated if m.source == "doc_person_propagation"]
    assert added_texts == ["山田", "佐々木", "林", "藤本"]
    # 元の 8 件がすべてそのまま維持されていること
    assert len(propagated) == len(seed_matches) + 4
    # 「小山田様」「山田太郎様」「しいたけさん」「さあやちゃん」「ちひろくん」「山様」「同様」へ一切誤伝播しないこと
    for blocked in ("小山田様", "山田太郎様", "しいたけさん", "さあやちゃん", "ちひろくん", "山様", "同様"):
        b_start = sample.index(blocked)
        b_end = b_start + len(blocked)
        assert not any(
            m.start < b_end and m.end > b_start for m in propagated if m.source == "doc_person_propagation"
        ), f"Unexpected propagation inside {blocked}"

    # 3. 実エンジン（Presidio有効時）で DAY-001〜DAY-021 の報告7件がすべて匿名化されること
    eng = JapaneseAnonymizer(LOCAL_DICT_PATH, use_presidio=True)
    if eng._analyzer is not None:
        eval_dir = Path(__file__).resolve().parent / "eval_300_txt" / "日報"
        if eval_dir.is_dir():
            for fname, target in (
                ("DAY-001.txt", "田中様"),
                ("DAY-004.txt", "山田様"),
                ("DAY-008.txt", "佐藤様"),
                ("DAY-010.txt", "小林様"),
                ("DAY-012.txt", "山崎様"),
                ("DAY-018.txt", "阿部様"),
                ("DAY-021.txt", "090-1721-4680"),
                ("DAY-021.txt", "山崎様"),
            ):
                fp = eval_dir / fname
                if fp.is_file():
                    out = eng.anonymize(fp.read_text(encoding="utf-8")).anonymized_text
                    assert target not in out, f"{fname} still contains {target}"
                    assert "同様" in out, f"{fname} falsely anonymized 同様"
