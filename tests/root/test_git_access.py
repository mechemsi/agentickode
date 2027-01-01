# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Runs clone, fetch and push as the worker user, against real git servers over SSH and HTTPS."""

import socket
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.services.workspace.local_command_service import LocalCommandService
from backend.services.workspace.worker_user_service import WorkerUserService
from backend.worker.phases import _helpers, finalization, workspace_setup

from .conftest import USER, sh

URL = "https://githost/app.git"
TOKEN = "secret-token"


def _wait_for(port: int) -> None:
    for _ in range(50):
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.1)
    raise AssertionError(f"nothing listens on port {port}")


@pytest.fixture(scope="module")
def _servers():
    """``githost`` serves the same repository over both. SSH knows only root's key."""
    sh("echo 127.0.0.1 githost >> /etc/hosts")
    sh("useradd -m -s /bin/bash -p '*' git && mkdir -p /run/sshd -m 755 /home/git/.ssh ~/.ssh")
    sh("ssh-keygen -q -t ed25519 -N '' -f ~/.ssh/id_ed25519")
    sh("cp ~/.ssh/id_ed25519.pub /home/git/.ssh/authorized_keys && chown -R git: /home/git")
    sh("ssh-keygen -A")
    sshd = subprocess.Popen(["/usr/sbin/sshd", "-D", "-o", "UsePAM=no"])
    sh(
        "openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=githost"
        " -addext subjectAltName=DNS:githost -keyout /root/key.pem -out /etc/githost.pem"
    )
    sh("git config --system http.sslCAInfo /etc/githost.pem")
    script = str(Path(__file__).with_name("https_git_server.py"))
    https = subprocess.Popen(
        [sys.executable, script, "/home/git", "/etc/githost.pem", "/root/key.pem", TOKEN]
    )
    _wait_for(22)
    _wait_for(443)
    sh("ssh-keyscan githost > ~/.ssh/known_hosts")
    yield
    sshd.kill()
    https.kill()


@pytest.fixture
def origin(_servers, repo):
    """The repository on the server with one commit, and no trace of a clone or a key."""
    sh(f"rm -rf /home/git/app.git /home/{USER}/.ssh")
    sh(f"cp -r {repo}/.git /home/git/app.git && chown -R git: /home/git/app.git")
    sh("cd app.git && git config core.bare true && git config http.receivepack true", "git")
    sh(f"rm -rf {repo}")
    return repo


@pytest.fixture
def project_run(origin, make_task_run, monkeypatch):
    """Returns ``setup, push`` of a run on the local server, with the token of the project."""

    async def make(token: str | None):
        server = SimpleNamespace(
            id=1, server_type="local", worker_user=USER, workspace_root="/srv/ws"
        )
        for module in (_helpers, workspace_setup):
            monkeypatch.setattr(module, "get_workspace_server", AsyncMock(return_value=server))
            monkeypatch.setattr(module, "get_project_config", AsyncMock(return_value=None))
        for module in (finalization, workspace_setup):
            monkeypatch.setattr(module, "get_project_token", AsyncMock(return_value=token))
            monkeypatch.setattr(module, "broadcaster", MagicMock(log=AsyncMock()))
        monkeypatch.setattr(finalization, "get_repo_https_url", lambda *_: URL)
        monkeypatch.setattr(workspace_setup, "_validate_readiness", AsyncMock())
        run = make_task_run(
            workspace_path="app",
            git_provider="github",
            default_branch="main",
            workspace_config={"workspace_type": "existing", "repos": [{"url": URL}]},
        )
        session = AsyncMock()

        async def push() -> None:
            sh(f"cd {origin} && git checkout -qb fix && echo b > b && git add b", USER)
            sh(f"cd {origin} && git commit -qm two", USER)
            await finalization._push_to_pr_branch(run, "fix", session)

        return lambda: workspace_setup.run(run, session, MagicMock()), push

    return make


def _on_server() -> str:
    return sh("git -C /home/git/app.git log --format=%s fix", "git")


def _owners(path: Path) -> set[str]:
    return set(sh(f"find {path} -printf '%u\\n'").split())


async def test_ssh_with_the_key_that_the_server_setup_copies(origin, project_run):
    await WorkerUserService(LocalCommandService()).setup(USER)
    setup, push = await project_run(None)
    await setup()
    await push()
    assert "git@githost" in sh(f"git -C {origin} remote get-url origin", USER)
    assert _on_server() == "two\none\n"
    assert _owners(origin) == {USER}


async def test_https_with_the_token_of_the_project(origin, project_run):
    setup, push = await project_run(TOKEN)
    await setup()
    await push()
    assert _on_server() == "two\none\n"
    assert _owners(origin) == {USER}


async def test_a_clone_that_root_made_before_the_upgrade_goes_on(origin, project_run):
    sh(f"git clone -q git@githost:app.git {origin}")
    assert _owners(origin) == {"root"}
    await WorkerUserService(LocalCommandService()).setup(USER)
    setup, push = await project_run(None)
    await setup()
    await push()
    assert _on_server() == "two\none\n"
    assert _owners(origin) == {USER}


async def test_without_key_and_token_it_stops_and_says_what_to_do(origin, project_run):
    setup, _ = await project_run(None)
    with pytest.raises(RuntimeError, match=r"(?s)as the user 'wuser'.*Enter a token.*sync"):
        await setup()
    assert not (origin / ".git").exists()  # root's key would have opened it


async def test_a_push_that_only_the_key_of_root_opens_stops_too(origin, project_run):
    sh(f"git clone -q git@githost:app.git {origin}")
    sh("mkdir -m 700 ~/.ssh && ssh-keygen -q -t ed25519 -N '' -f ~/.ssh/id_ed25519", USER)
    sh("ssh-keyscan githost > ~/.ssh/known_hosts 2>/dev/null", USER)
    setup, _ = await project_run(None)
    with pytest.raises(RuntimeError, match=r"(?s)Permission denied.*as the user 'wuser'"):
        await setup()
