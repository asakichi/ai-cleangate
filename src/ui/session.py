"""AI CleanGate UI セッション管理・リソースキャッシュ・無操作自動ロック."""

from __future__ import annotations

from datetime import datetime
import inspect
import time
from typing import Any, Callable, Literal

import streamlit as st

from src.anonymizer import JapaneseAnonymizer
from src.audit_log import AuditLogger
from src.auth import AppSettings, AuthStore, AuthUser, is_session_idle_expired
from src.clock_guard import ClockGuard, find_release_floor
from src.config import (
    AUDIT_DB_PATH,
    CLOCK_HELPER_PATH,
    DICTIONARY_DB_PATH,
    LEGACY_AUDIT_DB_PATH,
    LOCAL_DICT_PATH,
    LOCAL_RELEASE_INFO_PATH,
    PLAN_POLICY_PATH,
)
from src.pipeline import save_item_draft

IDLE_WATCH_INTERVAL_SECONDS = 15
IDLE_WARNING_THRESHOLD_SECONDS = 60

_FLASH_KEY_PREFIX = "_cg_flash_"


class SessionKeys:
    """st.session_state の主要セッションキー定数（SSOT）."""

    AUTH_USER = "auth_user"
    LAST_ACTIVITY_TS = "last_activity_ts"
    ACTIVE_DETAIL_ID = "active_detail_id"
    LIST_FILTER_MODE = "list_filter_mode"
    SHOW_DICT_DIALOG = "show_dict_dialog"
    SHOW_ADMIN_DIALOG = "show_admin_dialog"
    SHOW_HELP = "show_help"
    SETTINGS_FOCUS_CLOCK = "settings_focus_clock"
    SETTINGS_FOCUS_BCP = "settings_focus_bcp"
    SHOW_ADD_UPLOADER = "show_add_uploader"
    UPLOADER_NONCE = "uploader_nonce"
    CONFIRM_DISCARD_ALL = "confirm_discard_all"
    DOWNLOAD_CLICKED = "download_clicked"
    PRESELECTED_LOGIN_USER_ID = "preselected_login_user_id"
    LOGIN_ERROR_MSG = "login_error_msg"
    INITIAL_SETUP_ERROR_MSG = "initial_setup_error_msg"
    BOOTKEY_REMINDER_DISMISSED = "bootkey_reminder_dismissed"
    BOOTKEY_STILL_INSERTED_WARN = "bootkey_still_inserted_warn"
    BOOTKEY_REMOVED_FLASH = "bootkey_removed_flash"


# 排他表示モーダル群（同時に 1 つだけ開く不変条件）
_EXCLUSIVE_MODAL_KEYS: dict[str, str] = {
    "dict": SessionKeys.SHOW_DICT_DIALOG,
    "admin": SessionKeys.SHOW_ADMIN_DIALOG,
    "help": SessionKeys.SHOW_HELP,
}

# 管理・保守モーダル閉鎖時およびログアウト時に必ず破棄する機密・一時キー
_ADMIN_DIALOG_SECRET_KEYS: tuple[str, ...] = (
    "maint_admin_pin",
    "maint_confirm_chk",
    "_verified_bcp_passphrase",
    "_verified_bcp_path",
    "bcp_inspect_result",
)

# ログアウト・ロック時に一括消去すべき動的プレフィックス（業務編集状態・確認フラグ・フラッシュ通知）
_AUTH_SESSION_DYNAMIC_PREFIXES: tuple[str, ...] = (
    "edit_",
    "qmemo_",
    "confirm_warn_ok_",
    "confirm_quarantine_",
    "draft_restored_",
    "toggle_edit_",
    "_pending_edit_text_",
    _FLASH_KEY_PREFIX,
)

_ANONYMIZER_WARMED: bool = False


def set_flash(scope: str, level: str, message: str) -> None:
    """次リラン時に指定スコープで 1 回だけ表示するフラッシュ通知を予約する."""
    clean_scope = str(scope).strip()
    if not clean_scope or not message:
        return
    st.session_state[f"{_FLASH_KEY_PREFIX}{clean_scope}"] = (
        str(level).strip().lower(),
        str(message),
    )


def render_flash(scope: str) -> bool:
    """予約済みフラッシュ通知を取り出して表示する。表示した場合 True を返す."""
    entry = st.session_state.pop(f"{_FLASH_KEY_PREFIX}{str(scope).strip()}", None)
    if not isinstance(entry, tuple) or len(entry) != 2:
        return False
    level, message = entry
    if level == "success":
        st.success(str(message))
    elif level == "warning":
        st.warning(str(message))
    elif level == "info":
        st.info(str(message))
    else:
        st.error(str(message))
    return True


