# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Endpoints and workers quote the values they put into commands."""

import json
import shlex
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import WebSocketDisconnect

from backend.api import agent_control, agent_query, local_terminals, projects, ws
from backend.api.servers import server_groups
from backend.services.git import RemoteGitOps
from backend.services.git.repo_info import get_default_branch_via_ssh
from backend.services.rules_engine import AutomationEvent, RulesEngine
from backend.services.workspace.local_command_service import LocalCommandService
from backend.services.workspace.ssh_service import SSHService
from backend.worker.engine import WorkerEngine
from tests.shell_words import TEXT, RecordingExecutor, assert_text_is_quoted


@pytest.fixture()
def executor(monkeypatch) -> RecordingExecutor:
    executor = RecordingExecutor()
    monkeypatch.setattr("asyncio.create_subprocess_shell", executor.subprocess_shell)
    return executor


def _session(**results):
    """A database session whose ``get`` and ``execute`` return fixed rows."""
    found = MagicMock()
    found.scalar_one_or_none.return_value = results.get("row")
    found.scalars.return_value.all.return_value = results.get("rows", [])
    session = MagicMock(commit=AsyncMock(), delete=AsyncMock(), refresh=AsyncMock())
    session.get = AsyncMock(return_value=results.get("run"))
    session.execute = AsyncMock(return_value=found)
    return session


def _factory(session):
    @asynccontextmanager
    async def open_session():
        yield session

    return open_session


async def test_connection_test_refuses_text_that_is_not_a_url(executor, monkeypatch):
    repo = MagicMock(get_by_id=AsyncMock(return_value=SimpleNamespace(id=1, worker_user=None)))
    monkeypatch.setattr(projects, "WorkspaceServerRepository", lambda db: repo)
    monkeypatch.setattr(
        "backend.services.workspace.worker_executor.executor_for_server", lambda server: executor
    )

    async def answer(url: str):
        body = SimpleNamespace(workspace_server_id=1, git_url=url)
        return await projects.test_connection_endpoint(body, MagicMock())

    refused = await answer(f"https://host/{TEXT}")
    assert refused.success is False
    assert "git URL" in refused.error
    assert executor.commands == []

    url = "https://host/o/r?a=1&b=$(c)"
    assert (await answer(url)).success is True
    assert executor.commands == [f"git ls-remote -- {shlex.quote(url)} HEAD"]


async def test_default_branch_refuses_text_that_is_not_a_url(executor):
    with pytest.raises(ValueError, match="git URL"):
        await get_default_branch_via_ssh(executor, f"git@host:{TEXT}/r.git")
    assert executor.commands == []


async def test_workspace_readiness_quotes_the_path(executor, monkeypatch):
    server = SimpleNamespace(id=1, name="s", worker_user=None, workspace_root="/w")
    project = SimpleNamespace(
        workspace_servers=[SimpleNamespace(workspace_server_id=1)],
        workspace_path=TEXT,
        repo_name="r",
        worker_user_override=None,
    )
    for name, row in (("WorkspaceServerRepository", server), ("ProjectConfigRepository", project)):
        repo = MagicMock(get_by_id=AsyncMock(return_value=row))
        monkeypatch.setattr(projects, name, lambda db, repo=repo: repo)
    monkeypatch.setattr(
        "backend.services.workspace.worker_executor.executor_for_server", lambda server: executor
    )
    await projects.check_workspace_readiness("p", MagicMock())
    executor.assert_all_quoted()


async def test_messages_to_a_run_are_quoted(executor, monkeypatch):
    run = SimpleNamespace(status="running", workspace_path=TEXT)
    monkeypatch.setattr(agent_control, "async_session", _factory(_session(run=run)))
    monkeypatch.setattr(agent_control, "get_ssh_for_run", AsyncMock(return_value=executor))
    await agent_control.send_agent_message(1, agent_control.AgentMessage(message=TEXT))
    await agent_control.pause_agent(1)
    executor.assert_all_quoted()
    assert TEXT in shlex.split(executor.commands[0])


async def test_agent_query_quotes_session_and_user(executor, monkeypatch):
    monkeypatch.setattr(agent_query, "async_session", _factory(_session(run=SimpleNamespace())))
    monkeypatch.setattr(agent_query, "_get_session_id", AsyncMock(return_value=TEXT))
    context = AsyncMock(return_value=(executor, TEXT))
    monkeypatch.setattr(agent_query, "_get_ssh_context", context)
    await agent_query.query_run_agent(1, agent_query.QueryRequest(question=TEXT))
    executor.assert_all_quoted()


async def test_local_terminals_quote_stored_names(executor, monkeypatch):
    row = MagicMock(
        tmux_name=TEXT, agent_name=TEXT, last_command=TEXT, agent_session_id=None, run_as_user=None
    )
    monkeypatch.setattr(local_terminals, "tmux_exists", AsyncMock(return_value=False))
    monkeypatch.setattr(local_terminals.broadcaster, "office_event", AsyncMock())
    monkeypatch.setattr(local_terminals, "user_to_resume_as", AsyncMock(return_value=None))
    await local_terminals.resume_local_session("s", _session(row=row))
    await local_terminals.close_local_session("s", _session(row=row))
    executor.assert_all_quoted()


async def test_local_terminal_lookup_quotes_the_name(executor):
    await local_terminals.tmux_exists(TEXT)
    executor.assert_all_quoted()


