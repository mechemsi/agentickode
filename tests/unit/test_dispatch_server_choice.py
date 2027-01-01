# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""The dispatcher reserves a server for runs created without one."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from backend.models import ProjectConfig, ProjectWorkspaceServer, WorkspaceServer
from backend.services.queue_service import QueueService
from backend.worker.engine import WorkerEngine
from backend.worker.phases._helpers import get_workspace_server_id
from backend.worker.steps.agent_step import run_agent_step

pytestmark = pytest.mark.usefixtures("seed_proj1")

OTHER_RUN = 9000  # a run that was active before the pass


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


@pytest.fixture()
def add_second_project(db_session):
    async def _add(server_id: int) -> str:
        db_session.add(
            ProjectConfig(project_id="proj-2", project_slug="p2", repo_owner="o", repo_name="r")
        )
        await db_session.flush()
        db_session.add(ProjectWorkspaceServer(project_id="proj-2", workspace_server_id=server_id))
        await db_session.commit()
        return "proj-2"

    return _add


async def _dispatch(
    session, active_per_server: dict[int, set[int]] | None = None, registers_on: int | None = None
) -> set[int]:
    """Run one dispatch pass and return the ids of the started runs.

    With ``registers_on``, a started run adds itself to that server's active runs in Redis
    while the pass is still going, as the real pipeline does.
    """
    active = {server_id: set(runs) for server_id, runs in (active_per_server or {}).items()}

    async def smembers(key: str) -> set[str]:
        await asyncio.sleep(0)  # real Redis I/O lets the started pipelines run
        return {str(run_id) for run_id in active.get(int(key.split(":")[1]), set())}

    async def run_pipeline(run_id: int) -> None:
        if registers_on is not None:
            active.setdefault(registers_on, set()).add(run_id)

    queue = QueueService()
    queue._redis = AsyncMock()
    queue._redis.smembers.side_effect = smembers
    engine = WorkerEngine()
    with (
        patch.object(engine, "_run_pipeline", side_effect=run_pipeline),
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

    assert await _dispatch(db_session, {preferred: {OTHER_RUN}}) == {run.id}
    assert run.workspace_server_id == other
    assert queued.status == "pending"


async def test_run_waits_when_every_server_is_occupied(db_session, add_servers, add_run):
    first, second = await add_servers(2, 2)
    await add_run(task_id="busy-1", status="running", workspace_server_id=first)
    await add_run(task_id="busy-2", status="running", workspace_server_id=second)
    run = await add_run(task_id="webhook")

    assert await _dispatch(db_session, {first: {OTHER_RUN}, second: {OTHER_RUN + 1}}) == set()
    assert run.workspace_server_id is None


async def test_server_at_capacity_is_skipped(db_session, add_servers, add_run):
    """The capacity counts runs of every project, not only this one."""
    full, free = await add_servers(1, 1)
    run = await add_run(task_id="webhook")

    assert await _dispatch(db_session, {full: {OTHER_RUN}}) == {run.id}
    assert run.workspace_server_id == free


async def test_two_runs_in_one_pass_get_different_servers(db_session, add_servers, add_run):
    first, second = await add_servers(1, 1)
    runs = [await add_run(task_id=f"webhook-{n}") for n in range(3)]

    assert len(await _dispatch(db_session)) == 2
    assert sorted(run.workspace_server_id or 0 for run in runs) == [0, first, second]


async def test_capacity_counts_other_projects_started_in_the_same_pass(
    db_session, add_servers, add_run, add_second_project
):
    (shared,) = await add_servers(1)
    other_project = await add_second_project(shared)
    await add_run(task_id="webhook-1")
    await add_run(task_id="webhook-2", project_id=other_project)

    assert len(await _dispatch(db_session)) == 1


async def test_run_that_registers_during_the_pass_counts_once(
    db_session, add_servers, add_run, add_second_project
):
    (shared,) = await add_servers(2)
    other_project = await add_second_project(shared)
    first = await add_run(task_id="webhook-1")
    second = await add_run(task_id="webhook-2", project_id=other_project)

    assert await _dispatch(db_session, registers_on=shared) == {first.id, second.id}


async def test_recovered_run_still_in_redis_counts_once(
    db_session, add_servers, add_run, add_second_project
):
    """After a restart a recovered run is pending again but still listed in Redis."""
    (shared,) = await add_servers(2)
    other_project = await add_second_project(shared)
    recovered = await add_run(task_id="recovered", workspace_server_id=shared)
    other = await add_run(task_id="webhook", project_id=other_project)

    assert await _dispatch(db_session, {shared: {recovered.id}}) == {recovered.id, other.id}


@pytest.mark.parametrize("limit", [1, 2])
async def test_interrupted_runs_start_again_after_a_restart(
    db_engine, db_session, add_servers, add_run, add_second_project, limit
):
    """A run cut off by a restart must not hold the slot it needs to start again."""
    (shared,) = await add_servers(limit)
    project_ids = ["proj-1", await add_second_project(shared)][:limit]
    interrupted = [
        await add_run(
            task_id=f"cut-off-{project_id}",
            project_id=project_id,
            status="running",
            workspace_server_id=shared,
        )
        for project_id in project_ids
    ]
    members = {str(run.id) for run in interrupted}

    async def scan_iter(_pattern: str):
        yield f"server:{shared}:active_runs"

    queue = QueueService()
    queue._redis = AsyncMock()
    queue._redis.scan_iter = scan_iter
    queue._redis.smembers.side_effect = lambda _key: set(members)
    queue._redis.srem.side_effect = lambda _key, member: members.discard(member)
    engine = WorkerEngine()
    with (
        patch.object(engine, "_run_pipeline", new_callable=AsyncMock),
        patch("backend.worker.engine.queue_service", queue),
        patch(
            "backend.worker.engine.async_session",
            async_sessionmaker(db_engine, expire_on_commit=False),
        ),
    ):
        await engine._recover_interrupted_runs()
        for run in interrupted:
            await db_session.refresh(run)
            assert run.status == "pending"
        await engine._dispatch_pending(db_session)

    assert set(engine._active_runs) == {run.id for run in interrupted}


class TestRunsOfATerminal:
    """Their token allows nothing on the local server, and the servers can change meanwhile."""

    async def _dispatched(self, db_session) -> list[int]:
        engine = WorkerEngine()
        with (
            patch.object(engine, "_run_pipeline", new_callable=AsyncMock) as pipeline,
            patch.object(engine, "_has_capacity", AsyncMock(return_value=True)),
        ):
            await engine._dispatch_pending(db_session)
            await asyncio.gather(*engine._active_runs.values())
        return [call.args[0] for call in pipeline.await_args_list]

    async def test_without_a_server_it_fails_instead_of_running_locally(self, db_session, add_run):
        run = await add_run(from_terminal=True)
        other = await add_run(project_id="proj-1")
        assert await self._dispatched(db_session) == [other.id]
        assert run.status == "failed" and "local server" in run.error_message

    async def test_it_takes_only_the_server_that_is_not_local(
        self, db_session, add_run, add_servers
    ):
        first, second = await add_servers(1, 1)
        (await db_session.get(WorkspaceServer, first)).server_type = "local"
        run = await add_run(from_terminal=True)
        assert await self._dispatched(db_session) == [run.id]
        assert run.workspace_server_id == second

    async def test_a_server_that_became_local_is_refused(self, db_session, add_run, add_servers):
        [server] = await add_servers(1)
        run = await add_run(from_terminal=True, workspace_server_id=server)
        (await db_session.get(WorkspaceServer, server)).server_type = "local"
        await db_session.commit()
        assert await self._dispatched(db_session) == []
        assert run.status == "failed"

    @pytest.mark.parametrize("change", ["local", "deleted"])
    async def test_a_server_that_changes_after_the_dispatch_is_refused(
        self, db_session, add_run, add_servers, change
    ):
        [server_id] = await add_servers(1)
        run = await add_run(from_terminal=True, workspace_server_id=server_id)
        assert await get_workspace_server_id(run, db_session) == server_id
        if change == "local":
            (await db_session.get(WorkspaceServer, server_id)).server_type = "local"
        else:
            run.workspace_server_id = None  # what the foreign key does
        await db_session.commit()
        with pytest.raises(ValueError, match="terminal"):
            await get_workspace_server_id(run, db_session)
        services = MagicMock()
        with pytest.raises(ValueError, match="terminal"):
            await run_agent_step(run, db_session, services, {"params": {"prompt": "x"}})
        services.agent_resolver.resolve_agent.assert_not_called()