def clear_admin_dialog_secrets() -> None:
    """管理・保守モーダルで使用した平文 PIN・検証済み BCP パスワード等の機密状態を即時破棄する."""
    for secret_key in _ADMIN_DIALOG_SECRET_KEYS:
        st.session_state.pop(secret_key, None)


def is_anonymizer_warmed() -> bool:
    """初回匿名化エンジン初期化（キャッシュ展開）が完了済みか返す."""
    return _ANONYMIZER_WARMED


def mark_anonymizer_warmed() -> None:
    """匿名化エンジン初期化済みフラグを立てる."""
    global _ANONYMIZER_WARMED
    _ANONYMIZER_WARMED = True


@st.cache_resource
def get_anonymizer() -> JapaneseAnonymizer:
    return JapaneseAnonymizer(DICTIONARY_DB_PATH, use_presidio=True, seed_json_path=LOCAL_DICT_PATH)


def _release_floor_provider() -> tuple[datetime | None, str]:
    info = find_release_floor(local_release_info=LOCAL_RELEASE_INFO_PATH)
    if info is None:
        return None, ""
    return info.built_at, info.label


@st.cache_resource
def get_logger() -> AuditLogger:
    return AuditLogger(
        AUDIT_DB_PATH,
        legacy_db_path=LEGACY_AUDIT_DB_PATH,
        policy_path=PLAN_POLICY_PATH,
        enforce_clock_guard=True,
        release_floor_provider=_release_floor_provider,
    )


@st.cache_resource
def get_clock_guard() -> ClockGuard:
    return ClockGuard(
        get_logger(),
        helper_path=CLOCK_HELPER_PATH,
        local_release_info=LOCAL_RELEASE_INFO_PATH,
    )


@st.cache_resource
def run_daily_audit_maintenance(jst_date_key: str) -> bool:
    """起動時および JST 日付跨ぎ時（1 日 1 回）に保持期間ローテーション（安全弁付き）を実行する."""
    _ = jst_date_key
    logger = get_logger()
    logger.prune_expired_logs()
    return True


@st.cache_resource
def get_auth_store() -> AuthStore:
    return AuthStore(AUDIT_DB_PATH)


def init_session_defaults() -> None:
    st.session_state.setdefault("uploader_nonce", 0)
    st.session_state.setdefault("show_add_uploader", False)
    st.session_state.setdefault("active_detail_id", None)
    st.session_state.setdefault("list_filter_mode", "all")
    st.session_state.setdefault("show_dict_dialog", False)
    st.session_state.setdefault("show_admin_dialog", False)
    st.session_state.setdefault("show_help", False)
    st.session_state.setdefault("settings_focus_clock", False)
    st.session_state.setdefault("settings_focus_bcp", False)
    st.session_state.setdefault("auth_user", None)
    st.session_state.setdefault("last_activity_ts", None)
    st.session_state.setdefault("preselected_login_user_id", None)
    st.session_state.setdefault("login_error_msg", "")
    st.session_state.setdefault("initial_setup_error_msg", "")
    st.session_state.setdefault("confirm_discard_all", False)
    st.session_state.setdefault("download_clicked", False)
    st.session_state.setdefault("bootkey_reminder_dismissed", False)
    st.session_state.setdefault("bootkey_still_inserted_warn", False)
    st.session_state.setdefault("bootkey_removed_flash", False)


def persist_active_detail_draft() -> None:
    """開いている詳細ダイアログの手動修正中テキストがあれば、ロック前に一時ドラフトへ退避する."""
    user: AuthUser | None = st.session_state.get("auth_user")
    item_id = st.session_state.get("active_detail_id")
    if user is None or not item_id:
        return
    edit_key = f"edit_{item_id}"
    if edit_key in st.session_state and isinstance(st.session_state[edit_key], str):
        save_item_draft(str(item_id), st.session_state[edit_key], user.operator_id)


def rerun_app() -> None:
    if "scope" in inspect.signature(st.rerun).parameters:
        st.rerun(scope="app")
    else:
        st.rerun()


