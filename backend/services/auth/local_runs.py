# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Runs on the local server do part of their work as root, so a terminal starts none there."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import ProjectWorkspaceServer, TaskRun, WorkspaceServer
from backend.services.auth.terminal_request import is_terminal_request, refuse_to_terminals


async def refuse_local_runs_to_terminals(
    session: AsyncSession, project_id: str | None, server_id: int | None = None
) -> None:
    """For a run on this server, or on any that the project may be sent to."""
    if not is_terminal_request.get():
        return
    server_ids = [server_id] if server_id is not None else await _servers_of(session, project_id)
    await refuse_local_servers_to_terminals(session, server_ids)


async def refuse_local_servers_to_terminals(session: AsyncSession, server_ids: list[int]) -> None:
    if not is_terminal_request.get():
        return
    remote = await session.execute(
        select(WorkspaceServer.id).where(
            WorkspaceServer.id.in_(server_ids), WorkspaceServer.server_type != "local"
        )
    )
    # A project without a server runs on the local one
    if not server_ids or set(server_ids) != set(remote.scalars()):
        refuse_to_terminals("runs on the local server")


async def servers_for(session: AsyncSession, run: TaskRun, servers: list[int | None]) -> list:
    """The servers a waiting run may go to. They can have changed since a terminal made it.

    Without any left the run fails: it does not wait for a local server to become another one.
    """
    if not run.from_terminal:
        return servers
    remote = await session.execute(
        select(WorkspaceServer.id).where(
            WorkspaceServer.id.in_([server for server in servers if server is not None]),
            WorkspaceServer.server_type != "local",
        )
    )
    allowed = set(remote.scalars())
    left = [server for server in servers if server in allowed]
    if not left:
        run.status = "failed"
        run.error_message = (
            "The token of a terminal made this run, or its schedule or rule, and it does not "
            "allow runs on the local server. Start it yourself, or make the schedule or rule again."
        )
        run.completed_at = datetime.now(UTC)
        await session.commit()
    return left


async def _servers_of(session: AsyncSession, project_id: str | None) -> list[int]:
    assigned = await session.execute(
        select(ProjectWorkspaceServer.workspace_server_id).where(
            ProjectWorkspaceServer.project_id == project_id
        )
    )
    return list(assigned.scalars())
