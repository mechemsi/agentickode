# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Services quote names, paths and messages in the commands they build."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.api.servers.server_groups import _store_git_credential
from backend.services.adapters._cli_task_runner import detect_changed_files
from backend.services.adapters.cli_adapter import CLIAdapter
from backend.services.episode_runner import EpisodeRunner
from backend.services.git import GitAccessService
from backend.services.messaging.agent_relay import AgentRelay
from backend.services.platform_cron_executor import PlatformCronExecutor
from backend.services.session_recovery import SessionRecoveryService
from backend.services.stream_monitor import check_stall, poll_stream
from backend.services.workspace._setup_steps import _install_user_deps, _step_create_workspace_dir
from backend.services.workspace.agent_install_service import AgentInstallService, _wrap_as_user
from backend.services.workspace.project_discovery import ProjectDiscoveryService
from backend.services.workspace.readiness_checks import _detect_npm_scripts, detect_project_checks
from backend.services.workspace.readiness_service import WorkspaceReadinessService
from backend.services.workspace.worker_user_service import WorkerUserService
from tests.shell_words import TEXT, RecordingExecutor, assert_text_is_quoted


async def _readiness(ex: RecordingExecutor) -> None:
    await detect_project_checks(ex, TEXT)
    await _detect_npm_scripts(ex, TEXT, None)
    check = SimpleNamespace(name="n", category="c", command="true", timeout=5, fix_suggestion=None)
    await WorkspaceReadinessService(ex)._run_check(check, TEXT)


async def _discovery(ex: RecordingExecutor) -> None:
    await ProjectDiscoveryService(ex).scan_workspace(TEXT)
    await ProjectDiscoveryService(ex)._get_remote(TEXT)


async def _stream(ex: RecordingExecutor) -> None:
    await poll_stream(ex, TEXT)
    await check_stall(ex, TEXT)


async def _worker_user(ex: RecordingExecutor) -> None:
    await WorkerUserService(ex).setup(TEXT)


async def _user_deps(ex: RecordingExecutor) -> None:
    await _install_user_deps(ex, TEXT)
    await AgentInstallService(ex, [])._resync_credentials(TEXT)
    ex.commands.append(_wrap_as_user("true", TEXT))


async def _git_access(ex: RecordingExecutor) -> None:
    service = GitAccessService(ex)
    await service.generate_key(TEXT, force=True)
    await service._copy_key_to_user(TEXT)
    await service.test_provider(TEXT, "name")


async def _group_credentials(ex: RecordingExecutor) -> None:
    await _store_git_credential(ex, "github", "token", TEXT)


async def _episode(ex: RecordingExecutor) -> None:
    for runner in (EpisodeRunner(ex, TEXT, "coder"), EpisodeRunner(ex, "/w", TEXT)):
        await runner.git_checkpoint("message")
        await runner.kill_agent()
        built = runner._build_command(1, TEXT, 5, "/w/p.md", False)
        ex.commands.append(runner._wrap_for_user(built))


async def _recovery(ex: RecordingExecutor) -> None:
    service = SessionRecoveryService(ex, TEXT)
    await service.is_agent_alive(1)
    await service.check_for_orphaned_process()
    await service.kill_orphaned_process()


async def _cli_adapter(ex: RecordingExecutor) -> None:
    ex._stdout = "/tmp/prompt"
    for user, workspace, session in (
        ("coder", TEXT, "sid"),
        ("coder", "/w", TEXT),
        (None, TEXT, TEXT),
    ):
        adapter = CLIAdapter(ex, "claude", worker_user=user)
        await adapter.run_task(workspace, "do it", session_id=session)
        await adapter.generate("say it", session_id=session, workspace=workspace)
        await adapter.close_session(session)
    await detect_changed_files(ex, TEXT)


async def _relay(ex: RecordingExecutor) -> None:
    session = SimpleNamespace(status="active", workspace_server_id=1, tmux_session=TEXT)
    found = MagicMock(scalar_one_or_none=MagicMock(return_value=session))
    db = MagicMock(execute=AsyncMock(return_value=found), get=AsyncMock())
    await AgentRelay().relay_to_agent("sid", TEXT, db)


async def _cron(ex: RecordingExecutor) -> None:
    db = AsyncMock(execute=AsyncMock(return_value=MagicMock(scalar_one_or_none=lambda: TEXT)))
    db.add = MagicMock()
    executor = PlatformCronExecutor(db)
    session = SimpleNamespace(
        session_id="s", tmux_name=TEXT, agent_session_id=None, agent_name=TEXT, last_command=TEXT
    )
    await executor._resume_session(session)
    await executor._create_session(SimpleNamespace(id=1, name="n", agent_name=TEXT))
    executor._resolve_session = AsyncMock(return_value=session)
    await executor.execute_cron(SimpleNamespace(id=1, prompt=TEXT, run_count=0, execution_log=[]))


CASES = [
    _readiness,
    _discovery,
    _stream,
    _worker_user,
    _user_deps,
    _git_access,
    _group_credentials,
    _episode,
    _recovery,
    _cli_adapter,
    _relay,
    _cron,
]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.__name__.strip("_"))
async def test_values_are_quoted(case, monkeypatch):
    executor = RecordingExecutor()
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    monkeypatch.setattr("asyncio.create_subprocess_shell", executor.subprocess_shell)
    monkeypatch.setattr(
        "backend.services.messaging.agent_relay.executor_for_server", lambda server: executor
    )
    await case(executor)
    executor.assert_all_quoted()


async def test_workspace_dir_step_quotes_the_path(monkeypatch):
    executor = RecordingExecutor()
    executor.run_command = AsyncMock(side_effect=[("", "", 1), ("", "", 0)])
    monkeypatch.setattr(
        "backend.services.workspace._setup_steps.WorkspaceServerRepository",
        lambda session: MagicMock(update=AsyncMock()),
    )
    server = SimpleNamespace(worker_user=TEXT, workspace_root=TEXT, hostname="h")
    await _step_create_workspace_dir(server, executor, MagicMock(), None)
    assert executor.run_command.await_count == 2
    for call in executor.run_command.await_args_list:
        assert_text_is_quoted(call.args[0])


async def test_prompt_file_text_cannot_end_the_write_command():
    """The prompt holds text from issues, so no line in it may close the command."""
    executor = RecordingExecutor()
    content = f"{TEXT}\nAUTODEV_EOF\nnext line\n"
    await EpisodeRunner(executor, "/w", "coder")._write_remote_file("/w/p.md", content)
    assert "<<" not in executor.commands[0]
    assert_text_is_quoted(executor.commands[0])
