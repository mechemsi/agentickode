# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Execute platform crons — send prompts to local agent terminal sessions."""

import asyncio
import logging
import os
import shlex
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.local_sessions import LocalTerminalSession
from backend.models.platform_crons import PlatformCron
from backend.services.local_tmux import (
    start_tmux,
    tmux_command,
    tmux_exists,
    user_to_resume_as,
    wait_for_agent,
)
from backend.services.workspace.platform_user import get_platform_run_as_user

logger = logging.getLogger("agentickode.platform_cron_executor")


def _env() -> dict[str, str]:
    """Not a constant: at import the app's secrets are still in the environment."""
    return {
        **os.environ,
        "TERM": "xterm-256color",
        "PATH": f"/root/.local/bin:/root/.local/share/claude/bin:{os.environ.get('PATH', '')}",
    }


class PlatformCronExecutor:
    """Send prompts to local agent sessions when crons fire."""

    def __init__(self, db: AsyncSession):
        self._db = db

    async def execute_cron(self, cron: PlatformCron) -> str:
        """Execute a single cron. Returns result status."""
        session = await self._resolve_session(cron)
        if not session:
            return await self._record(cron, "session_not_found")

        if not await tmux_exists(str(session.tmux_name), session.run_as_user):
            session = await self._auto_resume(cron)
            if not session:
                return await self._record(cron, "session_dead")

        # Send prompt to session
        tmux_name = str(session.tmux_name)
        await wait_for_agent(tmux_name)
        send = f"tmux send-keys -t {shlex.quote(tmux_name)} -- {shlex.quote(cron.prompt)} Enter"
        proc = await asyncio.create_subprocess_shell(
            tmux_command(send, session.run_as_user),
            env=_env(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc.wait()

        if proc.returncode != 0:
            stderr = (await proc.stderr.read()).decode() if proc.stderr else ""
            logger.error("Cron %d: send failed: %s", cron.id, stderr)
            return await self._record(cron, "send_error")

        logger.info("Cron %d: sent prompt to %s", cron.id, tmux_name)
        return await self._record(cron, "success")

    async def _resolve_session(self, cron: PlatformCron) -> LocalTerminalSession | None:
        """Get the session of session_id, or find any active session for agent."""
        if cron.session_id:
            result = await self._db.execute(
                select(LocalTerminalSession).where(
                    LocalTerminalSession.session_id == cron.session_id
                )
            )
            session = result.scalar_one_or_none()
            if session:
                return session

        # Fallback: find any active session for this agent
        result = await self._db.execute(
            select(LocalTerminalSession)
            .where(
                LocalTerminalSession.agent_name == cron.agent_name,
                LocalTerminalSession.status == "active",
            )
            .order_by(LocalTerminalSession.last_activity_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def _auto_resume(self, cron: PlatformCron) -> LocalTerminalSession | None:
        """Auto-resume a closed session or create a new one."""
        # Try to resume the linked session
        if cron.session_id:
            result = await self._db.execute(
                select(LocalTerminalSession).where(
                    LocalTerminalSession.session_id == cron.session_id
                )
            )
            session = result.scalar_one_or_none()
            if session:
                return await self._resume_session(session)

        # Create a brand new session
        return await self._create_session(cron)

    async def _start(
        self, session_id: str, tmux_name: str, run_as_user: str | None, agent_cmd: str
    ) -> bool:
        """Start tmux and the agent in it, the way a terminal of the UI is started."""
        try:
            if not await start_tmux(self._db, session_id, tmux_name, run_as_user, _env()):
                return True
        except RuntimeError:
            logger.exception("Could not start %s for a cron", tmux_name)
            return False
        launch = f"tmux send-keys -t {shlex.quote(tmux_name)} {shlex.quote(agent_cmd)} Enter"
        await asyncio.create_subprocess_shell(tmux_command(launch, run_as_user), env=_env())
        return True

    async def _resume_session(self, session: LocalTerminalSession) -> LocalTerminalSession | None:
        """Re-create tmux for a closed session."""
        if session.agent_session_id and session.agent_name == "claude":
            agent_cmd = f"claude --permission-mode auto --resume {session.agent_session_id}"
        else:
            agent_cmd = session.last_command or str(session.agent_name)
        session.run_as_user = await user_to_resume_as(self._db, session)
        if not await self._start(
            str(session.session_id), str(session.tmux_name), session.run_as_user, str(agent_cmd)
        ):
            return None

        session.status = "active"
        session.closed_at = None
        session.last_activity_at = datetime.now(UTC)
        logger.info("Auto-resumed session %s for cron", session.tmux_name)
        return session

    async def _create_session(self, cron: PlatformCron) -> LocalTerminalSession | None:
        """Create a new session for a cron that has no linked session."""
        import uuid

        session_id = uuid.uuid4().hex[:12]
        tmux_name = f"lt-{cron.agent_name}-{session_id}"

        agent_cmd = (
            "claude --permission-mode auto" if cron.agent_name == "claude" else cron.agent_name
        )

        run_as_user = await get_platform_run_as_user(self._db)
        if not await self._start(session_id, tmux_name, run_as_user, agent_cmd):
            return None

        session = LocalTerminalSession(
            session_id=session_id,
            agent_name=cron.agent_name,
            tmux_name=tmux_name,
            display_name=f"[cron] {cron.name}",
            last_command=agent_cmd,
            run_as_user=run_as_user,
            status="active",
        )
        self._db.add(session)

        # Link cron to this new session
        cron.session_id = session_id
        logger.info("Created session %s for cron %d", tmux_name, cron.id)
        return session

    async def _record(self, cron: PlatformCron, result: str) -> str:
        """Record execution result."""
        now = datetime.now(UTC)
        cron.last_run_at = now
        cron.last_result = result
        cron.run_count = (cron.run_count or 0) + 1

        # Append to execution log (keep last 50)
        log = list(cron.execution_log or [])
        log.append({"at": now.isoformat(), "result": result})
        cron.execution_log = log[-50:]

        return result
