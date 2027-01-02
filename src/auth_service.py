"""監査ログ連携付きのユーザー管理・アプリ動作設定サービス."""

from __future__ import annotations

from datetime import datetime

from src.audit_log import AuditLogger
from src.auth import AppSettings, AuthStore, AuthUser, assert_active_permission


def add_user_with_audit(
    auth_store: AuthStore,
    logger: AuditLogger,
    *,
    operator_id: str,
    display_name: str,
    role: str,
    pin: str,
    actor: AuthUser,
    now: datetime | None = None,
) -> AuthUser:
    """管理者権限を二重検証したうえで新規ユーザーを追加し、USER_ADD 監査ログを記録する."""
    verified_actor = assert_active_permission(
        actor.operator_id,
        actor.role,
        "manage_users",
        auth_store=auth_store,
        role_error_message="ユーザー追加は管理者のみ実行できます。",
        active_error_message="ユーザー追加は有効な管理者アカウントのみ実行できます。",
    )
    eff = verified_actor or actor
    created = auth_store.add_user(
        operator_id,
        display_name,
        role,
        pin,
        actor_id=eff.operator_id,
        now=now,
    )
    logger.log_event(
        action="USER_ADD",
        status="INFO",
        note=f"target_id={created.operator_id}; role={created.role}",
        operator=eff.to_context(),
        timestamp=now,
    )
    return created


def reset_user_pin_with_audit(
    auth_store: AuthStore,
    logger: AuditLogger,
    *,
    target_operator_id: str,
    new_pin: str,
    actor: AuthUser,
    now: datetime | None = None,
) -> AuthUser:
    """管理者権限を二重検証したうえで対象ユーザーの PIN を再設定し、USER_PIN_RESET を記録する."""
    verified_actor = assert_active_permission(
        actor.operator_id,
        actor.role,
        "manage_users",
        auth_store=auth_store,
        role_error_message="PIN 再設定は管理者のみ実行できます。",
        active_error_message="PIN 再設定は有効な管理者アカウントのみ実行できます。",
    )
    eff = verified_actor or actor
    updated = auth_store.reset_pin(
        target_operator_id,
        new_pin,
        actor_id=eff.operator_id,
        now=now,
    )
    logger.log_event(
        action="USER_PIN_RESET",
        status="INFO",
        note=f"target_id={updated.operator_id}",
        operator=eff.to_context(),
        timestamp=now,
    )
    return updated


def disable_user_with_audit(
    auth_store: AuthStore,
    logger: AuditLogger,
    *,
    target_operator_id: str,
    actor: AuthUser,
    now: datetime | None = None,
) -> AuthUser:
    """管理者権限を二重検証したうえで対象ユーザーを論理無効化し、USER_DISABLE を記録する."""
    verified_actor = assert_active_permission(
        actor.operator_id,
        actor.role,
        "manage_users",
        auth_store=auth_store,
        role_error_message="ユーザー無効化は管理者のみ実行できます。",
        active_error_message="ユーザー無効化は有効な管理者アカウントのみ実行できます。",
    )
    eff = verified_actor or actor
    disabled = auth_store.disable_user(
        target_operator_id,
        actor_id=eff.operator_id,
        now=now,
    )
    logger.log_event(
        action="USER_DISABLE",
        status="INFO",
        note=f"target_id={disabled.operator_id}; role={disabled.role}",
        operator=eff.to_context(),
        timestamp=now,
    )
    return disabled


def update_app_settings_with_audit(
    auth_store: AuthStore,
    logger: AuditLogger,
    *,
    idle_timeout_minutes: int | None = None,
    score_threshold: float | None = None,
    delete_usb_source: bool | None = None,
    actor: AuthUser,
    now: datetime | None = None,
) -> AppSettings:
    """管理者権限および時刻防衛を検証したうえで動作設定を永続化し、SETTINGS_UPDATE を記録する."""
    verified_actor = assert_active_permission(
        actor.operator_id,
        actor.role,
        "manage_settings",
        auth_store=auth_store,
        role_error_message="動作設定の変更は管理者のみ実行できます。",
        active_error_message="動作設定の変更は有効な管理者アカウントのみ実行できます。",
    )
    eff = verified_actor or actor
    logger.assert_clock_safe(now=now, operator=eff.to_context())
    saved = auth_store.update_settings(
        idle_timeout_minutes=idle_timeout_minutes,
        score_threshold=score_threshold,
        delete_usb_source=delete_usb_source,
        actor_id=eff.operator_id,
        now=now,
    )
    logger.log_event(
        action="SETTINGS_UPDATE",
        status="INFO",
        note=(
            f"idle_timeout_minutes={saved.idle_timeout_minutes}; "
            f"score_threshold={saved.score_threshold:.2f}; "
            f"delete_usb_source={int(saved.delete_usb_source)}"
        ),
        operator=eff.to_context(),
        timestamp=now,
    )
    return saved
