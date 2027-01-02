"""Phase 4 周辺整理・境界条件テスト（タッチパッド・文書読込・ネットワーク・PBKDF2互換・資料/ベンチ基盤・未使用importゼロ）."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
from pathlib import Path
import secrets
import sys

from docx import Document
import openpyxl
import pytest

from src import auth as auth_mod
from src.loaders import DocumentLoadError, extract_text_with_info
from src.network_status import _check_linux_status, _check_windows_status, check_network_status

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _load_script_module(script_path: Path, mod_name: str):
    spec = importlib.util.spec_from_file_location(mod_name, script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception:
        sys.modules.pop(mod_name, None)
        raise
    return mod


def test_touchpad_script_and_service_unit_invariants() -> None:
    """fix-touchpad-permanently.sh および reload-touchpad.service の安全性・エンコーディング不変条件を検証."""
    tp_sh = PROJECT_ROOT / "scripts" / "fix-touchpad-permanently.sh"
    tp_svc = PROJECT_ROOT / "scripts" / "reload-touchpad.service"
    assert tp_sh.is_file() and tp_svc.is_file()

    for path in (tp_sh, tp_svc):
        raw = path.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"BOM found: {path}"
        assert b"\r\n" not in raw, f"CRLF found: {path}"

    sh_text = tp_sh.read_text(encoding="utf-8")
    assert sh_text.startswith("#!/usr/bin/env bash\n")
    assert sh_text.count("set -euo pipefail") >= 2
    assert "has_ftcs1000_device" in sh_text
    assert "/sys/bus/i2c/devices/i2c-FTCS1000*" in sh_text
    assert "/sys/bus/hid/devices/*2808:0102*" in sh_text
    assert "--force" in sh_text
    assert "/etc/udev/rules.d/99-ftcs1000-no-autosuspend.rules" in sh_text
    assert "reload-touchpad-resume.service" in sh_text

    svc_text = tp_svc.read_text(encoding="utf-8")
    assert "[Unit]" in svc_text and "[Service]" in svc_text and "[Install]" in svc_text
    assert "/usr/local/sbin/reload-touchpad" in svc_text


def test_loaders_mixed_newlines_docx_tables_xlsx_and_corrupt_binary(tmp_path: Path) -> None:
    """loaders.py の混在改行正規化・DOCX段落＋表抽出・XLSX複数シート抽出・破損バイナリ例外ラップを検証."""
    # 1. CRLF / CR / LF 混在テキストの統一 LF 正規化
    mixed_txt = tmp_path / "mixed.txt"
    mixed_txt.write_bytes("1行目\r\n2行目\r3行目\n".encode("utf-8"))
    extracted = extract_text_with_info(mixed_txt)
    assert "\r" not in extracted.text
    assert extracted.text.splitlines() == ["1行目", "2行目", "3行目"]
    assert extracted.newline_converted is True

    # 2. DOCX 段落＋テーブルセル抽出
    docx_path = tmp_path / "report.docx"
    doc = Document()
    doc.add_paragraph("相談記録タイトル")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "氏名"
    tbl.cell(0, 1).text = "山田 太郎"
    tbl.cell(1, 0).text = "連絡先"
    tbl.cell(1, 1).text = "090-1234-5678"
    doc.save(str(docx_path))
    docx_doc = extract_text_with_info(docx_path)
    assert "相談記録タイトル" in docx_doc.text
    assert "山田 太郎" in docx_doc.text
    assert "090-1234-5678" in docx_doc.text

    # 3. XLSX 複数シート抽出
    xlsx_path = tmp_path / "sheet.xlsx"
    wb = openpyxl.Workbook()
    ws1 = wb.active
    assert ws1 is not None
    ws1.title = "一覧"
    ws1.append(["氏名", "備考"])
    ws1.append(["佐藤 花子", "確認済"])
    ws2 = wb.create_sheet("詳細")
    ws2.append(["電話番号", "080-9999-0000"])
    wb.save(str(xlsx_path))
    xlsx_doc = extract_text_with_info(xlsx_path)
    assert "佐藤 花子" in xlsx_doc.text
    assert "080-9999-0000" in xlsx_doc.text

    # 4. 破損 DOCX / XLSX / PDF が DocumentLoadError にラップされること
    for ext in (".docx", ".xlsx", ".pdf"):
        bad = tmp_path / f"corrupt{ext}"
        bad.write_bytes(b"NOT_A_VALID_DOCUMENT_PAYLOAD")
        with pytest.raises(DocumentLoadError):
            extract_text_with_info(bad)


def test_network_status_ipv6_windows_and_unsupported_os_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Linux IPv6 デフォルトルート検知・Windows 検査不能 Fail-Closed・非対応 OS Fail-Closed を検証."""
    sys_net = tmp_path / "net"
    (sys_net / "lo").mkdir(parents=True)
    proc_mod = tmp_path / "modules"
    proc_mod.write_text("ext4 100 1 - Live 0x0\n", encoding="utf-8")
    proc_v4 = tmp_path / "route"
    proc_v4.write_text("Iface\tDestination\tGateway\tFlags\n", encoding="utf-8")
    proc_v6 = tmp_path / "ipv6_route"

    # IPv6 デフォルトルートなし → 遮断中
    proc_v6.write_text("", encoding="utf-8")
    ok_status = _check_linux_status(
        sys_class_net=sys_net,
        proc_modules=proc_mod,
        proc_net_route=proc_v4,
        proc_net_ipv6_route=proc_v6,
    )
    assert ok_status.is_isolated is True

    # IPv6 ::/0 デフォルトルート (RTF_UP=0x1) あり → 外部通信有効検知
    proc_v6.write_text(
        f"{'0' * 32} 00 {'0' * 32} 00 {'0' * 32} 00000064 00000001 00000000 00000003 eth0\n",
        encoding="utf-8",
    )
    v6_status = _check_linux_status(
        sys_class_net=sys_net,
        proc_modules=proc_mod,
        proc_net_route=proc_v4,
        proc_net_ipv6_route=proc_v6,
    )
    assert v6_status.is_isolated is False
    assert any("IPv6" in r and "eth0" in r for r in v6_status.reasons)

    # Windows 全プローブ失敗時は Fail-Closed (is_isolated=False)
    monkeypatch.setattr("src.network_status.socket.gethostname", lambda: (_ for _ in ()).throw(OSError("no host")))
    monkeypatch.setattr(
        "src.network_status.subprocess.run",
        lambda *a, **kw: (_ for _ in ()).throw(OSError("no ipconfig")),
    )
    win_status = _check_windows_status()
    assert win_status.is_isolated is False
    assert len(win_status.reasons) >= 1

    # 非対応 OS は Fail-Closed（環境変数オーバーライドがない状態で判定）
    monkeypatch.delenv("CLEANGATE_FORCE_NET_STATUS", raising=False)
    monkeypatch.setattr("src.network_status.platform.system", lambda: "FreeBSD")
    other_status = check_network_status()
    assert other_status.is_isolated is False


