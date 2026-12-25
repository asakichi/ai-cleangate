"""AI CleanGate テスト共通フィクスチャ（JST 日時生成・仮想端末環境・認証/監査ストア初期化）."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path

import pytest

from src.audit_log import AuditLogger
from src.auth import AuthStore
from src.common import JST
from src.config import DataPaths
from src.dictionary import LocalDictionary


@dataclass(frozen=True)
class TerminalFixture:
    """テスト用の仮想端末環境一式（2DB・設定ファイル・USB マウント）."""

    paths: DataPaths
    logger: AuditLogger
    auth: AuthStore
    dictionary: LocalDictionary
    policy_path: Path
    seed_path: Path
    usb: Path


def _build_jst(
    year: int,
    month: int,
    day: int,
    hour: int = 10,
    minute: int = 0,
    second: int = 0,
) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=JST)


@pytest.fixture
def make_jst() -> Callable[..., datetime]:
    """JST タイムゾーン付き datetime を構築する共通ヘルパーフィクスチャ."""
    return _build_jst


@pytest.fixture
def stores_factory(tmp_path: Path) -> Callable[..., tuple[AuditLogger, AuthStore]]:
    """AuditLogger と初期管理者/一般担当者付き AuthStore を構築するファクトリ."""

    def _create(
        base: Path | None = None,
        *,
        enforce_clock_guard: bool = True,
        initial_time: datetime | None = None,
    ) -> tuple[AuditLogger, AuthStore]:
        root = base if base is not None else tmp_path
        db_path = root / "DATA" / "db" / "audit.db"
        logger = AuditLogger(db_path, enforce_clock_guard=enforce_clock_guard)
        auth = AuthStore(db_path)
        t0 = initial_time or _build_jst(2026, 12, 1, 9, 0, 0)
        auth.create_initial_admin("admin01", "管理 太郎", "1234", now=t0)
        auth.add_user("emp001", "一般 花子", "operator", "5678", actor_id="admin01", now=t0)
        return logger, auth

    return _create


@pytest.fixture
def terminal_factory(tmp_path: Path) -> Callable[..., TerminalFixture]:
    """DATA 5フォルダ・2DB・設定ファイル・USB を一括構築する仮想端末ファクトリ."""

    def _create(
        base: Path | None = None,
        *,
        plan: str = "standard",
        retention_days: int = 1825,
        create_policy: bool = True,
        seed_categories: dict[str, list[str]] | None = None,
        enforce_clock_guard: bool = True,
        create_default_users: bool = False,
        initial_time: datetime | None = None,
    ) -> TerminalFixture:
        root = base if base is not None else tmp_path
        root.mkdir(parents=True, exist_ok=True)
        paths = DataPaths(root / "DATA")
        paths.ensure_dirs()
        cfg_dir = root / "config"
        cfg_dir.mkdir(parents=True, exist_ok=True)

        policy_path = cfg_dir / "plan_policy.json"
        if create_policy:
            policy_path.write_text(
                json.dumps(
                    {
                        "plan": plan,
                        "audit_retention_days": retention_days,
                        "description": f"{plan} ({retention_days}日)",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

        categories = (
            seed_categories
            if seed_categories is not None
            else {"LOCAL_FACILITY": ["さくら病院", "あおば医院"]}
        )
        seed_path = cfg_dir / "local_dictionary.json"
        seed_path.write_text(
            json.dumps(
                {"description": "初期辞書", "categories": categories},
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

        dictionary = LocalDictionary(paths.dictionary_db, seed_json_path=seed_path)
        logger = AuditLogger(
            paths.audit_db,
            policy_path=policy_path,
            enforce_clock_guard=enforce_clock_guard,
        )
        auth = AuthStore(paths.audit_db)
        if create_default_users:
            t0 = initial_time or _build_jst(2026, 12, 1, 9, 0, 0)
            auth.create_initial_admin("admin01", "管理 太郎", "1234", now=t0)
            auth.add_user("emp001", "一般 花子", "operator", "5678", actor_id="admin01", now=t0)

        usb = root / "usb"
        usb.mkdir(parents=True, exist_ok=True)
        return TerminalFixture(
            paths=paths,
            logger=logger,
            auth=auth,
            dictionary=dictionary,
            policy_path=policy_path,
            seed_path=seed_path,
            usb=usb,
        )

    return _create
