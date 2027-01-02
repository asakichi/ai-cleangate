"""監査ログ連携付きの地元辞書・カスタムカテゴリ・誤検出除外 CRUD サービス."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from src.audit_log import AuditLogger
from src.auth import AuthStore, assert_active_permission
from src.common import OperatorContext, resolve_operator, write_utf8_lf
from src.config import DEFAULT_PATHS, DataPaths, load_custom_dict_categories_feature
from src.dictionary import CustomDictionaryCategory, LocalDictionary, validate_recheck_exclusion_term
from src.rechecker import RecheckWarning, recheck_anonymized_text


def serialize_recheck_warnings(warnings: Iterable[RecheckWarning]) -> list[dict[str, str]]:
    """RecheckWarning 列を .meta.json 保存用の辞書一覧へ正規化する（SSOT）."""
    return [
        {
            "rule_name": w.rule_name,
            "matched_text": w.matched_text,
            "message": w.message,
        }
        for w in warnings
    ]


def _prepare_dict_audit_op(
    logger: AuditLogger,
    *,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
    assert_clock: bool = True,
) -> OperatorContext:
    """辞書・カテゴリ・誤検出除外 CRUD の操作者解決と時刻防衛チェックを共通化する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    if assert_clock:
        logger.assert_clock_safe(operator=op)
    return op


def _log_dict_audit_event(
    logger: AuditLogger,
    dictionary: LocalDictionary,
    *,
    action: str,
    note: str,
    operator: OperatorContext,
) -> None:
    """語句本文を平文保存しない辞書・カテゴリ・誤検出除外の共通監査記録ヘルパー."""
    logger.log_event(
        action=action,
        status="INFO",
        dictionary_sha256=dictionary.dictionary_sha256,
        note=note,
        operator=operator,
    )


