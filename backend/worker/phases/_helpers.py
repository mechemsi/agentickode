# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Shared helpers for worker phases."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import DEFAULT_COST_RATE, MODEL_COST_RATES
from backend.models import (
    ProjectConfig,
    TaskRun,
    WorkspaceServer,
)
from backend.models.agents import AgentSettings
from backend.services.adapters.cli_adapter import CLIAdapter
from backend.services.adapters.cli_commands import AGENT_COMMANDS
from backend.services.adapters.protocol import RoleAdapter
from backend.services.encryption import decrypt_value
from backend.services.git import GitAccessService
from backend.services.git import ops as git_ops
from backend.services.workspace.agent_install_service import AgentInstallService
from backend.services.workspace.command_executor import CommandExecutor
from backend.services.workspace.worker_executor import worker_executor
from backend.services.workspace.worker_user_service import WorkerUserService
from backend.services.workspace.workspace_selector import select_workspace_for_run

logger = logging.getLogger("agentickode.phases.helpers")


async def get_project_config(task_run: TaskRun, session: AsyncSession) -> ProjectConfig | None:
    """Load the ProjectConfig row for this run's project.

    Returns ``None`` if no row exists (legacy runs / tests). Callers that
    only need a couple of fields (``local_path``, ``worker_user_override``)
    can treat ``None`` as "no override" and fall through to server defaults.
    """
    stmt = select(ProjectConfig).where(ProjectConfig.project_id == task_run.project_id)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def refuse_local_for_terminal(task_run: TaskRun, session: AsyncSession) -> None:
    """Raise when a run that a terminal started has no server left, or one that is local by now.

    The dispatch checks this too, but the server can change after it.
    """
    if not task_run.from_terminal:
        return
    found = await session.execute(
        select(WorkspaceServer.server_type).where(
            WorkspaceServer.id == task_run.workspace_server_id
        )
    )
    if found.scalar_one_or_none() in (None, "local"):
        raise ValueError("The token of a terminal does not allow runs on the local server.")


async def get_workspace_server_id(task_run: TaskRun, session: AsyncSession) -> int | None:
    """Resolve workspace_server_id for a task run.

    Priority:
    1. TaskRun.workspace_server_id (set during dispatch).
    2. The project's server with the fewest active runs, ties broken by priority.
    3. The local platform server.
    """
    await refuse_local_for_terminal(task_run, session)
    run_server_id: int | None = task_run.workspace_server_id  # type: ignore[assignment]
    if run_server_id is not None:
        return run_server_id

    server_id = await select_workspace_for_run(str(task_run.project_id), session)
    if server_id is not None:
        return server_id

    # Fallback: use the local platform server if no server is assigned
    fallback = await session.execute(
        select(WorkspaceServer.id).where(WorkspaceServer.server_type == "local").limit(1)
    )
    return fallback.scalar_one_or_none()  # type: ignore[return-value]


async def get_workspace_server(task_run: TaskRun, session: AsyncSession) -> WorkspaceServer:
    """Resolve the full WorkspaceServer model for a task run.

    Uses TaskRun.workspace_server_id when available; otherwise falls back to
    the project's least busy server (see ``get_workspace_server_id``).

    Raises ValueError if no workspace server is configured.
    """
    server_id = await get_workspace_server_id(task_run, session)
    if server_id is None:
        raise ValueError(f"No workspace server configured for project {task_run.project_id}")

    server = await session.get(WorkspaceServer, server_id)
    if server is None:
        raise ValueError(f"WorkspaceServer id={server_id} not found in database")
    return server


async def get_ssh_for_run(task_run: TaskRun, session: AsyncSession) -> CommandExecutor:
    """Create a CommandExecutor for the task run's workspace server.

    It works as the worker user, when one is set and we would be root without.
    """
    server = await get_workspace_server(task_run, session)
    project = await get_project_config(task_run, session)
    return worker_executor(server, project.worker_user_override if project else None)  # type: ignore[arg-type]


