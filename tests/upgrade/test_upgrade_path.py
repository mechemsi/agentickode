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
import subprocess
import sys
import uuid
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import asyncpg
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from backend.config import settings
from backend.main import _run_migrations
from backend.models import Base
from backend.seed.agent_settings import seed_agent_settings
from backend.seed.flow_prompts import seed_flow_prompts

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


async def _rows(database_url: str) -> Rows:
    connection = await asyncpg.connect(database_url.replace("+asyncpg", ""))
    try:
        return {
            table: [
                json.loads(record[0])
                for record in await connection.fetch(f"SELECT to_jsonb(t) FROM {table} t")
            ]
            for table in KEPT_TABLES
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
