# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""The two things root still does in project folders: make one, and hand one over."""

import subprocess

import pytest

from backend.services.workspace.local_command_service import LocalCommandService
from backend.services.workspace.worker_executor import (
    WorkerUserError,
    as_worker,
    prepare_folder,
)

from .conftest import USER, sh


@pytest.fixture
def worker():
    return as_worker(LocalCommandService(), USER)


@pytest.fixture
def precious():
    sh("rm -rf /srv/precious && mkdir -p /srv/precious/sub/deep && touch /srv/precious/sub/deep/f")
    yield "/srv/precious"
    assert set(sh("find /srv/precious -printf '%u\\n'").split()) == {"root"}


def owners(path: object) -> set[str]:
    return set(sh(f"find {path} -printf '%u\\n'").split())


async def test_a_new_folder_belongs_to_the_worker_and_the_ones_above_to_root(root_dir, worker):
    await prepare_folder(worker, f"{root_dir}/team/app", create=True)
    assert owners(root_dir / "team/app") == {USER}
    assert sh(f"stat -c %U {root_dir}/team").strip() == "root"


async def test_an_old_clone_with_files_of_root_is_handed_over(repo, worker):
    sh(f"chown -R root: {repo}/.git {repo}")
    sh(f"ln -s /etc/hostname {repo}/link")
    await prepare_folder(worker, str(repo))
    assert owners(repo) == {USER}
    assert sh("stat -Lc %U /etc/hostname").strip() == "root"


async def test_a_folder_that_is_missing_is_not_made_without_create(root_dir, worker):
    with pytest.raises(WorkerUserError, match="does not exist"):
        await prepare_folder(worker, f"{root_dir}/typo")


async def test_no_folder_is_made_below_one_that_others_can_write_to(root_dir, worker):
    sh(f"mkdir -m 775 {root_dir}/open && chgrp nogroup {root_dir}/open")
    with pytest.raises(WorkerUserError, match="chown"):
        await prepare_folder(worker, f"{root_dir}/open/app", create=True)
    assert sh(f"ls {root_dir}/open") == ""


async def test_a_link_above_the_folder_is_refused(root_dir, repo, worker, precious):
    sh(f"ln -s {precious} {repo}/runs", USER)
    with pytest.raises(WorkerUserError, match="chown -Rh"):
        await prepare_folder(worker, f"{repo}/runs/sub")
    with pytest.raises(WorkerUserError):
        await prepare_folder(worker, f"{repo}/runs/new", create=True)
    assert sh(f"ls {precious}") == "sub\n"


async def test_a_mount_inside_the_folder_is_refused(repo, worker):
    sh(f"mkdir '{repo}/my data' && touch {repo}/root-file")
    if subprocess.run(["mount", "-t", "tmpfs", "t", f"{repo}/my data"]).returncode != 0:
        pytest.fail("needs a container that may mount: make test-root")
    try:
        with pytest.raises(WorkerUserError, match="mounted"):
            await prepare_folder(worker, str(repo))
        assert sh(f"stat -c %U {repo}/root-file").strip() == "root"
    finally:
        sh(f"umount '{repo}/my data'")


async def test_a_folder_that_is_a_mount_itself_is_refused(root_dir, worker, precious):
    sh(f"mkdir {root_dir}/app")
    if subprocess.run(["mount", "--bind", precious, f"{root_dir}/app"]).returncode != 0:
        pytest.fail("needs a container that may mount: make test-root")
    try:
        with pytest.raises(WorkerUserError, match="mounted"):
            await prepare_folder(worker, f"{root_dir}/app")
    finally:
        sh(f"umount {root_dir}/app")


@pytest.mark.parametrize("swapped", ["u", "u/app", "u/app/sub"])
async def test_a_swap_between_check_and_chown_gives_nothing_away(root_dir, worker, swapped):
    """The first chown finds a link to a folder of root where the worker's folder was."""
    home = root_dir / "home"
    sh(f"mkdir {home} && chown {USER}: {home}")
    sh(f"mkdir -p {home}/u/app/sub/deep", USER)
    sh(f"touch {home}/u/app/sub/deep/file")
    # Below the link every path of the worker's folder exists again, now with files of root
    sh("rm -rf /srv/precious && mkdir -p /srv/precious/{app/sub,sub,.}/deep")
    sh("touch /srv/precious/{app/sub,sub,.}/deep/file")
    sh(
        f"""cat > /usr/local/sbin/chown <<'X'
#!/bin/bash
[ -L {home}/{swapped} ] || runuser -u {USER} -- bash -c 'mv {home}/{swapped} {home}/away &&
  ln -s /srv/precious {home}/{swapped}'
exec /usr/bin/chown "$@"
X
chmod 755 /usr/local/sbin/chown"""
    )
    try:
        await prepare_folder(worker, f"{home}/u/app")
    except WorkerUserError:
        pass  # refused is fine, giving away is not
    finally:
        sh("rm /usr/local/sbin/chown")
    assert (home / swapped).is_symlink()  # else this test proved nothing
    assert owners("/srv/precious") == {"root"}