def clear_auth_session(*, notice: str = "", preselect_user_id: str | None = None) -> None:
    """認証セッションおよび画面一時状態のみを消去する（未保存ファイルは保持）."""
    st.session_state["auth_user"] = None
    st.session_state["last_activity_ts"] = None
    st.session_state["preselected_login_user_id"] = preselect_user_id
    st.session_state["active_detail_id"] = None
    st.session_state["list_filter_mode"] = "all"
    st.session_state.pop("_initialized_detail_id", None)
    st.session_state.pop("_pending_detail_id", None)
    st.session_state.pop("pane_file_radio", None)
    st.session_state.pop("review_flash_notice", None)
    st.session_state["show_dict_dialog"] = False
    st.session_state["show_admin_dialog"] = False
    st.session_state["show_help"] = False
    st.session_state["settings_focus_clock"] = False
    st.session_state["settings_focus_bcp"] = False
    st.session_state.pop("login_user_id", None)
    st.session_state.pop("login_pin_input", None)
    st.session_state.pop("login_error_msg", None)
    st.session_state.pop("initial_setup_error_msg", None)
    st.session_state["show_add_uploader"] = False
    st.session_state["confirm_discard_all"] = False
    st.session_state["download_clicked"] = False
    st.session_state.pop("completed_info", None)
    st.session_state.pop("pending_download", None)
    st.session_state.pop("last_audit_verify", None)
    clear_admin_dialog_secrets()
    st.session_state.pop("init_bcp_inspect", None)
    st.session_state.pop("_init_verified_bcp_passphrase", None)
    st.session_state.pop("_init_verified_bcp_path", None)
    st.session_state.pop("_pending_clear_item_id", None)
    st.session_state.pop("_pending_filter_mode", None)
    st.session_state.pop("ingest_errors", None)
    st.session_state.pop("confirm_clear_errors", None)
    st.session_state.pop("confirm_disable_user_id", None)
    st.session_state.pop("confirm_other_discard", None)
    st.session_state.pop("dict_flash_success", None)
    st.session_state.pop("bcp_flash_success", None)
    st.session_state.pop("clock_flash_success", None)
    st.session_state.pop("power_confirm_mode", None)
    st.session_state.pop("usb_eject_flash", None)
    for clock_key in ("clock_adj_date", "clock_adj_hour", "clock_adj_min", "clock_adj_sec"):
        st.session_state.pop(clock_key, None)
    for prefix in ("init", "addmore"):
        st.session_state.pop(f"{prefix}_usb_selected_paths", None)
        st.session_state.pop(f"{prefix}_usb_editor_nonce", None)
        st.session_state.pop(f"{prefix}_usb_folder_select", None)
        st.session_state.pop(f"{prefix}_usb_range_start", None)
        st.session_state.pop(f"{prefix}_usb_range_end", None)
    for dyn_key in [
        k for k in list(st.session_state.keys())
        if isinstance(k, str) and k.startswith(_AUTH_SESSION_DYNAMIC_PREFIXES)
    ]:
        st.session_state.pop(dyn_key, None)
    if notice:
        st.session_state["auth_notice"] = notice


def logout_and_lock(
    logger: AuditLogger,
    *,
    action: str = "LOGOUT",
    note: str = "",
    notice: str = "ログアウトしました。",
    full_app_rerun: bool = False,
    preselect_user_id: str | None = None,
) -> None:
    user: AuthUser | None = st.session_state.get("auth_user")
    if user is not None:
        logger.log_event(
            action=action,
            status="INFO",
            note=note,
            operator_id=user.operator_id,
            operator_name=user.display_name,
            operator_role=user.role,
        )
    clear_auth_session(notice=notice, preselect_user_id=preselect_user_id)
    if full_app_rerun:
        rerun_app()
    else:
        st.rerun()


@st.fragment(run_every=IDLE_WATCH_INTERVAL_SECONDS)
def idle_lock_watcher(timeout_minutes: int) -> None:
    """無操作タイムアウトを定期監視し、直前警告と編集ドラフト保護付きで自動ロックする."""
    user: AuthUser | None = st.session_state.get("auth_user")
    last_ts = st.session_state.get("last_activity_ts")
    if user is None or last_ts is None:
        return
    now_ts = time.time()
    limit_sec = max(1, int(timeout_minutes)) * 60.0
    remaining_sec = limit_sec - (now_ts - float(last_ts))

    if is_session_idle_expired(float(last_ts), timeout_minutes, now_ts=now_ts):
        persist_active_detail_draft()
        logout_and_lock(
            get_logger(),
            action="AUTO_LOCK",
            note=f"timeout_min={timeout_minutes}; trigger=watcher",
            notice=(
                f"一定時間（{timeout_minutes}分）操作がなかったため、自動的にロックしました。"
                "作業途中のファイルや手動修正の内容は保護されているため、再ログイン後に続きから再開できます。"
            ),
            full_app_rerun=True,
            preselect_user_id=user.operator_id,
        )
        return

    if 0 < remaining_sec <= IDLE_WARNING_THRESHOLD_SECONDS:
        sec_disp = max(1, int(remaining_sec))
        warn_l, warn_r = st.columns([6.4, 2.0], vertical_alignment="center")
        with warn_l:
            st.markdown(
                '<div class="cg-lock-warn-bar">'
                f"⏱️ あと約 <strong>{sec_disp} 秒</strong> で自動ロックされます"
                "（修正途中の内容は保護されます）"
                "</div>",
                unsafe_allow_html=True,
            )
        with warn_r:
            if st.button("作業を続ける", key="extend_idle_session_btn"):
                st.session_state["last_activity_ts"] = time.time()
                st.rerun()