async def get_project_token(task_run: TaskRun, session: AsyncSession) -> str | None:
    """Return the best git provider token for this run.

    Resolution order:
    1. git_connections scoped to project
    2. git_connections scoped to workspace server
    3. git_connections global default
    4. Legacy ProjectConfig.git_provider_token_enc
    5. None (caller falls back to .env via GitProvider)
    """
    # Try git_connections table (project → server → global)
    try:
        from backend.repositories.git_connection_repo import GitConnectionRepository

        provider = task_run.git_provider or "github"
        conn_repo = GitConnectionRepository(session)

        ws_id = getattr(task_run, "workspace_server_id", None)
        if ws_id is None:
            ws_id = await get_workspace_server_id(task_run, session)

        token = await conn_repo.resolve_token(
            provider=provider,
            project_id=task_run.project_id,
            workspace_server_id=ws_id,
        )
        if token:
            return token
    except Exception:
        logger.debug("git_connections lookup failed (table may not exist yet)", exc_info=True)

    # Legacy: per-project encrypted token
    stmt = select(ProjectConfig.git_provider_token_enc).where(
        ProjectConfig.project_id == task_run.project_id
    )
    result = await session.execute(stmt)
    enc = result.scalar_one_or_none()
    if not enc:
        return None
    try:
        return decrypt_value(enc)
    except Exception:
        logger.warning("Failed to decrypt git_provider_token for project %s", task_run.project_id)
        return None


async def get_auth_url(
    repo_url: str,
    git_provider: str,
    ssh: CommandExecutor,
    token_override: str | None = None,
) -> tuple[str, str]:
    """Get authenticated git URL. SSH-first, HTTPS-token fallback.

    Returns (url, method) where method is "ssh" or "https".
    When *token_override* is provided it is used instead of the global token.
    """
    gas = GitAccessService(ssh)
    key_info = await gas.get_public_key()
    if key_info.has_key:
        ssh_url = git_ops.to_ssh_url(repo_url)
        if ssh_url:
            return ssh_url, "ssh"
    return git_ops.inject_git_credentials(
        repo_url, git_provider, token_override=token_override
    ), "https"


# Type alias for log callback used by phases
LogFn = Callable[[str, str], Awaitable[None]]


async def _default_log(msg: str, level: str = "info") -> None:
    logger.log(logging.INFO if level == "info" else logging.WARNING, msg)


async def ensure_agent_ready(
    adapter: RoleAdapter,
    log_fn: LogFn | None = None,
    agent_settings: AgentSettings | None = None,
) -> None:
    """Ensure a CLI agent is installed on the worker user and ready to run.

    Flow for agents with ``needs_non_root`` (all CLI agents):
    1. Ensure the worker OS user exists (config/SSH keys copied).
    2. Check if the agent is already installed for the worker user.
    3. If missing, install directly as the worker user via ``runuser``.

    Uses DB-sourced AgentSettings when provided; falls back to hardcoded defaults.
    Does nothing for non-CLI adapters (Ollama, OpenHands).
    """
    if not isinstance(adapter, CLIAdapter):
        return

    _log = log_fn or _default_log
    agent = adapter.agent_name
    ssh = adapter.ssh

    # Resolve check command and needs_non_root from DB settings.
    if agent_settings and agent_settings.check_cmd:
        check_cmd = agent_settings.check_cmd
        needs_non_root = agent_settings.needs_non_root
    elif agent in AGENT_COMMANDS:
        check_cmd = str(AGENT_COMMANDS[agent].get("check", ""))
        needs_non_root = True  # Default all CLI agents to non-root
    else:
        return

    if needs_non_root and ssh.username == "root":
        # --- Install directly on the worker user ---
        user_svc = WorkerUserService(ssh)
        username = adapter.worker_user or "coder"

        # Step 1: Ensure worker user exists with config/credentials
        await _log(f"Ensuring worker user '{username}' exists for {agent}", "info")
        info = await user_svc.setup(username)
        if not info.exists:
            raise RuntimeError(f"Failed to create worker user: {info.error}")

        # Step 2: Check if agent already installed for worker user
        if agent not in info.agents:
            await _log(
                f"Agent '{agent}' not found for worker user '{username}', installing...",
                "info",
            )
            install_svc = AgentInstallService(
                ssh, agent_settings=[agent_settings] if agent_settings else []
            )
            result = await install_svc.install_agent(agent, as_user=username)
            if not result.success:
                raise RuntimeError(f"Install of {agent} as '{username}' failed: {result.error}")
            await _log(f"Agent '{agent}' installed for worker user '{username}'", "info")

            # Verify it's now available
            info = await user_svc.check_status(username)

        if agent in info.agents:
            await _log(f"Worker user '{username}' ready with {agent}", "info")
            adapter.worker_user = username
        else:
            raise RuntimeError(
                f"{agent} still not available for worker user '{username}' "
                f"after install. Available: {info.agents}"
            )
    else:
        # Non-root SSH user or agent doesn't need non-root: install directly
        _, _, rc = await ssh.run_command(check_cmd, timeout=10)
        if rc != 0:
            await _log(f"Agent '{agent}' not found, auto-installing...", "info")
            install_svc = AgentInstallService(
                ssh, agent_settings=[agent_settings] if agent_settings else []
            )
            result = await install_svc.install_agent(agent)
            if not result.success:
                raise RuntimeError(f"Auto-install of {agent} failed: {result.error}")
            await _log(f"Agent '{agent}' installed successfully", "info")