def test_auth_legacy_pbkdf2_pin_hash_verification_and_authenticate(tmp_path: Path, make_jst) -> None:
    """PBKDF2 形式のレガシー PIN ハッシュ検証および AuthStore.authenticate 互換経路を検証."""
    salt_bytes = secrets.token_bytes(16)
    salt_hex = salt_bytes.hex()
    dk = hashlib.pbkdf2_hmac("sha256", b"4321", salt_bytes, 1000, dklen=auth_mod.SCRYPT_DKLEN)
    stored_pbkdf2 = f"pbkdf2_sha256$1000${dk.hex()}"

    assert auth_mod.verify_pin_hash("4321", salt_hex, stored_pbkdf2) is True
    assert auth_mod.verify_pin_hash("9999", salt_hex, stored_pbkdf2) is False
    assert auth_mod.verify_pin_hash("abcd", salt_hex, stored_pbkdf2) is False
    assert auth_mod.verify_pin_hash("4321", "not-hex!", stored_pbkdf2) is False

    # DB に PBKDF2 ハッシュが格納されたユーザーでも authenticate() が正常成功すること
    store = auth_mod.AuthStore(tmp_path / "auth_pbkdf2.db")
    t0 = make_jst(2026, 12, 1, 9, 0, 0)
    store.create_initial_admin("admin01", "管理 太郎", "1234", now=t0)
    with store._connect() as conn:
        conn.execute(
            "UPDATE users SET pin_salt = ?, pin_hash = ? WHERE operator_id = 'admin01'",
            (salt_hex, stored_pbkdf2),
        )
        conn.commit()
    res = store.authenticate("admin01", "4321", now=t0)
    assert res.ok is True and res.user is not None and res.user.operator_id == "admin01"


