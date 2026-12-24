# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""The dispatcher reserves a server for runs created without one."""

from unittest.mock import AsyncMock, patch

import pytest

from backend.models import ProjectConfig, ProjectWorkspaceServer, WorkspaceServer
from backend.worker.engine import WorkerEngine

pytestmark = pytest.mark.usefixtures("seed_proj1")


@pytest.fixture()
def add_servers(db_session):
    """Persist servers assigned to proj-1, in priority order, and return their ids."""

    async def _add(*limits: int) -> list[int]:
        servers = [
            WorkspaceServer(name=f"ws-{n}", hostname=f"host-{n}", max_concurrent_tasks=limit)
            for n, limit in enumerate(limits)
        ]
        db_session.add_all(servers)
        await db_session.flush()
        db_session.add_all(
            ProjectWorkspaceServer(
                project_id="proj-1", workspace_server_id=server.id, priority=priority
            )
            for priority, server in enumerate(servers)
        )
        await db_session.commit()
        return [server.id for server in servers]

    return _add


@pytest.fixture()
def add_run(db_session, make_task_run):
    async def _add(**overrides):
        run = make_task_run(**overrides)
        db_session.add(run)
        await db_session.commit()
        return run

    return _add


async def _dispatch(session, active_per_server: dict[int, int] | None = None) -> set[int]:
    """Run one dispatch pass and return the ids of the started runs."""
    counts = active_per_server or {}
    queue = AsyncMock()
    queue.get_server_active_count.side_effect = lambda server_id: counts.get(server_id, 0)
    engine = WorkerEngine()
    with (
        patch.object(engine, "_run_pipeline", new_callable=AsyncMock),
        patch("backend.worker.engine.queue_service", queue),
    ):
        await engine._dispatch_pending(session)
    return set(engine._active_runs)


async def test_occupied_server_is_skipped_when_queued_work_ties_the_load(
    db_session, add_servers, add_run
):
    preferred, other = await add_servers(2, 2)
    await add_run(task_id="busy", status="running", workspace_server_id=preferred)
    run = await add_run(task_id="webhook")
    queued = await add_run(task_id="queued", workspace_server_id=other)

    assert await _dispatch(db_session, {preferred: 1}) == {run.id}
    assert run.workspace_server_id == other
    assert queued.status == "pending"


async def test_run_waits_when_every_server_is_occupied(db_session, add_servers, add_run):
    first, second = await add_servers(2, 2)
    await add_run(task_id="busy-1", status="running", workspace_server_id=first)
    await add_run(task_id="busy-2", status="running", workspace_server_id=second)
    run = await add_run(task_id="webhook")

    assert await _dispatch(db_session, {first: 1, second: 1}) == set()
    assert run.workspace_server_id is None


async def test_server_at_capacity_is_skipped(db_session, add_servers, add_run):
    """The capacity counts runs of every project, not only this one."""
    full, free = await add_servers(1, 1)
    run = await add_run(task_id="webhook")

    assert await _dispatch(db_session, {full: 1}) == {run.id}
    assert run.workspace_server_id == free


async def test_two_runs_in_one_pass_get_different_servers(db_session, add_servers, add_run):
    first, second = await add_servers(1, 1)
    runs = [await add_run(task_id=f"webhook-{n}") for n in range(3)]

    assert len(await _dispatch(db_session)) == 2
    assert sorted(run.workspace_server_id or 0 for run in runs) == [0, first, second]


async def test_capacity_counts_other_projects_started_in_the_same_pass(
    db_session, add_servers, add_run
):
    (shared,) = await add_servers(1)
    db_session.add(
        ProjectConfig(project_id="proj-2", project_slug="p2", repo_owner="o", repo_name="r")
    )
    await db_session.flush()
    db_session.add(ProjectWorkspaceServer(project_id="proj-2", workspace_server_id=shared))
    await db_session.commit()
    await add_run(task_id="webhook-1")
    await add_run(task_id="webhook-2", project_id="proj-2")

    assert len(await _dispatch(db_session)) == 1
