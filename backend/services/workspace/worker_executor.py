# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Runs everything in a project folder as the worker user instead of root.

The worker user can write there, and git alone has many ways to run what is written: hooks,
filters, ``core.fsmonitor``, ``core.sshCommand``. As root, each of them would make the worker
user root.
"""

from __future__ import annotations

import posixpath
import shlex
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING

from backend.services.workspace.command_executor import CommandExecutor, executor_for_server
from backend.services.workspace.local_command_service import LocalCommandService
from backend.services.workspace.ssh_service import SSHTestResult
from backend.services.workspace.usernames import validate_username

if TYPE_CHECKING:
    from backend.models import WorkspaceServer

# The login shell drops the settings of the backend, so the git tokens come from the user's own file.
_ENVIRONMENT = (
    'export PATH="$HOME/.local/bin:$HOME/.claude/bin:$HOME/go/bin:$HOME/.cargo/bin'
    ':$HOME/.npm-global/bin:$PATH"; [ ! -f ~/.agentickode_env ] || . ~/.agentickode_env; '
)

# $1 user, $2 folder, $3 "create" or empty. Root enters the folder first and works on "." from there:
# a folder that is swapped for a link afterwards changes nothing. -execdir does the same one by one.
_PREPARE_FOLDER = r"""
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
refuse() { echo "$1" >&2; exit 1; }
id -u -- "$1" >/dev/null || refuse "The worker user $1 does not exist."
ask="Look at the folder, then run as root: chown -Rh $(printf %q "$1"): $(printf %q "$2")"
if [ ! -d "$2" ]; then
  [ -n "$3" ] || refuse "The folder $2 does not exist."
  if ! runuser -u "$1" -- mkdir -p -- "$2" 2>/dev/null; then
    above=$2
    while [ ! -e "$above" ]; do above=$(dirname -- "$above"); done
    cd -P -- "$above" && [ "$(pwd -P)" = "$above" ] || refuse "$above is a link. Make $2 first. $ask"
    while :; do
      [ "$(stat -c %u -- "$above")" = 0 ] && [ $(( 0$(stat -c %a -- "$above") & 022 )) = 0 ] ||
        refuse "Others can write to $above, so root makes no folder below it. Make $2 first. $ask"
      [ "$above" = / ] && break
      above=$(dirname -- "$above")
    done
    umask 022
    mkdir -p -- "$2" && chown -h "$1:" -- "$2" || refuse "Could not make $2."
  fi
fi
cd -P -- "$2" || refuse "Could not open $2."
[ -n "$(find . -ignore_readdir_race ! -user "$1" -print -quit)" ] || exit 0
[ "$(pwd -P)" = "$2" ] || refuse "$2 has files of another user and is reached through a link. $ask"
[ "$(cat /proc/sys/fs/protected_hardlinks)" = 1 ] ||
  refuse "$2 has files of another user, and fs.protected_hardlinks is off. $ask"
while read -r _ _ _ _ mounted _; do
  case "$(printf %b "$mounted")" in
    "$2"|"$2"/*) refuse "$2 has files of another user, and something is mounted there. $ask" ;;
  esac
done < /proc/self/mountinfo
find . -xdev -ignore_readdir_race ! -user "$1" -execdir chown -h "$1:" {} + || refuse "Could not hand over $2. $ask"
"""


class WorkerUserError(RuntimeError):
    """The worker user cannot do its work on this server."""


class WorkerCommandService:
    """The command service of a server, with every command run as the worker user."""

    def __init__(self, server: CommandExecutor, user: str) -> None:
        self.server = server
        self.username = validate_username(user)
        self.hostname = server.hostname
        self.port = getattr(server, "port", 0)

    def _wrap(self, cmd: str) -> str:
        return (
            f"runuser -l {shlex.quote(self.username)} -s /bin/bash "
            f"-c {shlex.quote(_ENVIRONMENT + cmd)}"
        )

    async def run_command(
        self, cmd: str, timeout: int = 30, *, stdin: str | None = None
    ) -> tuple[str, str, int]:
        # Without input there is no stdin argument, like in every other call
        extra = {} if stdin is None else {"stdin": stdin}
        stdout, stderr, rc = await self.server.run_command(
            self._wrap(cmd), timeout=timeout, **extra
        )
        if rc != 0 and stderr.startswith("runuser:"):
            raise WorkerUserError(
                f"Commands on {self.hostname} cannot run as the worker user '{self.username}': "
                f"{stderr.strip()}. Under Servers, set up this Worker user or empty the field."
            )
        return stdout, stderr, rc

    async def run_command_as(self, user: str, cmd: str, timeout: int = 30) -> tuple[str, str, int]:
        if user != self.username:
            raise WorkerUserError(f"'{self.username}' cannot run commands as '{user}'")
        return await self.run_command(cmd, timeout=timeout)

    async def run_command_stream(self, cmd: str, timeout: int = 300) -> AsyncIterator[str]:
        async for line in self.server.run_command_stream(self._wrap(cmd), timeout=timeout):
            yield line

    async def fire_and_forget(self, cmd: str, timeout: int = 15) -> None:
        await self.server.fire_and_forget(self._wrap(cmd), timeout=timeout)

    async def test_connection(self) -> SSHTestResult:
        return await self.server.test_connection()


def as_worker(ssh: CommandExecutor, user: str | None) -> CommandExecutor:
    """``ssh`` as ``user``. Unchanged without a user, or where we are not root and cannot switch."""
    can_switch = ssh.username == "root" or isinstance(ssh, LocalCommandService)
    if not user or user == ssh.username or not can_switch:
        return ssh
    return WorkerCommandService(ssh, user)


def worker_executor(server: WorkspaceServer, user_override: str | None = None) -> CommandExecutor:
    """For everything in project folders: as the project's own user, else the server's."""
    return as_worker(executor_for_server(server), user_override or server.worker_user)  # type: ignore[arg-type]


async def prepare_folder(ssh: CommandExecutor, path: str, *, create: bool = False) -> None:
    """Make sure the worker user owns the project folder and what is in it, clones of root included.

    Does nothing when ``ssh`` does not switch users.
    """
    if not isinstance(ssh, WorkerCommandService):
        return
    path = posixpath.normpath(path)
    args = " ".join(shlex.quote(a) for a in (ssh.username, path, "create" if create else ""))
    _, stderr, rc = await ssh.server.run_command(
        f"bash -c {shlex.quote(_PREPARE_FOLDER)} _ {args}", timeout=600
    )
    if rc != 0:
        raise WorkerUserError(f"{ssh.hostname}: {stderr.strip()}")


async def remove_folder(ssh: CommandExecutor, path: str) -> None:
    """Delete a folder of a run."""
    path = posixpath.normpath(path)
    await ssh.run_command(f"rm -rf {shlex.quote(path)}", timeout=60)
    if isinstance(ssh, WorkerCommandService):
        # Root made the folder where only root can delete it. rmdir takes nothing but an empty one.
        parent, name = (shlex.quote(part) for part in posixpath.split(path))
        await ssh.server.run_command(
            f'cd -P -- {parent} && [ "$(pwd -P)" = {parent} ] && rmdir -- {name}', timeout=10
        )
