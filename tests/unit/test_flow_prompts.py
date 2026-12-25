# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Unit tests for flow prompts (ADR-009, Phase 1)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from backend.models import FlowPrompt
from backend.repositories.flow_prompt_repo import FlowPromptRepository
from backend.services.adapters.cli_adapter import CLIAdapter
from backend.worker.flow.data_sources import (
    FLOW_TYPE_SOURCES,
    fetch_flow_data,
    sources_for,
)
from backend.worker.flow.executor import _compose_prompt, execute_flow_prompt


class TestFlowPromptRepo:
    async def test_create_and_get_by_name(self, db_session):
        repo = FlowPromptRepository(db_session)
        await repo.create(FlowPrompt(name="impl", flow_type="implement", prompt="do it"))
        await db_session.commit()
        got = await repo.get_by_name("impl")
        assert got is not None and got.flow_type == "implement"

    async def test_get_by_flow_type_only_enabled(self, db_session):
        repo = FlowPromptRepository(db_session)
        await repo.create(
            FlowPrompt(name="r-off", flow_type="pr_review", prompt="x", enabled=False)
        )
        await repo.create(FlowPrompt(name="r-on", flow_type="pr_review", prompt="y", enabled=True))
        await db_session.commit()
        got = await repo.get_by_flow_type("pr_review")
        assert got is not None and got.name == "r-on"

    async def test_get_by_flow_type_missing(self, db_session):
        repo = FlowPromptRepository(db_session)
        assert await repo.get_by_flow_type("nope") is None


class TestSeed:
    async def test_seed_creates_implement_and_pr_review(self, db_session):
        from backend.seed.flow_prompts import seed_flow_prompts

        await seed_flow_prompts(db_session)
        repo = FlowPromptRepository(db_session)
        # Phase 3 default resolves the implement flow prompt by type:
        impl = await repo.get_by_flow_type("implement")
        assert impl is not None and impl.agent_mode == "task"
        pr = await repo.get_by_flow_type("pr_review")
        assert pr is not None and pr.agent_mode == "generate"

    async def test_seed_is_idempotent(self, db_session):
        from backend.seed.flow_prompts import seed_flow_prompts

        await seed_flow_prompts(db_session)
        await seed_flow_prompts(db_session)
        rows = await FlowPromptRepository(db_session).list_all()
        names = [r.name for r in rows]
        assert names.count("implement") == 1
        assert names.count("pr-review") == 1


class TestSourcesFor:
    def test_fixed_sources_per_type(self):
        flow = SimpleNamespace(flow_type="implement", extra_data_sources=None)
        assert sources_for(flow) == FLOW_TYPE_SOURCES["implement"]

    def test_extra_appended_and_deduped(self):
        flow = SimpleNamespace(
            flow_type="pr_review", extra_data_sources=["pr_diff", "repo_context"]
        )
        # pr_diff is already fixed for pr_review → not duplicated; repo_context appended
        assert sources_for(flow) == ["pr_diff", "repo_context"]

    def test_unknown_flow_type_uses_only_extras(self):
        flow = SimpleNamespace(flow_type="custom", extra_data_sources=["repo_context"])
        assert sources_for(flow) == ["repo_context"]


class TestFetchFlowData:
    async def test_gathers_known_skips_unknown(
        self, db_session, mock_services, make_task_run, seed_proj1
    ):
        run = make_task_run(title="T", description="D", repo_owner="o", repo_name="r")
        db_session.add(run)
        await db_session.commit()
        flow = SimpleNamespace(flow_type="implement", extra_data_sources=["bogus_source"])
        data = await fetch_flow_data(run, db_session, mock_services, flow)
        assert "repo_context" in data
        assert data["repo_context"]["repo"] == "o/r"
        assert "issue_body" in data
        assert "bogus_source" not in data  # unknown skipped, not fatal


class TestComposePrompt:
    def test_no_data_returns_prompt(self):
        assert _compose_prompt("hello", {}) == "hello"

    def test_appends_context_block(self):
        out = _compose_prompt("hello", {"repo_context": {"repo": "o/r"}})
        assert out.startswith("hello")
        assert "Context (fetched by AgenticKode)" in out
        assert "o/r" in out


