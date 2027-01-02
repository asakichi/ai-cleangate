"""担当者認証・ロール権限管理・ロックアウト・管理者設定永続化（DATA/db/audit.db）."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import hmac
import math
from pathlib import Path
import re
import secrets
import sqlite3
import time
from typing import Any

from src.common import (
    JST,
    OperatorContext,
    connect_sqlite,
    format_iso as _format_iso,
    now_jst as _now_jst,
    parse_iso as _parse_iso,
    sqlite_immediate_tx,
)
from src.config import (
    IDLE_TIMEOUT_DEFAULT_MINUTES,
    IDLE_TIMEOUT_MAX_MINUTES,
    IDLE_TIMEOUT_MIN_MINUTES,
)

VALID_ROLES = ("operator", "admin")
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 60

OPERATOR_ID_RE = re.compile(r"^[A-Za-z0-9_-]{2,32}$")
PIN_RE = re.compile(r"^[0-9]{4,6}$")
RESERVED_OPERATOR_IDS = {"system"}

SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
PBKDF2_ITERATIONS = 600_000

DEFAULT_SCORE_THRESHOLD = 0.5
MIN_SCORE_THRESHOLD = 0.10
MAX_SCORE_THRESHOLD = 0.95
DEFAULT_DELETE_USB_SOURCE = False

# ロール別権限 SSOT（audit_and_auth_spec.md §3）
# ※監査ログの手動削除・編集・初期化はいかなるロールにも一切付与しない
ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    "operator": frozenset(
        {
            "anonymize",
            "review",
            "quarantine",
            "export_usb",
            "edit_dictionary",
        }
    ),
    "admin": frozenset(
        {
            "anonymize",
            "review",
            "quarantine",
            "export_usb",
            "edit_dictionary",
            "manage_users",
            "manage_settings",
            "view_audit_logs",
            "export_audit_logs",
            "manage_dictionary_transfer",
            "manage_backup",
            "manage_clock",
            "manage_maintenance",
        }
    ),
}

ROLE_LABELS: dict[str, str] = {
    "operator": "一般ユーザー",
    "admin": "管理者",
}


@dataclass(frozen=True)
class AuthUser:
    """担当者アカウント情報（PIN ソルト・ハッシュは外部露出しない）."""

    operator_id: str
    display_name: str
    role: str
    is_active: bool
    failed_attempts: int
    locked_until: str | None
    created_at: str
    updated_at: str

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def role_label(self) -> str:
        return ROLE_LABELS.get(self.role, self.role)

    def to_context(self) -> OperatorContext:
        """監査ログ・各種サービス呼び出し用の操作者コンテキストを生成する."""
        return OperatorContext(
            operator_id=self.operator_id,
            operator_name=self.display_name,
            operator_role=self.role,
        )


@dataclass(frozen=True)
class AuthResult:
    """認証・再認証の実行結果."""

    ok: bool
    user: AuthUser | None = None
    error: str = ""
    locked_remaining_seconds: int = 0
    lockout_triggered: bool = False


@dataclass(frozen=True)
class AdminReauthResult:
    """機密操作（時刻校正・辞書出力・BCP バックアップ／復元）前の管理者 PIN 再認証結果."""

    ok: bool
    user: AuthUser | None = None
    error: str = ""
    auth_failed: bool = False


@dataclass(frozen=True)
class AppSettings:
    """管理者が変更可能なアプリ詳細オプション."""

    idle_timeout_minutes: int = IDLE_TIMEOUT_DEFAULT_MINUTES
    score_threshold: float = DEFAULT_SCORE_THRESHOLD
    delete_usb_source: bool = DEFAULT_DELETE_USB_SOURCE


def has_permission(role: str, permission: str) -> bool:
    """指定ロールが指定権限を持つか判定する（監査ログ削除等は常に False）."""
    perms = ROLE_PERMISSIONS.get(role)
    if perms is None:
        return False
    return permission in perms


def is_session_idle_expired(
    last_activity_ts: float,
    timeout_minutes: int,
    *,
    now_ts: float | None = None,
) -> bool:
    """最終操作時刻から無操作タイムアウト時間を超過しているか判定する."""
    current = time.time() if now_ts is None else float(now_ts)
    limit_sec = max(1, int(timeout_minutes)) * 60.0
    return (current - float(last_activity_ts)) >= limit_sec


def validate_operator_id(operator_id: str) -> str:
    """担当者 ID の形式を検証して正規化済み文字列を返す."""
    cleaned = operator_id.strip()
    if not OPERATOR_ID_RE.fullmatch(cleaned):
        raise ValueError("ユーザー ID は 2〜32 文字の半角英数字・ハイフン・アンダースコアで入力してください。")
    if cleaned.lower() in RESERVED_OPERATOR_IDS:
        raise ValueError("そのユーザー ID はシステム予約済みのため使用できません。")
    return cleaned


def validate_display_name(display_name: str) -> str:
    """表示名を検証して前後空白を除去して返す."""
    cleaned = display_name.strip()
    if not cleaned or len(cleaned) > 40:
        raise ValueError("氏名は 1〜40 文字で入力してください。")
    return cleaned


def validate_role(role: str) -> str:
    """ロール（operator / admin）を検証する."""
    if role not in VALID_ROLES:
        raise ValueError("権限区分は「一般ユーザー」または「管理者」を指定してください。")
    return role


def validate_pin(pin: str) -> str:
    """個人 PIN（半角数字 4〜6 桁）を検証する."""
    if not isinstance(pin, str) or not PIN_RE.fullmatch(pin):
        raise ValueError("PIN は 4〜6 桁の半角数字で入力してください。")
    return pin


def hash_pin(pin: str, *, salt_hex: str | None = None) -> tuple[str, str]:
    """個人 PIN をランダムソルト付き鍵導出ハッシュ（scrypt 優先 / PBKDF2 互換）へ変換する."""
    validated_pin = validate_pin(pin)
    salt_bytes = bytes.fromhex(salt_hex) if salt_hex is not None else secrets.token_bytes(16)
    final_salt_hex = salt_bytes.hex()

    if hasattr(hashlib, "scrypt"):
        dk = hashlib.scrypt(
            validated_pin.encode("utf-8"),
            salt=salt_bytes,
            n=SCRYPT_N,
            r=SCRYPT_R,
            p=SCRYPT_P,
            dklen=SCRYPT_DKLEN,
        )
        encoded = f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${dk.hex()}"
    else:
        dk = hashlib.pbkdf2_hmac(
            "sha256",
            validated_pin.encode("utf-8"),
            salt_bytes,
            PBKDF2_ITERATIONS,
            dklen=SCRYPT_DKLEN,
        )
        encoded = f"pbkdf2_sha256${PBKDF2_ITERATIONS}${dk.hex()}"
    return final_salt_hex, encoded


def verify_pin_hash(pin: str, salt_hex: str, stored_hash: str) -> bool:
    """入力 PIN が保存済みソルト・ハッシュと一致するか定数時間比較で検証する."""
    if not isinstance(pin, str) or not PIN_RE.fullmatch(pin):
        return False
    try:
        salt_bytes = bytes.fromhex(salt_hex)
    except ValueError:
        return False

    parts = stored_hash.split("$")
    try:
        if len(parts) == 5 and parts[0] == "scrypt" and hasattr(hashlib, "scrypt"):
            n_val = int(parts[1])
            r_val = int(parts[2])
            p_val = int(parts[3])
            expected_hex = parts[4]
            dk = hashlib.scrypt(
                pin.encode("utf-8"),
                salt=salt_bytes,
                n=n_val,
                r=r_val,
                p=p_val,
                dklen=len(bytes.fromhex(expected_hex)),
            )
            return hmac.compare_digest(dk.hex(), expected_hex)
        if len(parts) == 3 and parts[0] == "pbkdf2_sha256":
            iterations = int(parts[1])
            expected_hex = parts[2]
            dk = hashlib.pbkdf2_hmac(
                "sha256",
                pin.encode("utf-8"),
                salt_bytes,
                iterations,
                dklen=len(bytes.fromhex(expected_hex)),
            )
            return hmac.compare_digest(dk.hex(), expected_hex)
    except (ValueError, OverflowError):
        return False
    return False


def _is_lockout_active(locked_until: datetime | None, now_dt: datetime) -> tuple[bool, int]:
    """ロック期限が現在有効かを返す.

    CMOS 電池切れ等の時刻巻き戻しにより (locked_until - now) が
    LOCKOUT_SECONDS + 5 秒を超える非現実的な長期ロックへ化けた場合は
    管理者が時刻校正のためログイン不能になるのを防ぐため無効扱いとする。
    """
    if locked_until is None:
        return False, 0
    delta_sec = (locked_until - now_dt).total_seconds()
    if delta_sec <= 0 or delta_sec > LOCKOUT_SECONDS + 5:
        return False, 0
    return True, max(1, int(math.ceil(delta_sec)))


def _row_to_user(row: sqlite3.Row) -> AuthUser:
    return AuthUser(
        operator_id=str(row["operator_id"]),
        display_name=str(row["display_name"]),
        role=str(row["role"]),
        is_active=bool(row["is_active"]),
        failed_attempts=int(row["failed_attempts"]),
        locked_until=row["locked_until"],
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


class AuthStore:
    """DATA/db/audit.db 内の担当者マスタ・認証ロック状態・アプリ設定を管理する."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self, *, manual_tx: bool = False) -> sqlite3.Connection:
        return connect_sqlite(self.db_path, timeout=5.0, manual_tx=manual_tx)

    def _init_db(self) -> None:
        now_iso = _format_iso(_now_jst())
        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        operator_id TEXT PRIMARY KEY,
                        display_name TEXT NOT NULL,
                        role TEXT NOT NULL CHECK (role IN ('operator', 'admin')),
                        pin_salt TEXT NOT NULL,
                        pin_hash TEXT NOT NULL,
                        is_active INTEGER NOT NULL DEFAULT 1,
                        failed_attempts INTEGER NOT NULL DEFAULT 0,
                        locked_until TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS auth_terminal_state (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        failed_attempts INTEGER NOT NULL DEFAULT 0,
                        locked_until TEXT,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO auth_terminal_state (id, failed_attempts, locked_until, updated_at)
                    VALUES (1, 0, NULL, ?)
                    """,
                    (now_iso,),
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS app_settings (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        updated_by TEXT NOT NULL
                    )
                    """
                )

    def has_any_active_admin(self) -> bool:
        """有効な管理者アカウントが 1 名以上存在するか判定する."""
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND is_active = 1"
            ).fetchone()
        return int(row["cnt"]) > 0

    def create_initial_admin(
        self,
        operator_id: str,
        display_name: str,
        pin: str,
        *,
        now: datetime | None = None,
    ) -> AuthUser:
        """初回起動時（有効管理者 0 名時）に初期管理者アカウントを原子的に作成する."""
        clean_id = validate_operator_id(operator_id)
        clean_name = validate_display_name(display_name)
        salt_hex, pin_hash = hash_pin(pin)
        now_iso = _format_iso(_now_jst(now))

        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
                cnt_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND is_active = 1"
                ).fetchone()
                if int(cnt_row["cnt"]) > 0:
                    raise ValueError("管理者はすでに登録されているため、初期セットアップは実行できません。")
                exists = conn.execute(
                    "SELECT 1 FROM users WHERE operator_id = ?",
                    (clean_id,),
                ).fetchone()
                if exists is not None:
                    raise ValueError(f"ユーザー ID「{clean_id}」はすでに使用されています。")
                try:
                    conn.execute(
                        """
                        INSERT INTO users (
                            operator_id, display_name, role, pin_salt, pin_hash,
                            is_active, failed_attempts, locked_until, created_at, updated_at
                        ) VALUES (?, ?, 'admin', ?, ?, 1, 0, NULL, ?, ?)
                        """,
                        (clean_id, clean_name, salt_hex, pin_hash, now_iso, now_iso),
                    )
                except sqlite3.IntegrityError as exc:
                    raise ValueError(f"ユーザー ID「{clean_id}」はすでに使用されています。") from exc
                row = conn.execute(
                    "SELECT * FROM users WHERE operator_id = ?",
                    (clean_id,),
                ).fetchone()
        assert row is not None
        return _row_to_user(row)

    def add_user(
        self,
        operator_id: str,
        display_name: str,
        role: str,
        pin: str,
        *,
        actor_id: str = "SYSTEM",
        now: datetime | None = None,
    ) -> AuthUser:
        """新規担当者アカウントを原子的に登録する."""
        _ = actor_id
        clean_id = validate_operator_id(operator_id)
        clean_name = validate_display_name(display_name)
        clean_role = validate_role(role)
        salt_hex, pin_hash = hash_pin(pin)
        now_iso = _format_iso(_now_jst(now))

        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
                exists = conn.execute(
                    "SELECT 1 FROM users WHERE operator_id = ?",
                    (clean_id,),
                ).fetchone()
                if exists is not None:
                    raise ValueError(f"ユーザー ID「{clean_id}」はすでに使用されています。")
                try:
                    conn.execute(
                        """
                        INSERT INTO users (
                            operator_id, display_name, role, pin_salt, pin_hash,
                            is_active, failed_attempts, locked_until, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, 1, 0, NULL, ?, ?)
                        """,
                        (clean_id, clean_name, clean_role, salt_hex, pin_hash, now_iso, now_iso),
                    )
                except sqlite3.IntegrityError as exc:
                    raise ValueError(f"ユーザー ID「{clean_id}」はすでに使用されています。") from exc
                row = conn.execute(
                    "SELECT * FROM users WHERE operator_id = ?",
                    (clean_id,),
                ).fetchone()
        assert row is not None
        return _row_to_user(row)

    def disable_user(
        self,
        operator_id: str,
        *,
        actor_id: str = "SYSTEM",
        now: datetime | None = None,
    ) -> AuthUser:
        """担当者を論理無効化（is_active = 0）する。最後の有効管理者は BEGIN IMMEDIATE で保護する."""
        clean_id = operator_id.strip()
        if actor_id and actor_id != "SYSTEM" and actor_id == clean_id:
            raise ValueError("現在ログイン中の自分自身のアカウントは無効化できません。")

        now_iso = _format_iso(_now_jst(now))
        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
                row = conn.execute(
                    "SELECT * FROM users WHERE operator_id = ?",
                    (clean_id,),
                ).fetchone()
                if row is None:
                    raise ValueError("指定されたユーザーが見つかりません。")
                if not bool(row["is_active"]):
                    raise ValueError("指定されたユーザーはすでに無効化されています。")

                if row["role"] == "admin":
                    cnt_row = conn.execute(
                        "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin' AND is_active = 1"
                    ).fetchone()
                    if int(cnt_row["cnt"]) <= 1:
                        raise ValueError("最後の有効な管理者は削除（無効化）できません。")

                conn.execute(
                    """
                    UPDATE users
                    SET is_active = 0, failed_attempts = 0, locked_until = NULL, updated_at = ?
                    WHERE operator_id = ?
                    """,
                    (now_iso, clean_id),
                )
                updated = conn.execute(
                    "SELECT * FROM users WHERE operator_id = ?",
                    (clean_id,),
                ).fetchone()
        assert updated is not None
        return _row_to_user(updated)

    def reset_pin(
        self,
        operator_id: str,
        new_pin: str,
        *,
        actor_id: str = "SYSTEM",
        now: datetime | None = None,
    ) -> AuthUser:
        """有効な担当者の PIN を再設定し、失敗回数・ロック状態をクリアする."""
        _ = actor_id
        clean_id = operator_id.strip()
        salt_hex, pin_hash = hash_pin(new_pin)
        now_iso = _format_iso(_now_jst(now))

        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
                row = conn.execute(
                    "SELECT * FROM users WHERE operator_id = ?",
                    (clean_id,),
                ).fetchone()
                if row is None:
                    raise ValueError("指定されたユーザーが見つかりません。")
                if not bool(row["is_active"]):
                    raise ValueError("無効化済みのユーザーの PIN は変更できません。")

                conn.execute(
                    """
                    UPDATE users
                    SET pin_salt = ?, pin_hash = ?, failed_attempts = 0, locked_until = NULL, updated_at = ?
                    WHERE operator_id = ?
                    """,
                    (salt_hex, pin_hash, now_iso, clean_id),
                )
                updated = conn.execute(
                    "SELECT * FROM users WHERE operator_id = ?",
                    (clean_id,),
                ).fetchone()
        assert updated is not None
        return _row_to_user(updated)

    def get_user(self, operator_id: str) -> AuthUser | None:
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE operator_id = ?",
                (operator_id.strip(),),
            ).fetchone()
        return _row_to_user(row) if row is not None else None

    def list_active_users(self) -> list[AuthUser]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT * FROM users
                WHERE is_active = 1
                ORDER BY CASE WHEN role = 'admin' THEN 0 ELSE 1 END, display_name ASC, operator_id ASC
                """
            ).fetchall()
        return [_row_to_user(r) for r in rows]

    def list_all_users(self) -> list[AuthUser]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT * FROM users
                ORDER BY is_active DESC, CASE WHEN role = 'admin' THEN 0 ELSE 1 END, operator_id ASC
                """
            ).fetchall()
        return [_row_to_user(r) for r in rows]

    def get_terminal_lock_remaining(self, *, now: datetime | None = None) -> int:
        now_dt = _now_jst(now)
        with closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT locked_until FROM auth_terminal_state WHERE id = 1"
            ).fetchone()
        if row is None or not row["locked_until"]:
            return 0
        until = _parse_iso(row["locked_until"])
        active, rem = _is_lockout_active(until, now_dt)
        return rem if active else 0

    def authenticate(
        self,
        operator_id: str,
        pin: str,
        *,
        now: datetime | None = None,
    ) -> AuthResult:
        """担当者 ID と個人 PIN を検証し、連続 5 回失敗時は 60 秒ロックを原子的に発動する."""
        clean_id = operator_id.strip()
        now_dt = _now_jst(now)
        now_iso = _format_iso(now_dt)

        # フェーズ 1: 短期読み取りで既存ロック状態および検証用ハッシュを取得（scrypt 中に DB 書込ロックを持たない）
        with closing(self._connect()) as conn:
            term_row = conn.execute(
                "SELECT locked_until FROM auth_terminal_state WHERE id = 1"
            ).fetchone()
            term_until = _parse_iso(term_row["locked_until"]) if term_row else None
            term_locked, term_rem = _is_lockout_active(term_until, now_dt)
            if term_locked:
                return AuthResult(
                    ok=False,
                    error=f"認証に連続して失敗したため、一時的にロックされています（残り {term_rem} 秒）。",
                    locked_remaining_seconds=term_rem,
                    lockout_triggered=False,
                )

            pre_user_row = conn.execute(
                "SELECT is_active, locked_until, pin_salt, pin_hash FROM users WHERE operator_id = ?",
                (clean_id,),
            ).fetchone()
            if pre_user_row is not None and bool(pre_user_row["is_active"]):
                user_until = _parse_iso(pre_user_row["locked_until"])
                user_locked, user_rem = _is_lockout_active(user_until, now_dt)
                if user_locked:
                    return AuthResult(
                        ok=False,
                        error=f"認証に連続して失敗したため、一時的にロックされています（残り {user_rem} 秒）。",
                        locked_remaining_seconds=user_rem,
                        lockout_triggered=False,
                    )

        # フェーズ 2: トランザクション外で CPU 負荷の高い PIN ハッシュ検証を実行
        candidate_salt = str(pre_user_row["pin_salt"]) if (pre_user_row and bool(pre_user_row["is_active"])) else ""
        candidate_hash = str(pre_user_row["pin_hash"]) if (pre_user_row and bool(pre_user_row["is_active"])) else ""
        verified_candidate = bool(candidate_salt and candidate_hash) and verify_pin_hash(
            pin, candidate_salt, candidate_hash
        )

        # フェーズ 3: BEGIN IMMEDIATE で最新 DB 状態を再読込し、ロック判定・カウンタ更新を原子的に確定
        with closing(self._connect(manual_tx=True)) as conn:
            with sqlite_immediate_tx(conn):
                term_row = conn.execute(
                    "SELECT failed_attempts, locked_until FROM auth_terminal_state WHERE id = 1"
                ).fetchone()
                term_failed = int(term_row["failed_attempts"]) if term_row else 0
                term_until = _parse_iso(term_row["locked_until"]) if term_row else None

                term_locked, term_rem = _is_lockout_active(term_until, now_dt)
                if term_locked:
                    return AuthResult(
                        ok=False,
                        error=f"認証に連続して失敗したため、一時的にロックされています（残り {term_rem} 秒）。",
                        locked_remaining_seconds=term_rem,
                        lockout_triggered=False,
                    )
                if term_until is not None:
                    term_failed = 0
                    conn.execute(
                        "UPDATE auth_terminal_state SET failed_attempts = 0, locked_until = NULL, updated_at = ? WHERE id = 1",
                        (now_iso,),
                    )

                user_row = conn.execute(
                    "SELECT * FROM users WHERE operator_id = ?",
                    (clean_id,),
                ).fetchone()

                user_failed = 0
                if user_row is not None and bool(user_row["is_active"]):
                    user_failed = int(user_row["failed_attempts"])
                    user_until = _parse_iso(user_row["locked_until"])
                    user_locked, user_rem = _is_lockout_active(user_until, now_dt)
                    if user_locked:
                        return AuthResult(
                            ok=False,
                            error=f"認証に連続して失敗したため、一時的にロックされています（残り {user_rem} 秒）。",
                            locked_remaining_seconds=user_rem,
                            lockout_triggered=False,
                        )
                    if user_until is not None:
                        user_failed = 0
                        conn.execute(
                            "UPDATE users SET failed_attempts = 0, locked_until = NULL, updated_at = ? WHERE operator_id = ?",
                            (now_iso, clean_id),
                        )

                # 直前に無効化や PIN 変更が割り込んでいないことも再検証
                pin_ok = (
                    verified_candidate
                    and user_row is not None
                    and bool(user_row["is_active"])
                    and str(user_row["pin_salt"]) == candidate_salt
                    and str(user_row["pin_hash"]) == candidate_hash
                )

                if pin_ok:
                    conn.execute(
                        "UPDATE auth_terminal_state SET failed_attempts = 0, locked_until = NULL, updated_at = ? WHERE id = 1",
                        (now_iso,),
                    )
                    conn.execute(
                        "UPDATE users SET failed_attempts = 0, locked_until = NULL, updated_at = ? WHERE operator_id = ?",
                        (now_iso, clean_id),
                    )
                    refreshed = conn.execute(
                        "SELECT * FROM users WHERE operator_id = ?",
                        (clean_id,),
                    ).fetchone()
                    assert refreshed is not None
                    return AuthResult(ok=True, user=_row_to_user(refreshed))

                # 失敗時は DB 上の最新カウンタへ原子的に +1
                new_term_failed = term_failed + 1
                new_term_until: str | None = None
                lockout_triggered = False

                if new_term_failed >= MAX_FAILED_ATTEMPTS:
                    new_term_until = _format_iso(now_dt + timedelta(seconds=LOCKOUT_SECONDS))
                    lockout_triggered = True

                conn.execute(
                    """
                    UPDATE auth_terminal_state
                    SET failed_attempts = ?, locked_until = ?, updated_at = ?
                    WHERE id = 1
                    """,
                    (new_term_failed, new_term_until, now_iso),
                )

                if user_row is not None and bool(user_row["is_active"]):
                    new_user_failed = user_failed + 1
                    new_user_until: str | None = None
                    if new_user_failed >= MAX_FAILED_ATTEMPTS:
                        new_user_until = _format_iso(now_dt + timedelta(seconds=LOCKOUT_SECONDS))
                        lockout_triggered = True
                    conn.execute(
                        """
                        UPDATE users
                        SET failed_attempts = ?, locked_until = ?, updated_at = ?
                        WHERE operator_id = ?
                        """,
                        (new_user_failed, new_user_until, now_iso, clean_id),
                    )

        if lockout_triggered:
            return AuthResult(
                ok=False,
                error=f"認証に {MAX_FAILED_ATTEMPTS} 回連続で失敗したため、{LOCKOUT_SECONDS} 秒間ロックしました。",
                locked_remaining_seconds=LOCKOUT_SECONDS,
                lockout_triggered=True,
            )
        return AuthResult(
            ok=False,
            error="ユーザー ID または PIN が正しくありません。",
        )

    def verify_pin(
        self,
        operator_id: str,
        pin: str,
        *,
        now: datetime | None = None,
    ) -> AuthResult:
        """ログイン中担当者の PIN 再認証を行う（辞書エクスポート等の機密操作向け）."""
        return self.authenticate(operator_id, pin, now=now)

    def get_settings(self) -> AppSettings:
        """永続化されている管理者設定を読み込む（未設定項目は既定値）."""
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
        raw = {str(r["key"]): str(r["value"]) for r in rows}

        try:
            idle_min = int(raw.get("idle_timeout_minutes", IDLE_TIMEOUT_DEFAULT_MINUTES))
        except ValueError:
            idle_min = IDLE_TIMEOUT_DEFAULT_MINUTES
        idle_min = max(IDLE_TIMEOUT_MIN_MINUTES, min(IDLE_TIMEOUT_MAX_MINUTES, idle_min))

        try:
            threshold = float(raw.get("score_threshold", DEFAULT_SCORE_THRESHOLD))
        except ValueError:
            threshold = DEFAULT_SCORE_THRESHOLD
        threshold = max(MIN_SCORE_THRESHOLD, min(MAX_SCORE_THRESHOLD, threshold))

        delete_src_str = raw.get("delete_usb_source", "0").strip().lower()
        delete_src = delete_src_str in {"1", "true", "yes", "on"}

        return AppSettings(
            idle_timeout_minutes=idle_min,
            score_threshold=threshold,
            delete_usb_source=delete_src,
        )

    def update_settings(
        self,
        *,
        idle_timeout_minutes: int | None = None,
        score_threshold: float | None = None,
        delete_usb_source: bool | None = None,
        actor_id: str = "SYSTEM",
        now: datetime | None = None,
    ) -> AppSettings:
        """管理者詳細オプションを検証して永続化する."""
        updates: dict[str, str] = {}
        if idle_timeout_minutes is not None:
            if not isinstance(idle_timeout_minutes, int) or isinstance(idle_timeout_minutes, bool):
                raise ValueError("無操作自動ロック時間は整数（分）で指定してください。")
            if not (IDLE_TIMEOUT_MIN_MINUTES <= idle_timeout_minutes <= IDLE_TIMEOUT_MAX_MINUTES):
                raise ValueError(
                    f"無操作自動ロック時間は {IDLE_TIMEOUT_MIN_MINUTES}〜{IDLE_TIMEOUT_MAX_MINUTES} 分の範囲で指定してください。"
                )
            updates["idle_timeout_minutes"] = str(idle_timeout_minutes)

        if score_threshold is not None:
            val = float(score_threshold)
            if not (MIN_SCORE_THRESHOLD <= val <= MAX_SCORE_THRESHOLD):
                raise ValueError(
                    f"AI 検出感度は {MIN_SCORE_THRESHOLD:.2f}〜{MAX_SCORE_THRESHOLD:.2f} の範囲で指定してください。"
                )
            updates["score_threshold"] = f"{val:.2f}"

        if delete_usb_source is not None:
            updates["delete_usb_source"] = "1" if bool(delete_usb_source) else "0"

        if updates:
            now_iso = _format_iso(_now_jst(now))
            clean_actor = (actor_id or "SYSTEM").strip() or "SYSTEM"
            with closing(self._connect(manual_tx=True)) as conn:
                with sqlite_immediate_tx(conn):
                    for key, val in updates.items():
                        conn.execute(
                            """
                            INSERT INTO app_settings (key, value, updated_at, updated_by)
                            VALUES (?, ?, ?, ?)
                            ON CONFLICT(key) DO UPDATE SET
                                value = excluded.value,
                                updated_at = excluded.updated_at,
                                updated_by = excluded.updated_by
                            """,
                            (key, val, now_iso, clean_actor),
                        )

        return self.get_settings()


