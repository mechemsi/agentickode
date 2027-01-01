# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Git tokens reach a server on stdin: other users there can read command lines."""

from pathlib import Path

from backend.api.servers.server_groups import _store_git_credential
from backend.services.workspace.worker_user_service import WorkerUserService
from tests.unit.shell_probe import ShellProbe

TOKEN = "tok'en $HOME"


def _assert_private(path: Path) -> None:
    assert path.stat().st_mode & 0o777 == 0o600


async def test_worker_setup_writes_the_tokens_from_stdin(tmp_path):
    probe = ShellProbe(tmp_path)
    # A "user name" that puts /home/<name> into the scratch directory.
    username = f"..{probe.home}"
    leftover = tmp_path / "leftover"
    leftover.write_text("keep")
    leftover.chmod(0o644)
    (probe.home / ".agentickode_env").symlink_to(leftover)

    info = await WorkerUserService(probe).setup(username, token_overrides={"github": TOKEN})

    assert info.error is None
    env_file, credentials = probe.home / ".agentickode_env", probe.home / ".git-credentials"
    _assert_private(env_file)
    _assert_private(credentials)
    assert leftover.read_text() == "keep"
    assert probe.run(f'. {env_file}; printf %s "$GITHUB_TOKEN"')[0] == TOKEN
    assert f"https://x-access-token:{TOKEN}@github.com" in credentials.read_text().splitlines()
    assert not [cmd for cmd in probe.commands if "tok" in cmd and "en $HOME" in cmd]


async def test_worker_setup_reports_a_file_it_could_not_write(tmp_path):
    probe = ShellProbe(tmp_path)
    (probe.home / ".git-credentials").mkdir()
    info = await WorkerUserService(probe).setup("coder", token_overrides={"github": TOKEN})
    assert info.error is not None and "Failed to set up user environment" in info.error


async def test_group_token_is_stored_from_stdin(tmp_path):
    probe = ShellProbe(tmp_path)

    _, code = await _store_git_credential(probe, "github", TOKEN, "coder")

    assert code == 0
    credentials = probe.home / ".git-credentials"
    _assert_private(credentials)
    # Once for root and once for the worker user; the stand-in gives both the same home.
    assert credentials.read_text() == f"https://oauth2:{TOKEN}@github.com\n" * 2
    assert not [cmd for cmd in probe.commands if "tok" in cmd and "en $HOME" in cmd]


async def test_a_link_put_back_in_the_meantime_is_not_followed(tmp_path):
    probe = ShellProbe(tmp_path)
    target = tmp_path / "target"
    target.write_text("keep")
    probe._tool("rm", f'#!/bin/bash\n/bin/rm "$@"\nln -s {target} "${{@: -1}}"\n')

    _, _, code = await WorkerUserService(probe)._write_private_file(
        str(probe.home), ".git-credentials", [TOKEN]
    )

    assert code != 0
    assert target.read_text() == "keep"


async def test_an_open_credential_file_is_closed_before_the_token_goes_in(tmp_path):
    probe = ShellProbe(tmp_path)
    credentials = probe.home / ".git-credentials"
    credentials.write_text("old\n")
    credentials.chmod(0o644)
    seen = tmp_path / "seen"
    # /usr/bin/stat: the probe has a stand-in for stat
    probe._tool("cat", f"#!/bin/bash\n/usr/bin/stat -c %a {credentials} >> {seen}\n/bin/cat\n")
    probe._tool("chmod", '#!/bin/bash\n/bin/chmod "$@"\n')

    _, code = await _store_git_credential(probe, "github", TOKEN, None)

    assert code == 0
    assert seen.read_text() == "600\n"
    assert credentials.read_text() == f"old\nhttps://oauth2:{TOKEN}@github.com\n"