def estimate_cost(
    agent_name: str, prompt_chars: int, response_chars: int
) -> tuple[int, int, float]:
    """Estimate tokens and cost from char counts.

    Returns (tokens_in, tokens_out, cost_usd).
    """
    tokens_in = prompt_chars // 4
    tokens_out = response_chars // 4
    base = agent_name.split("/")[0]
    rate_in, rate_out = MODEL_COST_RATES.get(base, DEFAULT_COST_RATE)
    cost = (tokens_in * rate_in + tokens_out * rate_out) / 1_000_000
    return tokens_in, tokens_out, round(cost, 6)


def get_token_usage(
    adapter: RoleAdapter,
    agent_name: str,
    prompt_chars: int,
    response_chars: int,
) -> tuple[int, int, float, str]:
    """Get token counts and cost, preferring actual API counts over estimates.

    Checks adapter.last_token_usage for actual counts from the LLM API.
    Falls back to estimate_cost() for adapters that don't track usage.

    Returns (tokens_in, tokens_out, cost_usd, source) where source is
    "api" (actual counts) or "estimated".
    """
    usage = getattr(adapter, "last_token_usage", None)
    if isinstance(usage, tuple) and len(usage) == 2:
        tokens_in, tokens_out = usage
        base = agent_name.split("/")[0]
        rate_in, rate_out = MODEL_COST_RATES.get(base, DEFAULT_COST_RATE)
        cost = (tokens_in * rate_in + tokens_out * rate_out) / 1_000_000
        return tokens_in, tokens_out, round(cost, 6), "api"

    tokens_in, tokens_out, cost = estimate_cost(agent_name, prompt_chars, response_chars)
    return tokens_in, tokens_out, cost, "estimated"


async def close_run_session(task_run: TaskRun, db_session: AsyncSession) -> None:
    """Close any agent session associated with this task run.

    Extracts session_id from coding_results (or planning_result) and calls
    close_session() on a CLIAdapter to release locks. Safe to call even
    when there is no session — it's a no-op in that case.
    """
    session_id: str | None = None
    for result_attr in ("coding_results", "planning_result", "review_result"):
        data = getattr(task_run, result_attr, None)
        if isinstance(data, dict):
            sid = data.get("session_id")
            if sid and isinstance(sid, str):
                session_id = sid
                break

    if not session_id:
        return

    try:
        ssh = await get_ssh_for_run(task_run, db_session)
        adapter = CLIAdapter(
            ssh_service=ssh,
            agent_name="claude",
            server_name="cleanup",
        )
        await adapter.close_session(session_id, task_run.workspace_path)
        logger.info("Closed agent session %s for run #%d", session_id[:8], task_run.id)
    except Exception:
        logger.debug("Session cleanup failed for run #%d (non-fatal)", task_run.id, exc_info=True)
