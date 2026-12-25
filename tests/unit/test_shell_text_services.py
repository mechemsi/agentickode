# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Services pass names, paths and messages to the shell as plain text."""

import contextlib
import json
import shlex
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.api.servers.server_groups import _store_git_credential
from backend.services.adapters._cli_task_runner import detect_changed_files
from backend.services.adapters.cli_adapter import CLIAdapter
from backend.services.adapters.cli_wrappers import apply_cli_flags
from backend.services.episode_runner import EpisodeRunner
from backend.services.git import GitAccessService
from backend.services.messaging.agent_relay import AgentRelay
from backend.services.platform_cron_executor import PlatformCronExecutor
from backend.services.session_recovery import SessionRecoveryService
from backend.services.stream_monitor import check_stall, poll_stream
from backend.services.workspace.agent_install_service import _wrap_as_user
from backend.services.workspace.local_command_service import LocalCommandService
from backend.services.workspace.project_discovery import ProjectDiscoveryService
from backend.services.workspace.readiness_checks import _detect_npm_scripts, detect_project_checks
from backend.services.workspace.readiness_service import WorkspaceReadinessService
from backend.services.workspace.ssh_service import SSHService
from backend.services.workspace.worker_user_service import WorkerUserService
from tests.unit.shell_probe import ShellProbe


@pytest.fixture()
def probe(tmp_path, monkeypatch) -> ShellProbe:
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    return ShellProbe(tmp_path)


async def _readiness(p: ShellProbe, text: str) -> None:
    await detect_project_checks(p, text)
    await _detect_npm_scripts(p, text, None)
    check = SimpleNamespace(name="n", category="c", command="true", timeout=5, fix_suggestion=None)
    await WorkspaceReadinessService(p)._run_check(check, text)


async def _discovery(p: ShellProbe, text: str) -> None:
    await ProjectDiscoveryService(p).scan_workspace(text)
    await ProjectDiscoveryService(p)._get_remote(text)


async def _stream(p: ShellProbe, text: str) -> None:
    await poll_stream(p, text)
    await check_stall(p, text)


async def _worker_user(p: ShellProbe, text: str) -> None:
    await WorkerUserService(p).setup(text)
    await WorkerUserService(p)._check_worker_agents(text)


async def _worker_tokens(p: ShellProbe, text: str) -> None:
    providers = ("github", "gitea", "gitlab", "bitbucket")
    await WorkerUserService(p).setup("coder", token_overrides=dict.fromkeys(providers, text))


async def _git_access(p: ShellProbe, text: str) -> None:
    service = GitAccessService(p)
    await service.generate_key(text, force=True)
    await service._copy_key_to_user(text)
    await service.test_provider(text, "name")


async def _group_credentials(p: ShellProbe, text: str) -> None:
    await _store_git_credential(p, "github", text, "coder")
    await _store_git_credential(p, text, "token", None)
    await _store_git_credential(p, "github", "token", text)


async def _episode(p: ShellProbe, text: str) -> None:
    for runner in (EpisodeRunner(p, text, "coder"), EpisodeRunner(p, "/w", text)):
        await runner.git_checkpoint("message")
        await runner.kill_agent()
        p.run(runner._wrap_for_user(runner._build_command(1, text, 5, "/w/p.md", False)))


async def _episode_prompt(p: ShellProbe, text: str) -> None:
    path = p.home / "prompt.md"
    content = f"{text}\nAUTODEV_EOF\ntouch {p.marker}\n"
    await EpisodeRunner(p, "/w", "coder")._write_remote_file(str(path), content)
    assert path.read_text() == content


async def _recovery(p: ShellProbe, text: str) -> None:
    service = SessionRecoveryService(p, text)
    await service.is_agent_alive(1)
    await service.check_for_orphaned_process()
    await service.kill_orphaned_process()


async def _cli_adapter(p: ShellProbe, text: str) -> None:
    for user, workspace, session in (
        ("coder", text, "sid"),
        ("coder", "/w", text),
        (None, text, text),
    ):
        adapter = CLIAdapter(p, "claude", worker_user=user)
        await adapter.run_task(workspace, "do it", session_id=session)
        with contextlib.suppress(RuntimeError):  # `cd` fails, there is no such folder
            await adapter.generate("say it", session_id=session, workspace=workspace)
        await adapter.close_session(session)
    await detect_changed_files(p, text)


async def _wrap_user(p: ShellProbe, text: str) -> None:
    p.run(_wrap_as_user("git status", text))


