# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Read a built command line and check that a value in it is quoted. Runs nothing."""

from __future__ import annotations

import re
import shlex
from itertools import pairwise
from types import SimpleNamespace

# A value with a quote, spaces and an expansion: any missing quoting shows.
TEXT = "a'b $(echo c)"
_EXPANSION = "$(echo c)"
_QUOTED_PARTS = re.compile(r"\\.|\"(?:\\.|[^\"\\])*\"|'[^']*'", re.S)


def _without_single_quoted(command: str) -> str:
    return _QUOTED_PARTS.sub(lambda m: "" if m[0].startswith("'") else m[0], command)


def assert_text_is_quoted(command: str) -> None:
    """Fail when ``TEXT`` would be expanded, also inside nested ``-c`` commands."""
    assert _EXPANSION not in _without_single_quoted(command), f"not quoted in: {command}"
    words = shlex.split(command)
    for flag, word in pairwise(words):
        if flag == "-c" and _EXPANSION in word:
            assert_text_is_quoted(word)


class RecordingExecutor:
    """A CommandExecutor that keeps the commands and answers with nothing."""

    username = "root"
    hostname = "recorder"
    port = 22

    def __init__(self, stdout: str = "") -> None:
        self.commands: list[str] = []
        self._stdout = stdout

    async def run_command(
        self, cmd: str, timeout: int = 30, *, stdin: str | None = None
    ) -> tuple[str, str, int]:
        self.commands.append(cmd)
        return self._stdout, "", 0

    async def run_command_as(self, user: str, cmd: str, timeout: int = 30) -> tuple[str, str, int]:
        return await self.run_command(cmd)

    async def fire_and_forget(self, cmd: str, timeout: int = 15) -> None:
        self.commands.append(cmd)

    async def subprocess_shell(self, cmd: str, **_: object) -> SimpleNamespace:
        """Replacement for ``asyncio.create_subprocess_shell``; keeps what goes to stdin too."""
        self.commands.append(cmd)

        async def done() -> int:
            return 0

        async def communicate(stdin: bytes = b"") -> tuple[bytes, bytes]:
            self.commands.append(stdin.decode())
            return b"", b""

        return SimpleNamespace(
            returncode=0,
            stdout=None,
            stderr=None,
            wait=done,
            communicate=communicate,
            kill=lambda: None,
        )

    def assert_all_quoted(self) -> None:
        assert any(_EXPANSION in cmd for cmd in self.commands), "the value was never used"
        for cmd in self.commands:
            assert_text_is_quoted(cmd)
