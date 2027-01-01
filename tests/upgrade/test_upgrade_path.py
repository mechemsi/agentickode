# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""A v0.5.2 database upgrades to the current schema and keeps its data.

Needs a PostgreSQL server at DATABASE_URL (the dev container and CI have one).
Works in a database of its own, which it creates and drops.
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import uuid
from collections.abc import Awaitable, Callable, Iterable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import asyncpg
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from backend.config import settings
from backend.main import _run_migrations
from backend.models import Base
from backend.repositories.auth_repo import AuthRepository
from backend.seed.agent_settings import seed_agent_settings
from backend.seed.flow_prompts import seed_flow_prompts
from backend.services import encryption
from backend.services.auth.admin_password import ensure_admin_password
from backend.services.auth.credentials import verify_password
from backend.services.workspace.worker_password import encrypt_stored_passwords

ROOT = Path(__file__).resolve().parents[2]
STARTUP = Path(__file__).with_name("startup_v0_5_2.sql")
SEED = Path(__file__).with_name("seed_v0_5_2.sql")
V0_5_2_REVISION = "038"

KEPT_TABLES = [
    "workspace_servers",
    "project_configs",
    "project_workspace_servers",
    "project_instructions",
    "project_secrets",
    "agent_settings",
    "task_runs",
    "agent_invocations",
    "task_logs",
    "discovered_agents",
    "workspace_readiness",
    "platform_crons",
    "git_connections",
]
REMOVED_TABLES = [
    "workflow_templates",
    "phase_executions",
    "role_configs",
    "role_prompt_overrides",
    "role_assignments",
]
REMOVED_COLUMNS = {
    "task_runs": {"workflow_template_id"},
    "agent_invocations": {"phase_execution_id"},
}

Rows = dict[str, list[dict[str, Any]]]


def _alembic_upgrade(database_url: str, revision: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", revision],
        cwd=ROOT,
        env={**os.environ, "DATABASE_URL": database_url, "PYTHONPATH": str(ROOT)},
        check=True,
    )


async def _execute(database_url: str, sql: str) -> None:
    connection = await asyncpg.connect(database_url.replace("+asyncpg", ""))
    try:
        await connection.execute(sql)
    finally:
        await connection.close()


async def _rows(database_url: str, tables: Iterable[str] = KEPT_TABLES) -> Rows:
    connection = await asyncpg.connect(database_url.replace("+asyncpg", ""))
    try:
        return {
            table: [
                json.loads(record[0])
                for record in await connection.fetch(f"SELECT to_jsonb(t) FROM {table} t")
            ]
            for table in tables
        }
    finally:
        await connection.close()


async def _with_engine(database_url: str, use: Callable[[AsyncEngine], Awaitable[None]]) -> None:
    engine = create_async_engine(database_url)
    try:
        await use(engine)
    finally:
        await engine.dispose()


@pytest.fixture(scope="module")
def upgrade() -> Iterator[tuple[str, Rows]]:
    """Seed a v0.5.2 database, upgrade it, and yield (url, rows before the upgrade)."""
    server = settings.database_url
    name = f"upgrade_test_{uuid.uuid4().hex[:12]}"
    database_url = f"{server.rsplit('/', 1)[0]}/{name}"
    asyncio.run(_execute(server, f"CREATE DATABASE {name}"))
    try:
        _alembic_upgrade(database_url, V0_5_2_REVISION)
        asyncio.run(_execute(database_url, STARTUP.read_text(encoding="utf-8")))
        asyncio.run(_execute(database_url, SEED.read_text(encoding="utf-8")))
        before = asyncio.run(_rows(database_url))
        _alembic_upgrade(database_url, "head")
        yield database_url, before
    finally:
        asyncio.run(_execute(server, f"DROP DATABASE {name} WITH (FORCE)"))


def _assert_rows_kept(before: Rows, after: Rows) -> None:
    for table, old_rows in before.items():
        removed = REMOVED_COLUMNS.get(table, set())
        assert old_rows, f"the seed has no {table}"
        for old in old_rows:
            expected = {column: value for column, value in old.items() if column not in removed}
            kept = [{column: row.get(column) for column in expected} for row in after[table]]
            assert expected in kept, f"a row of {table} was lost or changed"


def test_projects_runs_and_settings_survive(upgrade: tuple[str, Rows]) -> None:
    database_url, before = upgrade

    _assert_rows_kept(before, asyncio.run(_rows(database_url)))