async def _relay(p: ShellProbe, text: str) -> None:
    session = SimpleNamespace(status="active", workspace_server_id=1, tmux_session=text)
    found = MagicMock(scalar_one_or_none=MagicMock(return_value=session))
    db = MagicMock(execute=AsyncMock(return_value=found), get=AsyncMock())
    await AgentRelay().relay_to_agent("sid", text, db)


async def _cron(p: ShellProbe, text: str) -> None:
    db = AsyncMock(execute=AsyncMock(return_value=MagicMock(scalar_one_or_none=lambda: text)))
    db.add = MagicMock()
    executor = PlatformCronExecutor(db)
    session = SimpleNamespace(
        session_id="s", tmux_name=text, agent_session_id=None, agent_name=text, last_command=text
    )
    await executor._resume_session(session)
    await executor._create_session(SimpleNamespace(id=1, name="n", agent_name=text))
    executor._resolve_session = AsyncMock(return_value=session)
    executor._auto_resume = AsyncMock(return_value=session)  # the stand-in tmux has no sessions
    await executor.execute_cron(SimpleNamespace(id=1, prompt=text, run_count=0, execution_log=[]))


async def _public_key(p: ShellProbe, text: str) -> None:
    async def run(cmd: str, **_: object) -> SimpleNamespace:
        _, stderr, code = p.run(cmd)
        return SimpleNamespace(returncode=code, stderr=stderr)

    key = p.home / "key"
    key.with_suffix(".pub").write_text(f"ssh-ed25519 AAAA {text}\n")
    (p.home / ".ssh").mkdir()
    conn = AsyncMock()
    conn.__aenter__.return_value = SimpleNamespace(run=run)
    with patch("asyncssh.connect", AsyncMock(return_value=conn)):
        await SSHService("probe", key_path=str(key)).deploy_key("pw")
    assert text.strip() in (p.home / ".ssh/authorized_keys").read_text()


async def _cli_flags(p: ShellProbe, text: str) -> None:
    p.run(apply_cli_flags("claude -p", {"--model": text, text: True, "--max-turns": 5}))
    called = json.loads(p.log.read_text())
    assert called == ["claude", "-p", "--model", text, text, "--max-turns", "5"]


CASES = [
    _readiness,
    _discovery,
    _stream,
    _worker_user,
    _worker_tokens,
    _git_access,
    _group_credentials,
    _episode,
    _episode_prompt,
    _recovery,
    _cli_adapter,
    _wrap_user,
    _relay,
    _cron,
    _public_key,
    _cli_flags,
]


@pytest.mark.parametrize("index", range(6))
@pytest.mark.parametrize("case", CASES, ids=lambda case: case.__name__.strip("_"))
async def test_text_reaches_the_shell_as_text(case, index, probe, monkeypatch):
    monkeypatch.setattr("asyncio.create_subprocess_shell", probe.subprocess_shell)
    monkeypatch.setattr(
        "backend.services.messaging.agent_relay.executor_for_server", lambda server: probe
    )
    text = probe.awkward_texts()[index]
    await case(probe, text)
    probe.assert_nothing_else_ran(text)


@pytest.mark.parametrize("index", range(6))
async def test_background_command_keeps_its_arguments(index, probe, monkeypatch):
    for name, value in probe.env.items():
        monkeypatch.setenv(name, value)
    text = probe.awkward_texts()[index]
    out = probe.home / "out"
    inner = f"printf %s {shlex.quote(text)} > {out}.part && mv {out}.part {out}"
    await LocalCommandService().fire_and_forget(f"bash -c {shlex.quote(inner)}")
    for _ in range(50):
        if out.exists():
            break
        probe.run("sleep 0.1")
    assert out.read_text() == text
    assert not probe.marker.exists(), f"the shell acted on {text!r}"


@pytest.mark.parametrize("agent", ["claude", "codex"])
@pytest.mark.parametrize("has_worker_user", [True, False])
async def test_flags_reach_the_agent_not_the_user_switch(agent, has_worker_user, probe):
    adapter = CLIAdapter(probe, agent, worker_user="coder" if has_worker_user else None)
    flags = {"--model": "a b", "--debug": ""}
    await adapter.generate("say it", cli_flags=flags)
    await adapter.run_task(str(probe.home), "do it", cli_flags=flags)
    calls = [json.loads(line) for line in probe.log.read_text().splitlines()]
    agent_calls = [call for call in calls if call[0] == agent]
    assert len(agent_calls) == 2
    for call in agent_calls:
        assert call[-3:] == ["--model", "a b", "--debug"]
