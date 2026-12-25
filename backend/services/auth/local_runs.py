# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Runs on the local server do part of their work as root, so a terminal starts none there."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import ProjectWorkspaceServer, WorkspaceServer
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


async def _servers_of(session: AsyncSession, project_id: str | None) -> list[int]:
    assigned = await session.execute(
        select(ProjectWorkspaceServer.workspace_server_id).where(
            ProjectWorkspaceServer.project_id == project_id
        )
    )
    return list(assigned.scalars())
