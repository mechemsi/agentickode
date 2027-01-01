# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Shared fixtures for all tests.

Uses an in-memory SQLite database (via aiosqlite) so tests run without
any external PostgreSQL dependency. JSONB columns are mapped to SQLite JSON.
"""

from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.types import JSON

from backend.models import Base
from backend.services.chromadb_service import ChromaDBService
from backend.services.container import ServiceContainer
from backend.services.ollama_service import OllamaService
from backend.services.openhands_service import OpenHandsService


@event.listens_for(Base.metadata, "column_reflect")
def _map_jsonb(inspector, table, column_info):
    if isinstance(column_info["type"], JSONB):
        column_info["type"] = JSON()


def _render_jsonb_as_json(metadata):
    """Replace JSONB columns with JSON for SQLite compatibility."""
    for table in metadata.tables.values():
        for column in table.columns:
            if isinstance(column.type, JSONB):
                column.type = JSON()


@pytest.fixture()
async def db_engine():
    """Create an async in-memory SQLite engine with all tables.

    Enables PRAGMA foreign_keys=ON so ondelete clauses behave like Postgres.
    Without this, SQLite silently ignores FK constraints and cascade behavior
    can't be tested.
    """
    _render_jsonb_as_json(Base.metadata)
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_sqlite_fks(dbapi_conn, _):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture()
async def db_session(db_engine) -> AsyncGenerator[AsyncSession, None]:
    """Provide a clean async session per test."""
    session_factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session


@pytest.fixture()
async def client(db_engine, monkeypatch) -> AsyncGenerator[AsyncClient, None]:
    """HTTP test client with the FastAPI app, using in-memory DB.

    Patches `get_db` to use the test database, disables the worker and switches the
    login off; tests/integration/test_auth_api.py tests the app with the login on.
    """
    monkeypatch.setattr("backend.config.settings.auth_disabled", True)
    session_factory = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)

    async def _override_get_db():
        async with session_factory() as session:
            yield session

    # Patch worker so it doesn't start during tests
    with patch("backend.main.WorkerEngine") as mock_worker_cls:
        mock_worker_cls.return_value = AsyncMock()
        mock_worker_cls.return_value.run = AsyncMock()
        mock_worker_cls.return_value.stop = AsyncMock()

        from backend.database import get_db
        from backend.main import app

        app.dependency_overrides[get_db] = _override_get_db
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac
        app.dependency_overrides.clear()


@pytest.fixture()
def mock_services() -> ServiceContainer:
    """ServiceContainer with all services mocked."""
    from backend.services.agent_resolver import AgentResolver

    ollama = AsyncMock(spec=OllamaService)
    openhands = AsyncMock(spec=OpenHandsService)
    chromadb = AsyncMock(spec=ChromaDBService)
    agent_resolver = AsyncMock(spec=AgentResolver)
    return ServiceContainer(
        ollama=ollama,
        openhands=openhands,
        chromadb=chromadb,
        agent_resolver=agent_resolver,
    )


@pytest.fixture()
async def seed_proj1(db_session):
    """Idempotently seed the default ``proj-1`` ProjectConfig.

    Tests using ``make_task_run`` rely on the default ``project_id='proj-1'``;
    after PRAGMA foreign_keys=ON was enabled (commit 5992b83), inserting a
    TaskRun without that parent row raises IntegrityError. Request this
    fixture (or pull it in via ``pytestmark = pytest.mark.usefixtures(...)``)
    from any test that uses the default. It's a no-op when the row already
    exists, so it composes safely with tests that create their own proj-1.
    """
    from backend.models import ProjectConfig

    existing = await db_session.get(ProjectConfig, "proj-1")
    if existing is None:
        db_session.add(
            ProjectConfig(
                project_id="proj-1",
                project_slug="proj-1",
                repo_owner="org",
                repo_name="repo",
            )
        )
        await db_session.commit()


@pytest.fixture()
def make_task_run():
    """Factory for creating TaskRun instances with sensible defaults.

    NOTE: tests committing a TaskRun built with the default
    ``project_id='proj-1'`` should also request the ``seed_proj1`` fixture
    so the parent ProjectConfig row exists.
    """
    from backend.models import TaskRun

    def _make(**overrides):
        defaults = {
            "task_id": "TASK-1",
            "project_id": "proj-1",
            "title": "Test task",
            "description": "A test description",
            "branch_name": "feature/ai-TASK-1",
            "workspace_path": "/workspaces/proj-1",
            "repo_owner": "org",
            "repo_name": "repo",
            "default_branch": "main",
            "task_source": "plane",
            "git_provider": "gitea",
            "task_source_meta": {},
            "status": "pending",
            "max_retries": 3,
        }
        defaults.update(overrides)
        return TaskRun(**defaults)

    return _make
