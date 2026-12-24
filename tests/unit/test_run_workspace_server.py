# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Workspace server choice for runs created without one (webhooks, pollers, schedules)."""

import pytest

from backend.models import ProjectWorkspaceServer, WorkspaceServer
from backend.worker.phases._helpers import get_workspace_server_id

pytestmark = pytest.mark.usefixtures("seed_proj1")


@pytest.fixture()
def add_servers(db_session):
    """Persist servers assigned to proj-1, in priority order, and return their ids."""

    async def _add(count: int) -> list[int]:
        servers = [
            WorkspaceServer(name=f"ws-{n}", hostname=f"host-{n}", username="root")
            for n in range(count)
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


async def test_skips_the_busy_server(db_session, add_servers, add_run):
    first, second = await add_servers(2)
    await add_run(status="running", workspace_server_id=first)
    run = await add_run()

    assert await get_workspace_server_id(run, db_session) == second


async def test_priority_breaks_a_tie_when_all_servers_are_busy(db_session, add_servers, add_run):
    first, second = await add_servers(2)
    await add_run(status="running", workspace_server_id=first)
    await add_run(status="running", workspace_server_id=second)
    run = await add_run()

    assert await get_workspace_server_id(run, db_session) == first


async def test_single_server_is_used_even_when_busy(db_session, add_servers, add_run):
    (only,) = await add_servers(1)
    await add_run(status="running", workspace_server_id=only)
    run = await add_run()

    assert await get_workspace_server_id(run, db_session) == only


async def test_server_set_on_the_run_is_kept(db_session, add_servers, add_run):
    first, _ = await add_servers(2)
    await add_run(status="running", workspace_server_id=first)
    run = await add_run(workspace_server_id=first)

    assert await get_workspace_server_id(run, db_session) == first


async def test_falls_back_to_the_local_server(db_session, add_run):
    local = WorkspaceServer(
        name="platform", hostname="localhost", username="root", server_type="local"
    )
    db_session.add(local)
    await db_session.commit()
    run = await add_run()

    assert await get_workspace_server_id(run, db_session) == local.id
