# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Flow-prompt executor (ADR-009).

The run path: workspace setup (task-mode only) -> fetch the flow's data -> a
SINGLE agent call -> finalization. The agent's response is the run outcome,
stored on ``task_runs.coding_results``.

This is the only execution path: ``pipeline.execute_pipeline`` resolves the run's
flow prompt (``pr_review`` for review runs, ``implement`` otherwise) and delegates
here.
"""

from __future__ import annotations

import contextlib
import json
import logging
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import FlowPrompt, TaskRun
from backend.repositories.flow_prompt_repo import FlowPromptRepository
from backend.services.agent_resolver import can_run_agent
from backend.services.container import ServiceContainer
from backend.worker.broadcaster import broadcaster
from backend.worker.flow.data_sources import fetch_flow_data
from backend.worker.phases._helpers import (
    close_run_session,
    ensure_agent_ready,
    get_workspace_server_id,
    refuse_local_for_terminal,
)
from backend.worker.phases.finalization import clean_up
from backend.worker.steps.agent_step import run_agent_step

logger = logging.getLogger("agentickode.flow.executor")


def _compose_prompt(prompt: str, data: dict[str, Any]) -> str:
    """Append the fetched data as a context block the agent can read."""
    if not data:
        return prompt
    block = json.dumps(data, indent=2, default=str)
    return f"{prompt}\n\n## Context (fetched by AgenticKode)\n```json\n{block}\n```"


async def _run_phase(name: str, run: TaskRun, session: AsyncSession, services: ServiceContainer):
    """Run a builtin phase module (workspace_setup / init / finalization)."""
    from backend.worker.pipeline import _get_phase_module

    module = _get_phase_module(name)
    if module is None:
        logger.warning("Flow executor: phase module %r not found — skipping", name)
        return
    run.current_phase = name
    await broadcaster.event(run.id, "phase_changed", {"phase": name})
    await module.run(run, session, services, None)


async def _agent_for_run(run: TaskRun, flow: FlowPrompt, session: AsyncSession) -> str | None:
    """The agent picked for this run (New Run form), else the flow's own agent.

    Older versions stored any override and ignored it, so a queued or retried run may
    hold one that cannot run this flow: say so in the run log and use the flow's agent.
    """
    flow_agent: str | None = flow.agent  # type: ignore[assignment]
    override = (run.task_source_meta or {}).get("agent_override")
    if not override:
        return flow_agent
    if await can_run_agent(override, str(flow.agent_mode), session):
        return override
    await broadcaster.log(
        run.id,
        f"Agent {override!r} cannot run a flow in {flow.agent_mode!r} mode, using the flow's agent",
        level="warning",
        phase="agent",
    )
    return flow_agent


async def _raise_if_agent_failed(
    run: TaskRun, result: dict[str, Any], session: AsyncSession
) -> None:
    """Without this a run whose agent could not even start would end as completed."""
    response = result.get("response")
    if not isinstance(response, dict) or not response.get("exit_code"):
        return
    try:
        await clean_up(run, session)
    except Exception:
        logger.warning("Run #%s: cleanup after the failed agent failed", run.id, exc_info=True)
    # Its worktree is gone: a retry would clone the repository into that path and leave it there
    base = (run.workspace_result or {}).get("base_clone_path")
    run.workspace_path = base or run.workspace_path
    # Goes out with notifications, so without the words of the agent. They are in coding_results.
    raise RuntimeError(f"{result['agent']} failed with exit code {response['exit_code']}")


async def execute_flow_prompt(
    run: TaskRun, session: AsyncSession, services: ServiceContainer
) -> None:
    """Execute a run via its bound flow prompt (single agent call)."""
    flow = await FlowPromptRepository(session).get_by_id(run.flow_prompt_id)
    if flow is None:
        run.status = "failed"
        run.error_message = f"flow_prompt_id={run.flow_prompt_id} not found"
        run.completed_at = datetime.now(UTC)
        await session.commit()
        await broadcaster.event(
            run.id, "run_failed", {"run_id": run.id, "error": run.error_message}
        )
        return

    run.status = "running"
    run.started_at = run.started_at or datetime.now(UTC)
    # Resolve a workspace server (the agent CLI needs one to run on) — mirrors the
    # legacy phases, which use get_workspace_server_id rather than the raw column.
    # Falls back to the project's assigned server (e.g. the local platform server).
    if not run.workspace_server_id:
        run.workspace_server_id = await get_workspace_server_id(run, session)
    await session.commit()
    await broadcaster.event(
        run.id,
        "run_started",
        {"status": "running", "title": run.title, "project_id": run.project_id, "flow": flow.name},
    )

    try:
        # Task-mode flows need a checked-out workspace; generate-mode (e.g. PR
        # review on a fetched diff) skips setup entirely.
        if flow.agent_mode == "task":
            await _run_phase("workspace_setup", run, session, services)
            await _run_phase("init", run, session, services)

        data = await fetch_flow_data(run, session, services, flow)
        prompt = _compose_prompt(flow.prompt, data)

        run.current_phase = "agent"
        await broadcaster.event(run.id, "phase_changed", {"phase": "agent"})
        await broadcaster.log(run.id, f"Running flow prompt: {flow.name}", phase="agent")

        agent_name = await _agent_for_run(run, flow, session)

        # Ensure the CLI agent is installed for the run-as (worker) user before
        # invoking it — parity with the legacy coding/reviewing phases. No-op for
        # root / non-CLI adapters; installs into the worker user's home otherwise.
        await refuse_local_for_terminal(run, session)
        resolved = await services.agent_resolver.resolve_agent(
            agent_name, session, run.workspace_server_id, project_id=run.project_id
        )

        async def _agent_log(msg: str, level: str = "info") -> None:
            await broadcaster.log(run.id, msg, level=level, phase="agent")

        await ensure_agent_ready(
            resolved.adapter, log_fn=_agent_log, agent_settings=resolved.agent_settings
        )

        result = await run_agent_step(
            run,
            session,
            services,
            {"agent": agent_name, "params": {"prompt": prompt, "mode": flow.agent_mode}},
        )
        run.coding_results = {
            "flow_prompt": flow.name,
            "agent": result.get("agent"),
            "mode": result.get("mode"),
            "response": result.get("response"),
        }
        # PR-review flows: surface the response as review_result so finalization
        # posts it as a PR comment + flips the label (parity with the template path).
        if flow.flow_type == "pr_review":
            resp = result.get("response")
            review_text = resp if isinstance(resp, str) else json.dumps(resp, default=str)
            run.review_result = {
                "summary": review_text,
                "approved": False,
                "issues": [],
                "suggestions": [],
            }
        await session.commit()
        await _raise_if_agent_failed(run, result, session)

        await _run_phase("finalization", run, session, services)

        run.status = "completed"
        run.completed_at = datetime.now(UTC)
        await session.commit()
        await broadcaster.log(run.id, "Flow complete", phase="finalization")
        await broadcaster.event(
            run.id,
            "run_completed",
            {"status": "completed", "run_id": run.id, "title": run.title},
        )
    except Exception as e:
        logger.exception("Flow run #%s failed", run.id)
        run.status = "failed"
        run.error_message = str(e)
        run.completed_at = datetime.now(UTC)
        await session.commit()
        await broadcaster.event(
            run.id, "run_failed", {"run_id": run.id, "error": str(e), "title": run.title}
        )
        with contextlib.suppress(Exception):
            await close_run_session(run, session)