@pytest.mark.skipif(
    not shutil.which("pg_dump") and not os.environ.get("CI"),
    reason="needs pg_dump and psql of the server's version",
)
def test_the_backup_from_before_brings_everything_back(tmp_path: Path) -> None:
    """The way back of docs/upgrading.md. Templates and roles exist nowhere else after the upgrade."""
    server = settings.database_url
    name = f"upgrade_test_{uuid.uuid4().hex[:12]}"
    old, restored = (f"{server.rsplit('/', 1)[0]}/{n}" for n in (name, f"{name}_back"))
    tables = [*KEPT_TABLES, *REMOVED_TABLES, "alembic_version"]
    backup = tmp_path / "backup.sql"
    asyncio.run(_execute(server, f"CREATE DATABASE {name}"))
    asyncio.run(_execute(server, f"CREATE DATABASE {name}_back"))
    try:
        _alembic_upgrade(old, V0_5_2_REVISION)
        asyncio.run(_execute(old, STARTUP.read_text(encoding="utf-8")))
        asyncio.run(_execute(old, SEED.read_text(encoding="utf-8")))
        before = asyncio.run(_rows(old, tables))
        with backup.open("w") as file:
            subprocess.run(["pg_dump", old.replace("+asyncpg", "")], stdout=file, check=True)
        _alembic_upgrade(old, "head")

        psql = ["psql", "-q", "-v", "ON_ERROR_STOP=1", restored.replace("+asyncpg", "")]
        with backup.open() as file:
            subprocess.run(psql, stdin=file, stdout=subprocess.DEVNULL, check=True)
        after = asyncio.run(_rows(restored, tables))
    finally:
        for database in (name, f"{name}_back"):
            asyncio.run(_execute(server, f"DROP DATABASE {database} WITH (FORCE)"))

    assert after["alembic_version"] == [{"version_num": V0_5_2_REVISION}]
    assert any(row["name"] == "house-rules" for row in after["workflow_templates"])
    assert {t: sorted(map(str, r)) for t, r in after.items()} == {
        t: sorted(map(str, r)) for t, r in before.items()
    }


def test_removed_engine_tables_are_gone(upgrade: tuple[str, Rows]) -> None:
    async def existing() -> list[str]:
        connection = await asyncpg.connect(upgrade[0].replace("+asyncpg", ""))
        try:
            records = await connection.fetch(
                "SELECT tablename FROM pg_tables WHERE tablename = ANY($1)", REMOVED_TABLES
            )
            return [record["tablename"] for record in records]
        finally:
            await connection.close()

    assert asyncio.run(existing()) == []


def test_the_app_starts_twice_keeps_the_data_and_loads_every_model(
    upgrade: tuple[str, Rows],
) -> None:
    """Startup alters tables and seeds defaults too, outside of Alembic."""
    database_url, before = upgrade

    async def start(engine: AsyncEngine) -> None:
        with patch("backend.main.db_engine", engine):
            await _run_migrations()
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await seed_agent_settings(session)
            await seed_flow_prompts(session)

    asyncio.run(_with_engine(database_url, start))
    asyncio.run(_with_engine(database_url, start))

    _assert_rows_kept(before, asyncio.run(_rows(database_url)))

    async def load_all(engine: AsyncEngine) -> None:
        async with AsyncSession(engine) as session:
            for mapper in Base.registry.mappers:
                await session.execute(select(mapper.class_))

    asyncio.run(_with_engine(database_url, load_all))


def test_an_upgraded_install_is_not_locked_out(
    upgrade: tuple[str, Rows], caplog: pytest.LogCaptureFixture
) -> None:
    """Without any new setting, the first start shows a password that works."""

    async def start(engine: AsyncEngine) -> None:
        async with AsyncSession(engine) as session:
            old_env = settings.model_copy(update={"admin_password": "", "auth_disabled": False})
            await ensure_admin_password(session, old_env)
            stored = await AuthRepository(session).password_hash()
        shown = [record for record in caplog.records if "Admin password" in record.getMessage()]
        assert len(shown) == 1
        assert stored is not None
        assert verify_password(str(shown[0].args[0]), stored)

    asyncio.run(_with_engine(upgrade[0], start))


def test_a_stored_worker_password_is_encrypted_by_the_first_start(
    upgrade: tuple[str, Rows], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def start(engine: AsyncEngine) -> None:
        async with AsyncSession(engine) as session:
            await session.execute(text("UPDATE workspace_servers SET worker_user_password = 'pw'"))
            await session.commit()
            await encrypt_stored_passwords(session)
            columns = "worker_user_password, worker_user_password_enc"
            rows = (await session.execute(text(f"SELECT {columns} FROM workspace_servers"))).all()
        assert rows
        assert all(plain is None for plain, _ in rows)
        assert {encryption.decrypt_value(encrypted) for _, encrypted in rows} == {"pw"}

    monkeypatch.setattr(settings, "encryption_key", Fernet.generate_key().decode())
    monkeypatch.setattr(encryption, "_fernet", None)
    asyncio.run(_with_engine(upgrade[0], start))