@pytest.mark.parametrize("tmux_is_running", [True, False])
async def test_terminal_socket_quotes_the_name(executor, monkeypatch, tmux_is_running):
    async def subprocess_shell(cmd: str, **options):
        proc = await executor.subprocess_shell(cmd, **options)
        proc.returncode = 0 if tmux_is_running or "has-session" not in cmd else 1
        return proc

    monkeypatch.setattr("asyncio.create_subprocess_shell", subprocess_shell)
    resize = json.dumps({"type": "resize", "cols": f"1 {TEXT}", "rows": 40})
    small = json.dumps({"type": "resize", "cols": 90, "rows": 30})
    socket = AsyncMock()
    socket.receive_text.side_effect = [small, resize, WebSocketDisconnect()]
    await ws._attach_to_tmux(socket, TEXT, TEXT, cleanup_on_close=True)
    assert any("resize-window" in cmd for cmd in executor.commands)
    assert any("kill-session" in cmd for cmd in executor.commands)
    executor.assert_all_quoted()


async def test_a_terminal_socket_ends_its_session_as_the_same_user(executor):
    socket = AsyncMock()
    small = json.dumps({"type": "resize", "cols": 90, "rows": 30})
    socket.receive_text.side_effect = [small, WebSocketDisconnect()]
    await ws._attach_to_tmux(socket, "t", "claude", cleanup_on_close=True, run_as_user="coder")
    assert any("kill-session" in cmd for cmd in executor.commands)
    assert all(cmd.startswith("runuser -l coder -c ") for cmd in executor.commands)


async def test_terminal_socket_refuses_an_unknown_kind_of_agent_name(monkeypatch):
    attach = AsyncMock()
    monkeypatch.setattr(ws, "_attach_to_tmux", attach)
    monkeypatch.setattr(ws, "async_session", _factory(_session()))
    socket = AsyncMock()
    await ws.ws_local_terminal(socket, TEXT)
    attach.assert_not_awaited()
    socket.close.assert_awaited_once()


async def test_server_terminals_quote_path_session_and_user(monkeypatch):
    conn = MagicMock(create_process=AsyncMock(side_effect=RuntimeError("stop")))
    server = SimpleNamespace(worker_user=TEXT, workspace_root="/w", server_type="remote")
    monkeypatch.setattr(
        ws.SSHService,
        "for_server",
        lambda s: SimpleNamespace(_connect=AsyncMock(return_value=conn)),
    )
    for results in ({"session_id": TEXT}, {}):
        run = SimpleNamespace(
            task_source_meta={},
            workspace_server_id=1,
            workspace_path=f"/w/{TEXT}",
            coding_results=results,
        )
        monkeypatch.setattr(ws, "async_session", _factory(_session(run=run, row=server)))
        await ws.ws_run_terminal(AsyncMock(), 1)
    await ws.ws_terminal(AsyncMock(), 1, user="worker")
    assert conn.create_process.await_count == 3
    for call in conn.create_process.await_args_list:
        assert_text_is_quoted(call.args[0])


async def test_rule_action_quotes_the_target(executor):
    rule = SimpleNamespace(id=1, action_config={"tmux_name": TEXT, "message": TEXT})
    event = AutomationEvent(event_type="run_failed", source="test")
    session = _session()
    session.execute.return_value.scalars.return_value.first.return_value = TEXT
    await RulesEngine()._action_send_to_session(rule, event, session)
    executor.assert_all_quoted()


async def test_session_check_quotes_the_user(executor, monkeypatch):
    row = SimpleNamespace(
        workspace_server_id=1, user_context=TEXT, tmux_session="t", session_id="s", status="active"
    )
    monkeypatch.setattr("backend.worker.engine.executor_for_server", lambda server: executor)
    session = _session(rows=[row], run=SimpleNamespace())
    await WorkerEngine._check_sessions(MagicMock(), session)
    executor.assert_all_quoted()


async def test_deployed_key_and_user_are_quoted(executor, monkeypatch):
    servers = [SimpleNamespace(id=i, name=f"s{i}", worker_user=TEXT) for i in (1, 2)]
    group = SimpleNamespace(servers=servers)
    repo = MagicMock(get_by_id_with_servers=AsyncMock(return_value=group))
    monkeypatch.setattr(server_groups, "ServerGroupRepository", lambda db: repo)
    monkeypatch.setattr(server_groups, "executor_for_server", lambda server: executor)
    key = AsyncMock(return_value=SimpleNamespace(public_key=f"ssh-ed25519 AAAA {TEXT}"))
    monkeypatch.setattr(server_groups.GitAccessService, "generate_key", key)
    await server_groups.deploy_group_ssh_key(1, MagicMock())
    executor.assert_all_quoted()
    assert len(executor.commands) == 2


async def test_background_command_is_passed_on_as_one_value(executor, monkeypatch):
    command = f"runuser -u coder -- bash -c {shlex.quote('echo ' + shlex.quote(TEXT))}"
    conn = MagicMock(run=AsyncMock())
    remote = SSHService("h")
    monkeypatch.setattr(remote, "_connect_with_retry", AsyncMock(return_value=conn))
    await remote.fire_and_forget(command)
    await LocalCommandService().fire_and_forget(command)
    for built in (conn.run.await_args.args[0], executor.commands[0]):
        assert_text_is_quoted(built)
        assert len(shlex.split(built)) == 3


async def test_clone_marks_the_end_of_options(executor):
    await RemoteGitOps(executor).clone("https://host/o/r.git", "/w/r", branch="main")
    assert "git clone --branch main -- https://host/o/r.git /w/r" in executor.commands[-1]


async def test_branch_that_looks_like_an_option_is_refused(executor):
    git = RemoteGitOps(executor)
    with pytest.raises(ValueError, match="branch"):
        await git.clone("https://host/o/r.git", "/w/r", branch="--config=x")
    with pytest.raises(ValueError, match="branch"):
        await git.pull("/w/r", branch="--config=x")
    assert executor.commands == []
