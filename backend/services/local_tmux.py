# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Tmux sessions of local terminals, for the UI and the platform crons."""

import asyncio
import math
import shlex
import time

from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import settings
from backend.models.local_sessions import LocalTerminalSession
from backend.repositories.auth_repo import AuthRepository
from backend.services.auth.internal_token import AGENT_TOKEN_ENV
from backend.services.workspace.platform_user import get_platform_run_as_user


def tmux_command(cmd: str, run_as_user: str | None) -> str:
    """Wrap a tmux shell command to run as ``run_as_user`` via ``runuser``.

    The tmux server is per-user, so create/send/attach/kill/has-session for a
    given session must all run as the same user. No-op when ``run_as_user`` is
    falsy (runs as the backend process user, pre-existing behaviour).
    """
    if not run_as_user:
        return cmd
    return f"runuser -l {shlex.quote(run_as_user)} -c {shlex.quote(cmd)}"


# ponytail: one lock for all terminals of this process, one per session if starts get slow
_starting = asyncio.Lock()
_started_at: dict[str, float] = {}
_STARTUP_SECONDS = 3


async def wait_for_agent(tmux_name: str) -> None:
    """Until the agent takes input, also in a terminal that another request just started."""
    left = _started_at.get(tmux_name, -math.inf) + _STARTUP_SECONDS - time.monotonic()
    if left > 0:
        await asyncio.sleep(left)


async def start_tmux(
    db: AsyncSession, session_id: str, tmux_name: str, run_as_user: str | None, env: dict[str, str]
) -> bool:
    """Start tmux with a token of its own, for the agent's calls to the API and MCP server.

    tmux reads the command from stdin: arguments are visible to every user of the machine.
    Returns False when it runs already, for example because another request was faster: its
    token stays, and so does what is typed in it. Raises RuntimeError when tmux does not start.
    """
    async with _starting:
        if await tmux_exists(tmux_name, run_as_user):
            return False
        await _start_new(db, session_id, tmux_name, run_as_user, env)
        _started_at[tmux_name] = time.monotonic()
        return True


async def _start_new(
    db: AsyncSession, session_id: str, tmux_name: str, run_as_user: str | None, env: dict[str, str]
) -> None:
    tokens = AuthRepository(db)
    variable = ""
    if not settings.auth_disabled:  # else it would stay valid when the login is on again
        variable = f"-e {AGENT_TOKEN_ENV}={await tokens.create_terminal_token(session_id)}"
    new_session = f"new-session -d -s {shlex.quote(tmux_name)} {variable} -x 120 -y 40\n"
    proc = await asyncio.create_subprocess_shell(
        tmux_command("tmux start-server \\; source-file -", run_as_user),
        env=env,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate(new_session.encode())
    if proc.returncode != 0:
        await tokens.delete_terminal_token(session_id)
        raise RuntimeError(f"Failed to create tmux session: {stderr.decode()}")


async def user_to_resume_as(db: AsyncSession, session: LocalTerminalSession) -> str | None:
    """A conversation lives in the home of the user it began as. Without one, take today's user."""
    if session.agent_session_id:
        return str(session.run_as_user) if session.run_as_user else None
    return await get_platform_run_as_user(db)


async def tmux_exists(tmux_name: str, run_as_user: str | None = None) -> bool:
    """Check if a tmux session exists (on the owning user's tmux server)."""
    proc = await asyncio.create_subprocess_shell(
        tmux_command(f"tmux has-session -t {shlex.quote(tmux_name)} 2>/dev/null", run_as_user),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    await proc.wait()
    return proc.returncode == 0
