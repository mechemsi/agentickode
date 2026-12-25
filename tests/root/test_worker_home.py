# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Setting up a worker user copies keys and settings of root and never follows links of the user."""

from pathlib import Path

import pytest

from backend.config import settings
from backend.services.git.access_service import GitAccessService
from backend.services.workspace.agent_install_service import AgentInstallService
from backend.services.workspace.local_command_service import LocalCommandService
from backend.services.workspace.worker_user_service import WorkerUserService
from tests.root.conftest import USER, sh

HOME = Path("/home") / USER


async def _setup() -> None:
    info = await WorkerUserService(LocalCommandService()).setup(USER)
    assert info.exists


async def _copy_key() -> None:
    await GitAccessService(LocalCommandService())._copy_key_to_user(USER)


async def _resync() -> None:
    await AgentInstallService(LocalCommandService(), [])._resync_credentials(USER)


@pytest.fixture
def root_home(root_dir, monkeypatch):
    """Root has a key and is logged in to an agent. The user starts with an empty home folder."""
    monkeypatch.setattr(settings, "github_token", "a-token")
    sh("mv /root/.ssh /root/.ssh.before 2>/dev/null; mkdir -p /root/.ssh /root/.claude/plugins")
    sh(
        "echo key > /root/.ssh/id_rsa && chmod 600 /root/.ssh/id_rsa && echo hosts > /root/.ssh/known_hosts"
    )
    sh("echo login > /root/.claude.json && echo creds > /root/.claude/.credentials.json")
    sh("echo new > /root/.claude/settings.json && echo p > /root/.claude/plugins/list")
    sh(f"find {HOME} -mindepth 1 -delete")
    yield
    sh("rm -r /root/.ssh /root/.claude /root/.claude.json; mv /root/.ssh.before /root/.ssh || true")


def _state(folder: Path) -> str:
    """Names, owners, modes and content."""
    return sh(f"cd {folder} && find . -printf '%p %u %m\\n' | sort && cat $(find . -type f | sort)")


@pytest.mark.parametrize("copy", [_setup, _copy_key, _resync])
@pytest.mark.parametrize(
    "link",
    [".ssh", ".ssh/id_rsa", ".ssh/known_hosts", ".claude", ".claude.json", ".bashrc", ".local"],
)
async def test_a_link_leads_root_nowhere(root_home, root_dir, copy, link):
    victim = root_dir / "victim"
    victim.mkdir(mode=0o755)
    (victim / "file").write_text("of root\n")
    is_folder = link in (".ssh", ".claude", ".local")
    before = _state(victim)
    target = victim if is_folder else victim / "file"
    sh(f"mkdir -p $(dirname {link}) && ln -s {target} {link}", USER)

    await copy()

    assert _state(victim) == before


async def test_setup_copies_what_root_has_and_keeps_what_the_user_has(root_home):
    sh("mkdir .claude && echo mine > .claude/settings.json", USER)
    sh(f"mkdir {HOME}/.ssh && echo old > {HOME}/.ssh/id_rsa")  # of root, by an older version

    await _setup()
    await _setup()

    def read(name: str) -> str:
        return sh(f"cat {name}", USER).strip()

    assert read(".ssh/id_rsa") == "key"
    assert read(".ssh/known_hosts") == "hosts"
    assert read(".claude.json") == "login"
    assert read(".claude/.credentials.json") == "creds"
    assert read(".claude/plugins/list") == "p"
    assert read(".claude/settings.json") == "mine"
    assert read(".bashrc").count("agentickode_env") == 2  # one line, two names
    assert "a-token" in read(".agentickode_env")
    assert sh("git config --global user.name", USER).strip() == "agentickode"
    assert set(sh(f"find {HOME} -printf '%u\\n'").split()) == {USER}
    assert sh(f"stat -c %a {HOME}/.ssh {HOME}/.ssh/id_rsa {HOME}/.agentickode_env").split() == [
        "700",
        "600",
        "600",
    ]