def assert_active_permission(
    operator_id: str,
    operator_role: str,
    permission: str,
    *,
    auth_store: AuthStore | None = None,
    role_error_message: str = "この操作は管理者のみ実行できます。",
    active_error_message: str = "この操作は有効な管理者アカウントのみ実行できます。",
) -> AuthUser | None:
    """操作者のロール権限および（auth_store 指定時は）DB 上の有効状態・実ロールを二重検証する."""
    if not has_permission(operator_role, permission):
        raise PermissionError(role_error_message)
    if auth_store is None:
        return None
    user = auth_store.get_user(operator_id)
    if user is None or not user.is_active or not has_permission(user.role, permission):
        raise PermissionError(active_error_message)
    return user


def verify_admin_reauth(
    auth_store: AuthStore,
    logger: Any,
    *,
    operator_id: str,
    admin_pin: str,
    required_permission: str,
    context: str,
    operator_name: str = "",
    operator_role: str = "",
    now: datetime | None = None,
    permission_error_message: str = "この操作は有効な管理者アカウントのみ実行できます。",
) -> AdminReauthResult:
    """管理者 PIN 再認証・失敗時 LOGIN_FAIL 監査記録・DB 上の実ロール権限検証を一元実行する."""
    now_dt = _now_jst(now)
    auth_res = auth_store.verify_pin(operator_id, admin_pin, now=now_dt)
    if not auth_res.ok:
        target_user = auth_store.get_user(operator_id) if (not operator_name or not operator_role) else None
        resolved_name = operator_name or (target_user.display_name if target_user else operator_id)
        resolved_role = operator_role or (target_user.role if target_user else "unknown")
        fail_status = "BLOCKED" if auth_res.locked_remaining_seconds > 0 else "WARN"
        note_parts = [f"target_id={operator_id}", f"context={context}"]
        if auth_res.locked_remaining_seconds > 0:
            note_parts.append(f"locked_sec={auth_res.locked_remaining_seconds}")
        logger.log_event(
            action="LOGIN_FAIL",
            status=fail_status,
            note="; ".join(note_parts),
            operator_id=operator_id,
            operator_name=resolved_name,
            operator_role=resolved_role,
            timestamp=now_dt,
        )
        return AdminReauthResult(
            ok=False,
            error=auth_res.error or "管理者 PIN の再認証に失敗しました。",
            auth_failed=True,
        )

    if (
        auth_res.user is None
        or not auth_res.user.is_active
        or not has_permission(auth_res.user.role, required_permission)
    ):
        raise PermissionError(permission_error_message)

    return AdminReauthResult(ok=True, user=auth_res.user)
