# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Run built command lines in a real shell with harmless stand-ins for the tools.

A test passes awkward text into the code, lets a real ``bash`` interpret the result,
and checks two things: the text arrived unchanged, and nothing else was started.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
from pathlib import Path

# Tools the code calls. Each stand-in only records its arguments.
_RECORDED = """
git ssh ssh-keygen ssh-keyscan tmux pkill pgrep claude node npm find chown chmod
mkdir cp useradd id chpasswd curl tail stat sort gh codex aider
"""

_RECORD = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["PROBE_LOG"], "a") as log:
    log.write(json.dumps([os.path.basename(sys.argv[0]), *sys.argv[1:]]) + "\\n")
sys.exit(1 if "has-session" in sys.argv else 0)
"""

_RUNUSER = """#!/bin/bash
shift 2
[ "$1" = "-s" ] && shift 2
if [ "$1" = "--" ]; then shift; exec "$@"; fi
exec bash "$@"
"""


class ShellProbe:
    """A CommandExecutor whose commands run in a scratch directory."""

    username = "root"
    hostname = "probe"
    port = 22

    def __init__(self, tmp_path: Path):
        self.home = tmp_path / "home"
        self.root_home = tmp_path / "root"
        self.bin = tmp_path / "bin"
        self.marker = tmp_path / "marker"
        self.log = tmp_path / "calls.log"
        self.commands: list[str] = []
        self.home.mkdir()
        self.root_home.mkdir()
        self.bin.mkdir()
        for name in _RECORDED.split():
            self._tool(name, _RECORD)
        self._tool("runuser", _RUNUSER)
        self.env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "HOME": str(self.home),
            "PROBE_LOG": str(self.log),
        }

    def _tool(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text(body)
        path.chmod(0o755)

    def awkward_texts(self) -> list[str]:
        """Texts that a shell would act on when they are not passed as one argument."""
        run = f"touch {self.marker}"
        return [
            f"$({run})",
            f"`{run}`",
            f"x; {run} #",
            f"x'; {run}; '",
            f'x"; {run}; "',
            f"x\n{run}\n",
        ]

    def run(self, cmd: str, stdin: str | None = None) -> tuple[str, str, int]:
        self.commands.append(cmd)
        # Only root can enter /root, and the tests run as anyone
        done = subprocess.run(
            ["bash", "-c", cmd.replace("cd /root ", f"cd {self.root_home} ")],
            env=self.env,
            cwd=self.home,
            capture_output=True,
            text=True,
            input=stdin,
        )
        return done.stdout, done.stderr, done.returncode

    async def run_command(
        self, cmd: str, timeout: int = 30, *, stdin: str | None = None
    ) -> tuple[str, str, int]:
        return self.run(cmd, stdin)

    async def run_command_as(self, user: str, cmd: str, timeout: int = 30) -> tuple[str, str, int]:
        return self.run(cmd)

    async def fire_and_forget(self, cmd: str, timeout: int = 15) -> None:
        self.run(cmd)

    async def subprocess_shell(self, cmd: str, **_: object) -> asyncio.subprocess.Process:
        """Stand-in for ``asyncio.create_subprocess_shell``; returns once the command ended."""
        self.commands.append(cmd)
        proc = await asyncio.create_subprocess_exec(
            "bash",
            "-c",
            cmd,
            env=self.env,
            cwd=self.home,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc.wait()
        return proc

    def assert_nothing_else_ran(self, text: str) -> None:
        assert self.commands, "the case ran no command"
        assert not self.marker.exists(), f"the shell acted on {text!r}"
