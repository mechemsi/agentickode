# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Workspace server selection strategy for multi-workspace projects.

Selects the least-loaded workspace server assigned to a project.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import ProjectWorkspaceServer, TaskRun


async def rank_workspaces_for_run(project_id: str, session: AsyncSession) -> list[int]:
    """Return the ids of the project's assigned workspace servers, best choice first.

    Ordered by:
    1. Number of active (pending/running) runs ascending
    2. Priority ascending (lower = higher priority)
    """
    # Subquery: count active runs per workspace server
    active_counts = (
        select(
            TaskRun.workspace_server_id,
            func.count(TaskRun.id).label("active"),
        )
        .where(
            TaskRun.project_id == project_id,
            TaskRun.status.in_(["pending", "running"]),
            TaskRun.workspace_server_id.is_not(None),
        )
        .group_by(TaskRun.workspace_server_id)
        .subquery()
    )

    # Main query: join project's assigned servers with active counts
    stmt = (
        select(ProjectWorkspaceServer.workspace_server_id)
        .outerjoin(
            active_counts,
            ProjectWorkspaceServer.workspace_server_id == active_counts.c.workspace_server_id,
        )
        .where(ProjectWorkspaceServer.project_id == project_id)
        .order_by(
            func.coalesce(active_counts.c.active, 0).asc(),
            ProjectWorkspaceServer.priority.asc(),
        )
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def select_workspace_for_run(
    project_id: str,
    session: AsyncSession,
    *,
    exclude_server_ids: list[int] | None = None,
) -> int | None:
    """Return the best ranked workspace server for the project.

    Returns None if the project has no assigned workspace servers or
    all servers are excluded.
    """
    exclude = set(exclude_server_ids or [])
    ranked = await rank_workspaces_for_run(project_id, session)
    return next((server_id for server_id in ranked if server_id not in exclude), None)