def add_dictionary_term_with_audit(
    dictionary: LocalDictionary,
    category: str,
    term: str,
    logger: AuditLogger,
    *,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """辞書へ語句を追加し、語句本文を平文保存せずに DICT_ADD 監査ログを記録する."""
    op = _prepare_dict_audit_op(
        logger,
        operator=operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    added = dictionary.add_term(category, term, added_by=op.operator_id)
    if added:
        _log_dict_audit_event(
            logger,
            dictionary,
            action="DICT_ADD",
            note=f"category={category}; count=1; dictionary_sha256={dictionary.dictionary_sha256}",
            operator=op,
        )
    return added


def disable_dictionary_term_with_audit(
    dictionary: LocalDictionary,
    category: str,
    term: str,
    logger: AuditLogger,
    *,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """辞書から語句を論理無効化し、語句本文を平文保存せずに DICT_DELETE 監査ログを記録する."""
    op = _prepare_dict_audit_op(
        logger,
        operator=operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    disabled = dictionary.disable_term(category, term, operator_id=op.operator_id)
    if disabled:
        _log_dict_audit_event(
            logger,
            dictionary,
            action="DICT_DELETE",
            note=f"category={category}; count=1; dictionary_sha256={dictionary.dictionary_sha256}",
            operator=op,
        )
    return disabled


def enable_dictionary_term_with_audit(
    dictionary: LocalDictionary,
    category: str,
    term: str,
    logger: AuditLogger,
    *,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """論理無効化済みの語句を再有効化し、語句本文を平文保存せずに DICT_ADD 監査ログを記録する."""
    op = _prepare_dict_audit_op(
        logger,
        operator=operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    enabled = dictionary.enable_term(category, term, operator_id=op.operator_id)
    if enabled:
        _log_dict_audit_event(
            logger,
            dictionary,
            action="DICT_ADD",
            note=f"category={category}; count=1; reactivated=1; dictionary_sha256={dictionary.dictionary_sha256}",
            operator=op,
        )
    return enabled


def _assert_custom_category_admin(
    op: OperatorContext,
    *,
    auth_store: AuthStore | None = None,
    flag_path: Path | None = None,
) -> int:
    """隠しフラグ（ファイル存在＋JSON フラグ true）と管理者権限を二重検証し上限数を返す."""
    enabled, max_categories = load_custom_dict_categories_feature(flag_path)
    if not enabled:
        raise PermissionError("この端末では辞書の種類追加機能は有効化されていません。")
    assert_active_permission(
        op.operator_id,
        op.operator_role,
        "manage_settings",
        auth_store=auth_store,
        role_error_message="辞書の種類管理は管理者のみ実行できます。",
        active_error_message="辞書の種類管理は有効な管理者アカウントのみ実行できます。",
    )
    return max_categories


def add_dictionary_category_with_audit(
    dictionary: LocalDictionary,
    display_label: str,
    logger: AuditLogger,
    *,
    category_key: str = "",
    short_label: str = "",
    auth_store: AuthStore | None = None,
    flag_path: Path | None = None,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> CustomDictionaryCategory:
    """隠し設定有効時かつ管理者のみ、カスタム辞書カテゴリを追加し DICT_CATEGORY_ADD を記録する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    max_categories = _assert_custom_category_admin(op, auth_store=auth_store, flag_path=flag_path)
    logger.assert_clock_safe(operator=op)
    created = dictionary.add_custom_category(
        display_label,
        category_key=category_key,
        short_label=short_label,
        created_by=op.operator_id,
        max_categories=max_categories,
    )
    _log_dict_audit_event(
        logger,
        dictionary,
        action="DICT_CATEGORY_ADD",
        note=f"category_key={created.category_key}",
        operator=op,
    )
    return created


def disable_dictionary_category_with_audit(
    dictionary: LocalDictionary,
    category_key: str,
    logger: AuditLogger,
    *,
    auth_store: AuthStore | None = None,
    flag_path: Path | None = None,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """隠し設定有効時かつ管理者のみ、カスタム辞書カテゴリを論理無効化し DICT_CATEGORY_DISABLE を記録する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    _assert_custom_category_admin(op, auth_store=auth_store, flag_path=flag_path)
    logger.assert_clock_safe(operator=op)
    disabled = dictionary.disable_custom_category(category_key)
    if disabled:
        _log_dict_audit_event(
            logger,
            dictionary,
            action="DICT_CATEGORY_DISABLE",
            note=f"category_key={str(category_key).strip().upper()}",
            operator=op,
        )
    return disabled


def enable_dictionary_category_with_audit(
    dictionary: LocalDictionary,
    category_key: str,
    logger: AuditLogger,
    *,
    auth_store: AuthStore | None = None,
    flag_path: Path | None = None,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """隠し設定有効時かつ管理者のみ、無効化済みカスタム辞書カテゴリを再有効化し監査ログを記録する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    max_categories = _assert_custom_category_admin(op, auth_store=auth_store, flag_path=flag_path)
    logger.assert_clock_safe(operator=op)
    enabled = dictionary.enable_custom_category(category_key, max_categories=max_categories)
    if enabled:
        _log_dict_audit_event(
            logger,
            dictionary,
            action="DICT_CATEGORY_ADD",
            note=f"category_key={str(category_key).strip().upper()}; reactivated=1",
            operator=op,
        )
    return enabled


def _assert_recheck_exclusion_admin(
    op: OperatorContext,
    *,
    auth_store: AuthStore | None = None,
) -> None:
    """誤検出除外リスト管理の管理者権限および DB 上の有効管理者を二重検証する."""
    assert_active_permission(
        op.operator_id,
        op.operator_role,
        "manage_settings",
        auth_store=auth_store,
        role_error_message="誤検出の除外リスト管理は管理者のみ実行できます。",
        active_error_message="誤検出の除外リスト管理は有効な管理者アカウントのみ実行できます。",
    )


def refresh_pending_recheck_warnings(
    local_dict_source: Path | LocalDictionary,
    *,
    paths: DataPaths = DEFAULT_PATHS,
) -> int:
    """保留中ファイルの再検査警告一覧を最新の辞書・誤検出除外リストで再同期する."""
    if not paths.processing.is_dir():
        return 0
    dictionary = (
        local_dict_source
        if isinstance(local_dict_source, LocalDictionary)
        else LocalDictionary(local_dict_source)
    )
    updated = 0
    for meta_file in sorted(paths.processing.glob("*.meta.json")):
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict):
            continue
        item_id = str(meta.get("item_id", "")).strip()
        if not item_id:
            continue
        anon_file = paths.anonymized / f"{item_id}_anonymized.txt"
        if not anon_file.is_file():
            continue
        try:
            anon_text = anon_file.read_text(encoding="utf-8")
        except OSError:
            continue
        warnings = recheck_anonymized_text(anon_text, dictionary)
        new_serialized = serialize_recheck_warnings(warnings)
        if meta.get("recheck_warnings") != new_serialized:
            meta["recheck_warnings"] = new_serialized
            write_utf8_lf(meta_file, json.dumps(meta, ensure_ascii=False, indent=2))
            updated += 1
    return updated


def add_recheck_exclusion_with_audit(
    dictionary: LocalDictionary,
    term: str,
    logger: AuditLogger,
    *,
    note: str = "",
    auth_store: AuthStore | None = None,
    paths: DataPaths | None = None,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """管理者のみ敬称チェックの誤検出除外語句を追加し、語句本文を平文保存せずに監査ログへ記録する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    _assert_recheck_exclusion_admin(op, auth_store=auth_store)
    logger.assert_clock_safe(operator=op)
    cleaned = validate_recheck_exclusion_term(term)
    was_inactive = any(
        str(r["term"]) == cleaned and int(r.get("is_active", 1)) == 0
        for r in dictionary.list_recheck_exclusions(include_inactive=True)
    )
    added = dictionary.add_recheck_exclusion(cleaned, added_by=op.operator_id, note=note)
    if added:
        note_parts = [
            "rule=REMAINING_HONORIFIC_NAME",
            "count=1",
            f"exclusions_sha256={dictionary.recheck_exclusions_sha256}",
        ]
        if was_inactive:
            note_parts.append("reactivated=1")
        _log_dict_audit_event(
            logger,
            dictionary,
            action="RECHECK_EXCL_ADD",
            note="; ".join(note_parts),
            operator=op,
        )
        if paths is not None:
            refresh_pending_recheck_warnings(dictionary, paths=paths)
    return added


def disable_recheck_exclusion_with_audit(
    dictionary: LocalDictionary,
    term: str,
    logger: AuditLogger,
    *,
    auth_store: AuthStore | None = None,
    paths: DataPaths | None = None,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """管理者のみ敬称チェックの誤検出除外語句を論理無効化し、語句本文を平文保存せずに監査ログへ記録する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    _assert_recheck_exclusion_admin(op, auth_store=auth_store)
    logger.assert_clock_safe(operator=op)
    disabled = dictionary.disable_recheck_exclusion(term, operator_id=op.operator_id)
    if disabled:
        _log_dict_audit_event(
            logger,
            dictionary,
            action="RECHECK_EXCL_DELETE",
            note=(
                "rule=REMAINING_HONORIFIC_NAME; count=1; "
                f"exclusions_sha256={dictionary.recheck_exclusions_sha256}"
            ),
            operator=op,
        )
        if paths is not None:
            refresh_pending_recheck_warnings(dictionary, paths=paths)
    return disabled


def enable_recheck_exclusion_with_audit(
    dictionary: LocalDictionary,
    term: str,
    logger: AuditLogger,
    *,
    auth_store: AuthStore | None = None,
    paths: DataPaths | None = None,
    operator: OperatorContext | None = None,
    operator_id: str = "SYSTEM",
    operator_name: str = "システム",
    operator_role: str = "system",
) -> bool:
    """管理者のみ論理無効化済みの誤検出除外語句を再有効化し、語句本文を平文保存せずに監査ログへ記録する."""
    op = resolve_operator(
        operator,
        operator_id=operator_id,
        operator_name=operator_name,
        operator_role=operator_role,
    )
    _assert_recheck_exclusion_admin(op, auth_store=auth_store)
    logger.assert_clock_safe(operator=op)
    enabled = dictionary.enable_recheck_exclusion(term, operator_id=op.operator_id)
    if enabled:
        _log_dict_audit_event(
            logger,
            dictionary,
            action="RECHECK_EXCL_ADD",
            note=(
                "rule=REMAINING_HONORIFIC_NAME; count=1; reactivated=1; "
                f"exclusions_sha256={dictionary.recheck_exclusions_sha256}"
            ),
            operator=op,
        )
        if paths is not None:
            refresh_pending_recheck_warnings(dictionary, paths=paths)
    return enabled
