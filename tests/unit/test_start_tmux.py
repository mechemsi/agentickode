# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Two requests that start the same terminal."""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

from backend.config import settings
from backend.services import local_tmux


async def test_only_one_starts_it_and_its_token_stays(monkeypatch):
    is_running = False

    async def start(*_, **__):
        async def communicate(_):
            nonlocal is_running
            await asyncio.sleep(0)
            code, is_running = int(is_running), True
            process.returncode = code
            return b"", b"duplicate session"

        process = SimpleNamespace(communicate=communicate, returncode=None)
        return process

    async def exists(*_):
        await asyncio.sleep(0)
        return is_running

    tokens = SimpleNamespace(
        create_terminal_token=AsyncMock(return_value="t"), delete_terminal_token=AsyncMock()
    )
    monkeypatch.setattr(settings, "auth_disabled", False)
    monkeypatch.setattr(local_tmux, "AuthRepository", lambda _: tokens)
    monkeypatch.setattr(local_tmux, "tmux_exists", exists)
    monkeypatch.setattr("asyncio.create_subprocess_shell", start)

    started = await asyncio.gather(
        *(local_tmux.start_tmux(None, "s", "lt-s", None, {}) for _ in range(2)),
        return_exceptions=True,
    )

    assert sorted(started, key=str) == [False, True]
    tokens.create_terminal_token.assert_awaited_once()
    tokens.delete_terminal_token.assert_not_awaited()


async def test_a_prompt_waits_for_an_agent_that_another_request_just_started(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr("asyncio.sleep", sleep)
    monkeypatch.setattr(local_tmux, "_started_at", {"new": time.monotonic(), "old": -100.0})
    await local_tmux.wait_for_agent("old")
    await local_tmux.wait_for_agent("unknown")
    sleep.assert_not_awaited()
    await local_tmux.wait_for_agent("new")
    assert 2 < sleep.await_args.args[0] <= 3