class TestRunLevelAgent:
    @pytest.mark.parametrize(
        "meta,expected",
        [
            ({"agent_override": "codex"}, "codex"),
            ({"agent_override": ""}, "claude"),
            # Stored by versions that never read the override: must not fail the run now.
            ({"agent_override": "no-such-agent"}, "claude"),
            ({"agent_override": "claude_episodic"}, "claude"),
            ({}, "claude"),
        ],
    )
    async def test_run_agent_wins_over_the_flow_agent(
        self, db_session, mock_services, make_task_run, seed_proj1, meta, expected
    ):
        flow = FlowPrompt(
            name="impl",
            flow_type="implement",
            prompt="do it",
            agent="claude",
            agent_mode="generate",
        )
        db_session.add(flow)
        await db_session.flush()
        run = make_task_run(task_source_meta=meta, flow_prompt_id=flow.id)
        db_session.add(run)
        await db_session.commit()

        adapter = AsyncMock(provider_name="agent")
        adapter.generate.return_value = "done"
        resolve_agent = mock_services.agent_resolver.resolve_agent
        resolve_agent.return_value = SimpleNamespace(adapter=adapter, agent_settings=None)

        with (
            patch("backend.worker.flow.executor.broadcaster", AsyncMock()),
            patch("backend.worker.flow.executor._run_phase", AsyncMock()),
        ):
            await execute_flow_prompt(run, db_session, mock_services)

        assert run.status == "completed", run.error_message
        # Once for the install check, once for the agent call itself.
        assert [call.args[0] for call in resolve_agent.await_args_list] == [expected, expected]


@pytest.mark.parametrize("cleanup_error", [None, RuntimeError("server is gone")])
@pytest.mark.parametrize("exit_code", [0, 1, 127])
async def test_a_run_fails_when_its_agent_fails(
    db_session, mock_services, make_task_run, seed_proj1, exit_code, cleanup_error
):
    flow = FlowPrompt(name="impl", flow_type="implement", prompt="do it", agent_mode="task")
    db_session.add(flow)
    await db_session.flush()
    worktree = "/w/shop/.worktrees/run-1-2"
    run = make_task_run(
        flow_prompt_id=flow.id,
        workspace_path=worktree,
        workspace_result={"base_clone_path": "/w/shop"},
    )
    db_session.add(run)
    await db_session.commit()
    answer = {"exit_code": exit_code, "output": "out <b>", "stderr": "bad token ghp_made_up"}
    adapter = AsyncMock(provider_name="agent/claude")
    adapter.run_task.return_value = answer
    mock_services.agent_resolver.resolve_agent.return_value = SimpleNamespace(
        adapter=adapter, agent_settings=None
    )
    cleaned = []

    async def clean_up(task_run, session):
        cleaned.append(task_run.workspace_path)
        if cleanup_error:
            raise cleanup_error

    with (
        patch("backend.worker.flow.executor.broadcaster", AsyncMock()) as broadcaster,
        patch("backend.worker.flow.executor._run_phase", AsyncMock()) as run_phase,
        patch("backend.worker.flow.executor.clean_up", clean_up),
    ):
        await execute_flow_prompt(run, db_session, mock_services)

    assert run.coding_results["response"] == answer
    phases = [call.args[0] for call in run_phase.await_args_list]
    if exit_code == 0:
        assert run.status == "completed"
        assert "finalization" in phases
        assert not cleaned  # finalization does it
        return
    assert run.status == "failed"
    # Finalization can push and post comments
    assert "finalization" not in phases
    assert cleaned == [worktree]
    assert run.workspace_path == "/w/shop"  # a retry starts there
    # The error goes out with notifications: nothing the agent wrote is in it
    assert run.error_message == f"agent/claude failed with exit code {exit_code}"
    assert "ghp_made_up" not in str(broadcaster.mock_calls)


async def test_a_failed_review_posts_nothing(db_session, mock_services, make_task_run, seed_proj1):
    flow = FlowPrompt(
        name="review", flow_type="pr_review", prompt="review it", agent_mode="generate"
    )
    db_session.add(flow)
    await db_session.flush()
    run = make_task_run(flow_prompt_id=flow.id)
    db_session.add(run)
    await db_session.commit()
    ssh = AsyncMock(username="dev")
    ssh.run_command.side_effect = [
        ("/tmp/xyz\n", "", 0),  # write prompt file
        ("Invalid API key", "", 1),  # agent run
        ("", "", 0),  # cleanup
    ]
    mock_services.agent_resolver.resolve_agent.return_value = SimpleNamespace(
        adapter=CLIAdapter(ssh, "claude"), agent_settings=None
    )

    with (
        patch("backend.worker.flow.executor.broadcaster", AsyncMock()) as broadcaster,
        patch("backend.worker.flow.executor.ensure_agent_ready", AsyncMock()),
        patch("backend.worker.flow.executor.fetch_flow_data", AsyncMock(return_value={})),
        patch("backend.worker.flow.executor._run_phase", AsyncMock()) as run_phase,
    ):
        await execute_flow_prompt(run, db_session, mock_services)

    assert run.status == "failed"
    assert run.error_message == "agent/claude failed with exit code 1"
    assert not run.review_result
    run_phase.assert_not_awaited()  # finalization is what posts and sets the label
    assert "run_failed" in str(broadcaster.event.await_args_list[-1])