def test_unused_dependency_removed_and_tests_have_no_unused_top_level_imports() -> None:
    """未使用依存 presidio-anonymizer 撤去および tests/*.py のトップレベル未使用 import 0 件を検証."""
    req_txt = (PROJECT_ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert "presidio-anonymizer" not in req_txt
    install_sh = (PROJECT_ROOT / "cleangate-install.sh").read_text(encoding="utf-8")
    assert "presidio_anonymizer" not in install_sh

    for py_path in sorted((PROJECT_ROOT / "tests").glob("*.py")):
        tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
        imports: dict[str, int] = {}
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports[alias.asname or alias.name.split(".")[0]] = node.lineno
            elif isinstance(node, ast.ImportFrom) and node.module != "__future__":
                for alias in node.names:
                    imports[alias.asname or alias.name] = node.lineno
        used_names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        unused = [(name, line) for name, line in imports.items() if name not in used_names]
        assert unused == [], f"Unused top-level imports in {py_path.name}: {unused}"


def test_dev_only_deck_theme_and_benchmark_helpers_if_present() -> None:
    """開発リポジトリに存在する資料テーマ SSOT およびベンチマーク修正ヘルパーを検証."""
    deck_theme_path = PROJECT_ROOT / "scripts" / "deck_theme.py"
    if deck_theme_path.is_file():
        dt = _load_script_module(deck_theme_path, "deck_theme_test_mod")
        assert dt.BRAND_HEX["KEY"] == "#125440"
        assert dt.BRAND_HEX["KEY_MID"] == "#1F6E56"
        assert dt.BRAND_HEX["ACCENT"] == "#D93848"
        assert dt.BRAND_HEX["TEXT"] == "#16231F"
        assert dt.hex_to_rgb("#1F6E56") == (0x1F, 0x6E, 0x56)
        assert dt.hex_to_rgba("#1F6E56", 128) == (0x1F, 0x6E, 0x56, 128)
        req_docs = PROJECT_ROOT / "requirements-docs.txt"
        assert req_docs.is_file()
        assert "python-pptx" in req_docs.read_text(encoding="utf-8")

    b50_path = PROJECT_ROOT / "scripts" / "benchmark_50.py"
    if b50_path.is_file():
        b50 = _load_script_module(b50_path, "bench50_test_mod")
        # n=50 の nearest-rank p95 は 48番目 (index 47) であること
        assert b50.compute_p95([float(i) for i in range(1, 51)]) == 48.0
        assert b50.compute_p95([]) == 0.0

    bdict_path = PROJECT_ROOT / "scripts" / "benchmark_dictionary.py"
    if bdict_path.is_file():
        bdict = _load_script_module(bdict_path, "benchdict_test_mod")
        diverse = bdict._generate_diverse_terms(30)
        assert "PERSON" in diverse and "LOCAL_PERSON" not in diverse
        sampled = bdict.sample_uniform_terms([f"t{i}" for i in range(1000)], limit=50)
        assert len(sampled) == 50
        assert sampled[0] == "t0" and int(sampled[-1][1:]) >= 950

    bllm_path = PROJECT_ROOT / "scripts" / "benchmark_llm.py"
    if bllm_path.is_file():
        bllm = _load_script_module(bllm_path, "benchllm_test_mod")
        safe = bllm.sanitize_model_filename("hf.co/org/gemma4:e4b-q4")
        assert "/" not in safe and "\\" not in safe and ":" not in safe
        assert safe == "hf.co_org_gemma4_e4b-q4"
