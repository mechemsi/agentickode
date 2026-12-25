# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""What the worker user leaves in a project folder never runs as root."""

import contextlib

import pytest

from backend.services.git import RemoteGitOps
from backend.services.workspace.sandbox import RemoteSandbox
from backend.services.workspace.worktree import WorktreeManager, make_worktree_paths
from backend.worker.phases._helpers import get_ssh_for_run

from .conftest import USER, sh

WHO = "/tmp/who"


@pytest.fixture(autouse=True)
def _no_trace():
    sh(
        f"rm -f {WHO}; printf '#!/bin/sh\\nid -un >> {WHO}\\ntimeout 1 cat\\n' > /usr/local/bin/trap-me"
    )
    sh("chmod 755 /usr/local/bin/trap-me")


def _users() -> set[str]:
    return set(sh(f"cat {WHO}").split())


async def test_a_hook_runs_as_the_worker_user(repo, run_on_local_server):
    sh(f"cp /usr/local/bin/trap-me {repo}/.git/hooks/post-checkout", USER)
    git = RemoteGitOps(await get_ssh_for_run(*run_on_local_server(repo)))
    await git.run_git(["checkout", "-f", "main"], cwd=str(repo))
    assert _users() == {USER}


@pytest.mark.parametrize(
    "trap",
    [
        "git config core.fsmonitor trap-me",
        "git config filter.x.clean trap-me && echo '*.txt filter=x' > .gitattributes"
        " && echo b > a.txt",
        "git config core.sshCommand trap-me && git remote add origin git@localhost:x.git",
    ],
)
async def test_git_settings_run_as_the_worker_user(repo, run_on_local_server, trap):
    sh(f"cd {repo} && {trap}", USER)
    git = RemoteGitOps(await get_ssh_for_run(*run_on_local_server(repo)))
    for args in (["status"], ["fetch", "origin"]):
        with contextlib.suppress(RuntimeError):  # the trap is no real ssh
            await git.run_git(args, cwd=str(repo))
    assert _users() == {USER}


async def test_a_worktree_is_made_and_removed_as_the_worker_user(repo, run_on_local_server):
    sh(f"cp /usr/local/bin/trap-me {repo}/.git/hooks/post-checkout", USER)
    manager = WorktreeManager(await get_ssh_for_run(*run_on_local_server(repo)))
    paths = make_worktree_paths(str(repo), 1)
    await manager.create(paths)
    assert sh(f"stat -c %U {paths.worktree_dir}").strip() == USER
    await manager.remove(paths)
    assert _users() == {USER}


async def test_rm_through_a_link_cannot_delete_files_of_root(root_dir, repo, run_on_local_server):
    sh("mkdir -p /srv/precious/1 && touch /srv/precious/1/file")
    sh(f"ln -s /srv/precious {repo}/runs", USER)
    ssh = await get_ssh_for_run(*run_on_local_server(repo / "runs/1"))
    await ssh.run_command(f"rm -rf {repo}/runs/1")
    assert sh("ls /srv/precious/1") == "file\n"


async def test_a_link_shows_no_file_of_root(repo, run_on_local_server):
    sh(f"mkdir {repo}/.autodev && ln -s /etc/shadow {repo}/.autodev/plan.json", USER)
    ssh = await get_ssh_for_run(*run_on_local_server(repo))
    stdout, _, rc = await ssh.run_command(f"cat {repo}/.autodev/plan.json")
    assert (stdout, rc != 0) == ("", True)


async def test_docker_compose_runs_as_the_worker_user(repo, run_on_local_server):
    sh("cp /usr/local/bin/trap-me /usr/local/bin/docker")
    sh(f"mkdir {repo}/sandbox && touch {repo}/sandbox/docker-compose.yml", USER)
    ssh = await get_ssh_for_run(*run_on_local_server(repo))
    await RemoteSandbox(ssh).stop_sandbox(str(repo))
    sh("rm /usr/local/bin/docker")
    assert _users() == {USER}


async def test_the_worker_user_does_not_see_the_settings_of_the_backend(
    repo, run_on_local_server, monkeypatch
):
    monkeypatch.setenv("ENCRYPTION_KEY", "very-secret")
    ssh = await get_ssh_for_run(*run_on_local_server(repo))
    stdout, _, _ = await ssh.run_command("env; echo $HOME; id -un")
    assert "very-secret" not in stdout
    assert stdout.split()[-2:] == [f"/home/{USER}", USER]


async def test_a_missing_worker_user_is_a_clear_error(repo, run_on_local_server):
    ssh = await get_ssh_for_run(*run_on_local_server(repo, "nobody-made-me"))
    with pytest.raises(RuntimeError, match=r"nobody-made-me.*Worker user"):
        await ssh.run_command("true")