def validate_active_session(
    auth_store: AuthStore,
    logger: AuditLogger,
    app_settings: AppSettings,
) -> tuple[AuthUser | None, bool]:
    """ログイン済みセッションの有効性・無操作タイムアウトをサーバー側検証し (有効ユーザー, ロック済フラグ) を返す."""
    current_user: AuthUser | None = st.session_state.get("auth_user")
    if current_user is None:
        return None, False

    fresh_user = auth_store.get_user(current_user.operator_id)
    if fresh_user is None or not fresh_user.is_active:
        logout_and_lock(
            logger,
            action="LOGOUT",
            note="account_disabled",
            notice="アカウントが無効化されたためロックしました。",
        )
        return None, True

    st.session_state["auth_user"] = fresh_user
    last_ts = st.session_state.get("last_activity_ts")
    if last_ts is not None and is_session_idle_expired(
        float(last_ts),
        app_settings.idle_timeout_minutes,
    ):
        persist_active_detail_draft()
        logout_and_lock(
            logger,
            action="AUTO_LOCK",
            note=f"timeout_min={app_settings.idle_timeout_minutes}; trigger=request",
            notice=(
                f"一定時間（{app_settings.idle_timeout_minutes}分）操作がなかったため、自動的にロックしました。"
                "作業途中のファイルや手動修正の内容は保護されているため、再ログイン後に続きから再開できます。"
            ),
            preselect_user_id=fresh_user.operator_id,
        )
        return None, True

    st.session_state["last_activity_ts"] = time.time()
    return fresh_user, False


def close_detail_dialog() -> None:
    persist_active_detail_draft()
    st.session_state["active_detail_id"] = None
    st.session_state["list_filter_mode"] = "all"
    st.session_state.pop("_initialized_detail_id", None)
    st.session_state.pop("_pending_detail_id", None)
    st.session_state.pop("pane_file_radio", None)
    st.session_state.pop("review_flash_notice", None)


def close_help_dialog() -> None:
    st.session_state["show_help"] = False


def close_bootkey_reminder_dialog() -> None:
    st.session_state["bootkey_reminder_dismissed"] = True
    st.session_state["bootkey_still_inserted_warn"] = False


def close_all_modals() -> None:
    """排他モーダル（辞書・管理・ヘルプ）を一括で閉じ、管理モーダル機密キーも安全破棄する."""
    st.session_state[SessionKeys.SHOW_DICT_DIALOG] = False
    st.session_state[SessionKeys.SHOW_ADMIN_DIALOG] = False
    st.session_state[SessionKeys.SHOW_HELP] = False
    st.session_state[SessionKeys.SETTINGS_FOCUS_CLOCK] = False
    st.session_state[SessionKeys.SETTINGS_FOCUS_BCP] = False
    clear_admin_dialog_secrets()


def open_exclusive_modal(
    target: Literal["dict", "admin", "help"],
    *,
    focus_clock: bool = False,
    focus_bcp: bool = False,
) -> None:
    """指定モーダルのみを開き、他の排他モーダルと管理モーダル機密状態を確実にリセットする."""
    close_all_modals()
    target_key = _EXCLUSIVE_MODAL_KEYS[target]
    st.session_state[target_key] = True
    if target == "admin":
        st.session_state[SessionKeys.SETTINGS_FOCUS_CLOCK] = bool(focus_clock)
        st.session_state[SessionKeys.SETTINGS_FOCUS_BCP] = bool(focus_bcp)


def close_dict_dialog() -> None:
    st.session_state[SessionKeys.SHOW_DICT_DIALOG] = False


def close_admin_dialog() -> None:
    st.session_state[SessionKeys.SHOW_ADMIN_DIALOG] = False
    st.session_state[SessionKeys.SETTINGS_FOCUS_CLOCK] = False
    st.session_state[SessionKeys.SETTINGS_FOCUS_BCP] = False
    clear_admin_dialog_secrets()
    for clock_key in ("clock_adj_date", "clock_adj_hour", "clock_adj_min", "clock_adj_sec"):
        st.session_state.pop(clock_key, None)


def reset_runtime_after_bcp_restore(*, notice: str) -> None:
    """BCP 復元直後にキャッシュ（辞書 Trie / Logger）とセッション状態を完全にリフレッシュする."""
    global _ANONYMIZER_WARMED
    _ANONYMIZER_WARMED = False
    st.cache_resource.clear()
    clear_auth_session(notice=notice)


def dialog_kwargs(on_dismiss: Callable[[], None]) -> dict[str, Any]:
    """Streamlit バージョン差を吸収しつつ width='large' と on_dismiss を組み立てる."""
    kwargs: dict[str, Any] = {"width": "large"}
    if "on_dismiss" in inspect.signature(st.dialog).parameters:
        kwargs["on_dismiss"] = on_dismiss
    return kwargs
