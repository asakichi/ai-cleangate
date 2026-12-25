"""管理者専用の育成辞書エクスポート／マージインポート ＆ 更新辞書 USB 安全マージ（audit_and_auth_spec.md §8.4）.

- 出力前 2 段階ガード（機密持ち出し警告同意 ＋ 管理者 PIN 再認証）
- USB:/辞書_出力/ への CSV ＋ JSON ＋ .sha256（または任意パスフレーズ暗号化 .cgdict ＋ .sha256）出力
- 他拠点辞書（JSON / CSV / 暗号化 .cgdict）の顧客資産非破壊マージ取込
- 署名付き更新辞書 USB（.sha256 必須検証）のワンクリック安全マージ取込
- 全操作を監査ログ（DICT_EXPORT / DICT_IMPORT / DICT_PACK_IMPORT）へ記録（語句本文は非保存）
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
import io
import json
from pathlib import Path
import tempfile
from typing import Any, Sequence

from src.audit_log import AuditLogger, _now_jst
from src.auth import AuthStore, has_permission
from src.config import USB_DICT_EXPORT_DIRNAME, find_usb_mounts
from src.crypto_archive import (
    CryptoArchiveError,
    compute_file_sha256,
    decrypt_archive_to_directory,
    encrypt_directory_to_archive,
    validate_passphrase,
    verify_sha256_sidecar,
    write_sha256_sidecar,
)
from src.dictionary import LocalDictionary, PackImportResult

DICT_EXPORT_CSV_COLUMNS: tuple[str, ...] = (
    "category",
    "term",
    "source",
    "is_active",
    "added_by",
    "updated_at",
)
VALID_EXPORT_SCOPES = ("user_custom", "all_active")


@dataclass(frozen=True)
class DictExportResult:
    """育成辞書エクスポートの実行結果."""

    ok: bool
    message: str
    dest_dir: Path | None = None
    csv_path: Path | None = None
    json_path: Path | None = None
    sha256_path: Path | None = None
    archive_path: Path | None = None
    output_sha256: str = ""
    dictionary_sha256: str = ""
    term_count: int = 0
    scope: str = ""
    encrypted: bool = False
    auth_failed: bool = False


@dataclass(frozen=True)
class DictTransferImportResult:
    """他拠点辞書インポート／更新辞書パック取込の実行結果."""

    ok: bool
    message: str
    pack_result: PackImportResult | None = None
    source_format: str = ""


@dataclass(frozen=True)
class DiscoveredDictPack:
    """USB 内で自動検出された署名付き更新辞書パック情報."""

    path: Path
    sha256_path: Path
    pack_id: str
    pack_name: str
    pack_type: str
    version: str
    term_count: int


def _unique_path(dest_dir: Path, stem: str, suffix: str) -> Path:
    candidate = dest_dir / f"{stem}{suffix}"
    if not candidate.exists():
        return candidate
    idx = 2
    while True:
        candidate = dest_dir / f"{stem}_{idx}{suffix}"
        if not candidate.exists():
            return candidate
        idx += 1


def _assert_transfer_admin(
    operator_id: str,
    operator_role: str,
    auth_store: AuthStore | None = None,
) -> None:
    if not has_permission(operator_role, "manage_dictionary_transfer"):
        raise PermissionError("辞書のエクスポート・一括取込は管理者のみ実行できます。")
    if auth_store is not None:
        user = auth_store.get_user(operator_id)
        if user is None or not user.is_active or not has_permission(user.role, "manage_dictionary_transfer"):
            raise PermissionError("辞書のエクスポート・一括取込は有効な管理者アカウントのみ実行できます。")


def _build_csv_bytes(rows: list[dict[str, Any]], *, encoding: str = "utf-8-sig") -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(DICT_EXPORT_CSV_COLUMNS)
    for row in rows:
        writer.writerow([row.get(col, "") for col in DICT_EXPORT_CSV_COLUMNS])
    return buf.getvalue().encode(encoding)


def export_dictionary_to_usb(
    dictionary: LocalDictionary,
    usb_mount: Path,
    logger: AuditLogger,
    auth_store: AuthStore,
    *,
    scope: str,
    consent_confirmed: bool,
    admin_pin: str,
    operator_id: str,
    operator_name: str,
    operator_role: str = "admin",
    encrypt: bool = False,
    passphrase: str = "",
    csv_encoding: str = "utf-8-sig",
    now: datetime | None = None,
) -> DictExportResult:
    """育成辞書を USB:/辞書_出力/ へ書き出し、DICT_EXPORT 監査ログを記録する."""
    if not has_permission(operator_role, "manage_dictionary_transfer"):
        raise PermissionError("辞書のエクスポートは管理者のみ実行できます。")
    if scope not in VALID_EXPORT_SCOPES:
        return DictExportResult(
            ok=False,
            message=f"出力対象の指定が不正です（{scope}）。",
            scope=scope,
        )
    if not consent_confirmed:
        return DictExportResult(
            ok=False,
            message="機密情報持ち出し警告への確認チェックを入れてから実行してください。",
            scope=scope,
        )

    now_dt = _now_jst(now)

    # 1. 管理者 PIN 再認証 ＋ DB 実ロール再検証（§8.4 必須）
    auth_res = auth_store.verify_pin(operator_id, admin_pin, now=now_dt)
    if not auth_res.ok:
        fail_status = "BLOCKED" if auth_res.locked_remaining_seconds > 0 else "WARN"
        note_parts = [f"target_id={operator_id}", "context=dict_export_reauth"]
        if auth_res.locked_remaining_seconds > 0:
            note_parts.append(f"locked_sec={auth_res.locked_remaining_seconds}")
        logger.log_event(
            action="LOGIN_FAIL",
            status=fail_status,
            note="; ".join(note_parts),
            operator_id=operator_id,
            operator_name=operator_name,
            operator_role=operator_role,
            timestamp=now_dt,
        )
        return DictExportResult(
            ok=False,
            message=auth_res.error or "管理者 PIN の再認証に失敗しました。",
            scope=scope,
            auth_failed=True,
        )
    if (
        auth_res.user is None
        or not auth_res.user.is_active
        or not has_permission(auth_res.user.role, "manage_dictionary_transfer")
    ):
        raise PermissionError("辞書のエクスポートは有効な管理者アカウントのみ実行できます。")

    # 2. 時刻異常ガード
    logger.assert_clock_safe(
        now=now_dt,
        operator_id=auth_res.user.operator_id,
        operator_name=auth_res.user.display_name,
        operator_role=auth_res.user.role,
    )

    if encrypt:
        try:
            validate_passphrase(passphrase)
        except CryptoArchiveError as exc:
            return DictExportResult(ok=False, message=str(exc), scope=scope, encrypted=True)

    payload = dictionary.export_terms_payload(scope=scope)
    csv_rows = dictionary.export_terms_csv_rows(scope=scope)
    term_count = int(payload.get("term_count", 0))
    dict_sha256 = dictionary.dictionary_sha256

    json_bytes = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    csv_bytes = _build_csv_bytes(csv_rows, encoding=csv_encoding)

    dest_dir = Path(usb_mount) / USB_DICT_EXPORT_DIRNAME
    dest_dir.mkdir(parents=True, exist_ok=True)
    date_tag = now_dt.strftime("%Y%m%d")
    base_stem = f"dictionary_{scope}_{date_tag}"

    if encrypt:
        with tempfile.TemporaryDirectory(prefix="cleangate_dict_exp_") as tmp_str:
            stage_dir = Path(tmp_str)
            (stage_dir / f"{base_stem}.csv").write_bytes(csv_bytes)
            (stage_dir / f"{base_stem}.json").write_bytes(json_bytes)
            archive_target = _unique_path(dest_dir, base_stem, ".cgdict")
            enc_res = encrypt_directory_to_archive(
                stage_dir,
                archive_target,
                passphrase,
                archive_type="dict_export",
            )

        logger.log_event(
            action="DICT_EXPORT",
            status="PASS",
            filename=enc_res.archive_path.name,
            output_sha256=enc_res.archive_sha256,
            dictionary_sha256=dict_sha256,
            note=(
                f"scope={scope}; count={term_count}; encrypted=1; "
                f"archive={enc_res.archive_path.name}; sha256={enc_res.archive_sha256}"
            ),
            operator_id=auth_res.user.operator_id,
            operator_name=auth_res.user.display_name,
            operator_role=auth_res.user.role,
            timestamp=now_dt,
        )
        return DictExportResult(
            ok=True,
            message=f"暗号化辞書アーカイブ（{term_count}件）を書き出しました：{enc_res.archive_path.name}",
            dest_dir=dest_dir,
            sha256_path=enc_res.sha256_path,
            archive_path=enc_res.archive_path,
            output_sha256=enc_res.archive_sha256,
            dictionary_sha256=dict_sha256,
            term_count=term_count,
            scope=scope,
            encrypted=True,
        )

    csv_path = _unique_path(dest_dir, base_stem, ".csv")
    json_path = _unique_path(dest_dir, base_stem, ".json")
    csv_path.write_bytes(csv_bytes)
    json_path.write_bytes(json_bytes)
    sha_path, json_sha256 = write_sha256_sidecar(json_path)
    csv_sha256 = compute_file_sha256(csv_path)

    logger.log_event(
        action="DICT_EXPORT",
        status="PASS",
        filename=json_path.name,
        output_sha256=json_sha256,
        dictionary_sha256=dict_sha256,
        note=(
            f"scope={scope}; count={term_count}; encrypted=0; "
            f"json={json_path.name}; csv={csv_path.name}; csv_sha256={csv_sha256}"
        ),
        operator_id=auth_res.user.operator_id,
        operator_name=auth_res.user.display_name,
        operator_role=auth_res.user.role,
        timestamp=now_dt,
    )
    return DictExportResult(
        ok=True,
        message=f"辞書（{term_count}件）を書き出しました：{csv_path.name} / {json_path.name}",
        dest_dir=dest_dir,
        csv_path=csv_path,
        json_path=json_path,
        sha256_path=sha_path,
        output_sha256=json_sha256,
        dictionary_sha256=dict_sha256,
        term_count=term_count,
        scope=scope,
        encrypted=False,
    )


def _extract_terms_from_json_payload(payload: Any) -> dict[str, list[str]]:
    if not isinstance(payload, dict):
        raise ValueError("JSON 辞書のルート要素がオブジェクトではありません。")
    terms_by_cat: dict[str, list[str]] = {}
    if isinstance(payload.get("categories"), dict):
        for cat, terms in payload["categories"].items():
            cat_clean = str(cat).strip()
            if not cat_clean or not isinstance(terms, list):
                continue
            cleaned_terms = [str(t).strip() for t in terms if str(t).strip()]
            if cleaned_terms:
                terms_by_cat.setdefault(cat_clean, []).extend(cleaned_terms)
        return terms_by_cat
    if isinstance(payload.get("terms"), list):
        for row in payload["terms"]:
            if not isinstance(row, dict):
                continue
            active_val = row.get("is_active", 1)
            if str(active_val).strip().lower() in {"0", "false", "no"}:
                continue
            cat_clean = str(row.get("category", "")).strip()
            term_clean = str(row.get("term", "")).strip()
            if cat_clean and term_clean:
                terms_by_cat.setdefault(cat_clean, []).append(term_clean)
        return terms_by_cat
    raise ValueError("JSON 辞書に categories または terms フィールドが見つかりません。")


def _extract_terms_from_csv_bytes(raw_bytes: bytes) -> dict[str, list[str]]:
    text: str | None = None
    for enc in ("utf-8-sig", "utf-8", "cp932"):
        try:
            text = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("CSV ファイルの文字コードを判定できませんでした（UTF-8 または Shift_JIS を使用してください）。")

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV ファイルにヘッダ行がありません。")
    field_map = {str(f).strip().lower(): f for f in reader.fieldnames if f is not None}
    if "category" not in field_map or "term" not in field_map:
        raise ValueError("CSV ファイルには category 列と term 列が必要です。")

    cat_key = field_map["category"]
    term_key = field_map["term"]
    active_key = field_map.get("is_active")

    terms_by_cat: dict[str, list[str]] = {}
    for row in reader:
        if active_key is not None:
            raw_act = str(row.get(active_key, "1")).strip().lower()
            if raw_act in {"0", "false", "no"}:
                continue
        cat_clean = str(row.get(cat_key, "")).strip()
        term_clean = str(row.get(term_key, "")).strip()
        if cat_clean and term_clean:
            terms_by_cat.setdefault(cat_clean, []).append(term_clean)
    return terms_by_cat


def import_custom_dictionary_file(
    dictionary: LocalDictionary,
    source_path: Path,
    logger: AuditLogger,
    *,
    operator_id: str,
    operator_name: str,
    operator_role: str = "admin",
    auth_store: AuthStore | None = None,
    passphrase: str = "",
    require_sha256_for_encrypted: bool = True,
    now: datetime | None = None,
) -> DictTransferImportResult:
    """他拠点展開 JSON / CSV / 暗号化 .cgdict ファイルを非破壊マージ取込し DICT_IMPORT を記録する."""
    _assert_transfer_admin(operator_id, operator_role, auth_store)
    now_dt = _now_jst(now)
    logger.assert_clock_safe(
        now=now_dt,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )

    path = Path(source_path)
    if not path.is_file():
        return DictTransferImportResult(ok=False, message=f"取込対象ファイルが見つかりません: {path.name}")

    suffix = path.suffix.lower()
    try:
        if suffix == ".cgdict":
            with tempfile.TemporaryDirectory(prefix="cleangate_dict_imp_") as tmp_str:
                stage_dir = Path(tmp_str)
                input_sha256, extracted = decrypt_archive_to_directory(
                    path,
                    stage_dir,
                    passphrase,
                    expected_archive_type="dict_export",
                    verify_sidecar=require_sha256_for_encrypted,
                )
                json_candidates = [stage_dir / rel for rel in extracted if rel.lower().endswith(".json")]
                if not json_candidates:
                    raise ValueError("暗号化辞書アーカイブ内に JSON ファイルが見つかりません。")
                payload = json.loads(json_candidates[0].read_text(encoding="utf-8"))
                terms_by_cat = _extract_terms_from_json_payload(payload)
            src_format = "cgdict"
        elif suffix == ".json":
            input_sha256, _ = verify_sha256_sidecar(path, required=False)
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict) and str(payload.get("pack_type", "")).strip() in (
                "vendor_master",
                "option_pack",
            ):
                raise ValueError(
                    "このファイルは署名付き更新辞書パック（vendor_master / option_pack）です。"
                    "「更新辞書 USB パックをワンクリック安全マージ」から取り込んでください。"
                )
            terms_by_cat = _extract_terms_from_json_payload(payload)
            src_format = "json"
        elif suffix == ".csv":
            input_sha256 = compute_file_sha256(path)
            terms_by_cat = _extract_terms_from_csv_bytes(path.read_bytes())
            src_format = "csv"
        else:
            return DictTransferImportResult(
                ok=False,
                message=f"未対応の辞書ファイル形式です: {path.suffix}（.json / .csv / .cgdict に対応）",
            )
    except (CryptoArchiveError, ValueError, OSError) as exc:
        return DictTransferImportResult(ok=False, message=str(exc))

    total_candidates = sum(len(v) for v in terms_by_cat.values())
    if total_candidates == 0:
        return DictTransferImportResult(
            ok=False,
            message="取り込み可能な語句が 1 件も見つかりませんでした。",
            source_format=src_format,
        )

    pack_res = dictionary.import_custom_terms(
        terms_by_cat,
        imported_by=operator_id,
        pack_name=f"辞書マージ取込 ({path.name})",
        file_sha256=input_sha256,
    )
    logger.log_event(
        action="DICT_IMPORT",
        status="PASS",
        filename=path.name,
        input_sha256=input_sha256,
        dictionary_sha256=pack_res.dictionary_sha256,
        note=(
            f"format={src_format}; pack_id={pack_res.pack_id}; "
            f"added={pack_res.added_count}; skipped={pack_res.skipped_count}"
        ),
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
        timestamp=now_dt,
    )
    return DictTransferImportResult(
        ok=True,
        message=(
            f"辞書を取り込みました（新規追加 {pack_res.added_count} 件 / "
            f"既存・重複スキップ {pack_res.skipped_count} 件）。"
        ),
        pack_result=pack_res,
        source_format=src_format,
    )


def import_signed_dictionary_pack(
    dictionary: LocalDictionary,
    pack_path: Path,
    logger: AuditLogger,
    *,
    operator_id: str,
    operator_name: str,
    operator_role: str = "admin",
    auth_store: AuthStore | None = None,
    expected_sha256: str | None = None,
    now: datetime | None = None,
) -> DictTransferImportResult:
    """署名付き（.sha256 必須）更新辞書パックを顧客育成資産 100% 非破壊で安全マージし DICT_PACK_IMPORT を記録する."""
    _assert_transfer_admin(operator_id, operator_role, auth_store)
    now_dt = _now_jst(now)
    logger.assert_clock_safe(
        now=now_dt,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )

    path = Path(pack_path)
    if not path.is_file():
        return DictTransferImportResult(ok=False, message=f"更新辞書パックが見つかりません: {path.name}")

    try:
        pack_res = dictionary.import_dictionary_pack(
            path,
            imported_by=operator_id,
            expected_sha256=expected_sha256,
            verify_sidecar_sha256=True,
            require_sha256=True,
        )
    except (ValueError, RuntimeError, OSError) as exc:
        return DictTransferImportResult(ok=False, message=str(exc), source_format="signed_pack")

    logger.log_event(
        action="DICT_PACK_IMPORT",
        status="PASS",
        filename=path.name,
        input_sha256=pack_res.file_sha256,
        dictionary_sha256=pack_res.dictionary_sha256,
        note=(
            f"pack_id={pack_res.pack_id}; pack_type={pack_res.pack_type}; "
            f"version={pack_res.version}; added={pack_res.added_count}; "
            f"updated={pack_res.updated_count}; skipped={pack_res.skipped_count}"
        ),
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
        timestamp=now_dt,
    )
    return DictTransferImportResult(
        ok=True,
        message=(
            f"更新辞書パック「{pack_res.pack_name}」（v{pack_res.version}）を取り込みました："
            f"新規追加 {pack_res.added_count} 件 / 既存・除外保護スキップ {pack_res.skipped_count} 件。"
        ),
        pack_result=pack_res,
        source_format="signed_pack",
    )


def discover_usb_dictionary_packs(
    *,
    usb_mounts: Sequence[Path] | None = None,
) -> list[DiscoveredDictPack]:
    """マウント中 USB（読み取り専用含む）から署名付き更新辞書パック（.json + .sha256）を自動検出する."""
    mounts = list(find_usb_mounts(require_writable=False)) if usb_mounts is None else list(usb_mounts)
    discovered: list[DiscoveredDictPack] = []
    seen: set[Path] = set()

    scan_subdirs = ("辞書_更新", "UPDATE_DICT", "UPDATE", USB_DICT_EXPORT_DIRNAME, "")
    for mount in mounts:
        mount_path = Path(mount)
        for sub in scan_subdirs:
            search_dir = mount_path / sub if sub else mount_path
            if not search_dir.is_dir():
                continue
            try:
                entries = sorted(search_dir.iterdir())
            except OSError:
                continue
            for entry in entries:
                if not entry.is_file() or entry.suffix.lower() != ".json":
                    continue
                resolved = entry.resolve()
                if resolved in seen:
                    continue
                sidecar = Path(f"{entry}.sha256")
                if not sidecar.is_file():
                    continue
                try:
                    data = json.loads(entry.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(data, dict):
                    continue
                pack_id = str(data.get("pack_id", "")).strip()
                pack_type = str(data.get("pack_type", "")).strip()
                cats = data.get("categories")
                if not pack_id or pack_type not in ("vendor_master", "option_pack") or not isinstance(cats, dict):
                    continue
                term_cnt = sum(len(v) for v in cats.values() if isinstance(v, list))
                seen.add(resolved)
                discovered.append(
                    DiscoveredDictPack(
                        path=entry,
                        sha256_path=sidecar,
                        pack_id=pack_id,
                        pack_name=str(data.get("pack_name", pack_id)).strip() or pack_id,
                        pack_type=pack_type,
                        version=str(data.get("version", "1.0")).strip() or "1.0",
                        term_count=term_cnt,
                    )
                )
    return discovered


def discover_usb_custom_dictionaries(
    *,
    usb_mounts: Sequence[Path] | None = None,
) -> list[Path]:
    """マウント中 USB から他拠点マージ取込用の辞書ファイル（.json / .csv / .cgdict）を検出する.

    署名付き更新辞書パック（辞書_更新 フォルダ・pack_type が vendor_master / option_pack の JSON）は除外する。
    """
    mounts = list(find_usb_mounts(require_writable=False)) if usb_mounts is None else list(usb_mounts)
    results: list[Path] = []
    seen: set[Path] = set()
    scan_subdirs = (USB_DICT_EXPORT_DIRNAME, "")
    for mount in mounts:
        mount_path = Path(mount)
        for sub in scan_subdirs:
            search_dir = mount_path / sub if sub else mount_path
            if not search_dir.is_dir():
                continue
            try:
                entries = sorted(search_dir.iterdir())
            except OSError:
                continue
            for entry in entries:
                if not entry.is_file() or entry.suffix.lower() not in {".json", ".csv", ".cgdict"}:
                    continue
                resolved = entry.resolve()
                if resolved in seen:
                    continue
                if entry.suffix.lower() == ".json":
                    try:
                        parsed = json.loads(entry.read_text(encoding="utf-8"))
                        if isinstance(parsed, dict) and str(parsed.get("pack_type", "")).strip() in (
                            "vendor_master",
                            "option_pack",
                        ):
                            continue
                    except (OSError, ValueError):
                        pass
                seen.add(resolved)
                results.append(entry)
    return results
