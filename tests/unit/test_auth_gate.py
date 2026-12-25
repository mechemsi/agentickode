# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""The gate in front of WebSockets and mounted apps, and what comes with it."""

import contextlib
import json
import logging
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from backend.api import local_terminals, ws, ws_office
from backend.api.auth_gate import AuthGate
from backend.config import Settings, settings
from backend.main import _cleanup_orphaned_sessions, app
from backend.models import WorkspaceServer
from backend.models.auth import AuthToken
from backend.models.local_sessions import LocalTerminalSession
from backend.models.platform_crons import PlatformCron
from backend.repositories.auth_repo import AuthRepository
from backend.services.auth.admin_password import ensure_admin_password
from backend.services.auth.credentials import verify_password
from backend.services.auth.internal_token import AGENT_TOKEN_ENV, INTERNAL_TOKEN_ENV, internal_token
from backend.services.chat.agent_process import _write_mcp_config
from backend.services.platform_cron_executor import PlatformCronExecutor
from backend.services.rules_engine import RulesEngine

SOCKETS = [route.path for router in (ws.router, ws_office.router) for route in router.routes]


@pytest.fixture()
def known_session(monkeypatch):
    """Login is on and the only valid cookie value is "good"."""

    async def is_stored(value: str, *kinds: str) -> bool:
        return value == "good" and "session" in kinds

    monkeypatch.setattr(settings, "auth_disabled", False)
    monkeypatch.setattr("backend.services.auth.access._is_stored", is_stored)


async def _connect(path: str, **headers: str) -> str:
    """Open a WebSocket through the gate; return "accepted" or "refused"."""
    sent: list[dict] = []

    async def inner(scope, receive, send):
        await send({"type": "websocket.accept"})

    async def receive():
        return {"type": "websocket.connect"}

    async def send(message):
        sent.append(message)

    raw = [(name.encode(), value.encode()) for name, value in {"host": "h", **headers}.items()]
    scope = {"type": "websocket", "path": path, "headers": raw, "query_string": b""}
    await AuthGate(inner)(scope, receive, send)
    assert len(sent) == 1
    return {"websocket.accept": "accepted", "websocket.close": "refused"}[sent[0]["type"]]


def test_the_gate_is_part_of_the_app():
    assert any(middleware.cls is AuthGate for middleware in app.user_middleware)


@pytest.mark.parametrize("path", SOCKETS)
async def test_every_websocket_needs_a_login(known_session, path):
    assert "terminal" in " ".join(SOCKETS)
    assert await _connect(path) == "refused"
    assert await _connect(path, cookie="agentickode_session=bad") == "refused"
    assert await _connect(path, cookie="agentickode_session=good") == "accepted"
    assert await _connect(path, authorization=f"Bearer {internal_token()}") == "accepted"


async def test_a_page_of_another_origin_cannot_open_a_terminal(known_session, monkeypatch):
    cookie = "agentickode_session=good"
    path = "/ws/servers/1/terminal"
    assert await _connect(path, cookie=cookie, origin="http://h") == "accepted"
    assert await _connect(path, cookie=cookie, origin="http://h:3000") == "refused"
    monkeypatch.setattr(settings, "auth_disabled", True)
    assert await _connect(path, origin="https://evil.example") == "refused"


class TestAdminPassword:
    async def test_first_start_makes_one_and_logs_it_once(self, db_session, caplog):
        caplog.set_level(logging.INFO, logger="agentickode.auth")
        await ensure_admin_password(db_session, Settings(admin_password="", auth_disabled=False))
        generated = caplog.records[0].args[0]
        stored = await AuthRepository(db_session).password_hash()
        assert verify_password(generated, stored)
        assert generated not in stored

        caplog.clear()
        await ensure_admin_password(db_session, Settings(admin_password="", auth_disabled=False))
        assert caplog.records == []
        assert await AuthRepository(db_session).password_hash() == stored

    async def test_a_new_admin_password_replaces_it_and_ends_sessions(self, db_session):
        repo = AuthRepository(db_session)
        await ensure_admin_password(db_session, Settings(admin_password="first password"))
        session = await repo.create_session()
        await ensure_admin_password(db_session, Settings(admin_password="first password"))
        assert await repo.is_valid(session, "session")

        await ensure_admin_password(db_session, Settings(admin_password="second password"))
        assert not await repo.is_valid(session, "session")
        assert verify_password("second password", await repo.password_hash())

    async def test_a_new_admin_password_removes_api_tokens_and_names_them(self, db_session, caplog):
        caplog.set_level(logging.WARNING, logger="agentickode.auth")
        repo = AuthRepository(db_session)
        await ensure_admin_password(db_session, Settings(admin_password="first password"))
        await repo.create_api_token("nightly job")
        assert caplog.records == []
        await ensure_admin_password(db_session, Settings(admin_password="second password"))
        assert await repo.list_api_tokens() == []
        assert "nightly job" in caplog.text

    async def test_switched_off_warns_at_every_start(self, db_session, caplog):
        await ensure_admin_password(db_session, Settings(auth_disabled=True))
        assert "AUTH_DISABLED" in caplog.text
        assert await AuthRepository(db_session).password_hash() is None


@pytest.fixture()
def started(monkeypatch) -> list[str]:
    """Commands and stdin of the processes a terminal starts; nothing really runs."""
    texts: list[str] = []

    class Process:
        returncode = 0

        async def communicate(self, stdin: bytes):
            texts.append(stdin.decode())
            return b"", b""

        async def wait(self):
            return 0

    async def subprocess_shell(command: str, **_):
        texts.append(command)
        process = Process()
        process.returncode = 1 if "has-session" in command else 0
        return process

    monkeypatch.setattr(settings, "auth_disabled", False)
    monkeypatch.setattr("asyncio.create_subprocess_shell", subprocess_shell)
    monkeypatch.setattr(local_terminals.broadcaster, "office_event", AsyncMock())
    return texts


class TestOwnCalls:
    def test_the_token_leaves_the_environment(self, monkeypatch):
        internal_token.cache_clear()
        monkeypatch.setenv(INTERNAL_TOKEN_ENV, "from-entrypoint")
        try:
            assert internal_token() == "from-entrypoint"
            import os

            assert INTERNAL_TOKEN_ENV not in os.environ
        finally:
            internal_token.cache_clear()

    def test_chat_agents_get_it_in_their_mcp_config(self):
        path = _write_mcp_config("http://localhost:8000", "abc")
        with open(path) as file:
            server = json.load(file)["mcpServers"]["agentickode"]
        assert server["headers"] == {"Authorization": "Bearer abc"}

    async def test_a_terminal_gets_its_own_token_that_ends_with_it(self, db_session, started):
        body = local_terminals.CreateSessionRequest(agent_name="claude")
        terminal = await local_terminals.create_local_session(body, db_session)

        [given] = [text for text in started if AGENT_TOKEN_ENV in text]
        assert given.startswith("new-session"), "the token is in a process argument"
        token = re.search(rf"{AGENT_TOKEN_ENV}=([\w-]+)", given).group(1)
        assert token != internal_token()
        repo = AuthRepository(db_session)
        assert await repo.is_valid(token, "terminal")
        assert await repo.list_api_tokens() == []

        await local_terminals.close_local_session(terminal.session_id, db_session)
        assert not await repo.is_valid(token, "terminal")

    async def test_a_terminal_gets_no_token_while_the_login_is_off(
        self, db_session, started, monkeypatch
    ):
        monkeypatch.setattr(settings, "auth_disabled", True)
        body = local_terminals.CreateSessionRequest(agent_name="claude")
        await local_terminals.create_local_session(body, db_session)
        assert any(text.startswith("new-session") for text in started)
        assert AGENT_TOKEN_ENV not in "".join(started)
        assert (await db_session.execute(select(AuthToken))).first() is None

    @pytest.mark.parametrize("is_linked", [True, False])
    async def test_an_agent_started_by_a_cron_is_like_one_from_the_ui(
        self, db_session, started, monkeypatch, is_linked
    ):
        monkeypatch.setattr("asyncio.sleep", AsyncMock())
        db_session.add(
            WorkspaceServer(name="p", hostname="h", server_type="local", worker_user="coder")
        )
        # Made by a cron of an older version: it ran as root.
        db_session.add(
            LocalTerminalSession(
                session_id="old", agent_name="claude", tmux_name="lt-old", last_command="claude"
            )
        )
        cron = PlatformCron(
            name="c",
            schedule="* * * * *",
            prompt="go",
            agent_name="claude",
            session_id="old" if is_linked else "deleted",
        )
        db_session.add(cron)
        await db_session.commit()

        assert await PlatformCronExecutor(db_session).execute_cron(cron) == "success"

        commands = [text for text in started if "tmux" in text]
        first_check, *others = commands
        assert "has-session" in first_check
        assert others and all(text.startswith("runuser -l coder -c ") for text in others)
        [given] = [text for text in started if AGENT_TOKEN_ENV in text]
        assert given.startswith("new-session"), "the token is in a process argument"
        token = re.search(rf"{AGENT_TOKEN_ENV}=([\w-]+)", given).group(1)
        assert await AuthRepository(db_session).is_valid(token, "terminal")

        started.clear()
        await PlatformCronExecutor(db_session).execute_cron(cron)
        assert started[0].startswith("runuser -l coder -c "), "looks for the session as root"

    async def test_others_look_for_a_session_at_its_user(self, db_session, started, monkeypatch):
        db_session.add(
            LocalTerminalSession(
                session_id="s", agent_name="claude", tmux_name="lt-s", run_as_user="coder"
            )
        )
        await db_session.commit()
        rule = SimpleNamespace(id=1, action_config={"tmux_name": "lt-s", "message": "hi"})
        event = SimpleNamespace(event_type="e", run_id=1, project_id="p")
        await RulesEngine()._action_send_to_session(rule, event, db_session)

        monkeypatch.setattr(
            "backend.database.async_session", lambda: contextlib.nullcontext(db_session)
        )
        await _cleanup_orphaned_sessions()

        assert len(started) == 2
        assert all(text.startswith("runuser -l coder -c ") for text in started)

    async def test_a_cron_keeps_the_user_of_a_session_it_can_continue(
        self, db_session, started, monkeypatch
    ):
        monkeypatch.setattr("asyncio.sleep", AsyncMock())
        db_session.add(
            LocalTerminalSession(
                session_id="s",
                agent_name="claude",
                tmux_name="lt-s",
                agent_session_id="conversation",
                run_as_user="dev",
            )
        )
        cron = PlatformCron(name="c", schedule="* * * * *", prompt="go", session_id="s")
        db_session.add(cron)
        await db_session.commit()
        assert await PlatformCronExecutor(db_session).execute_cron(cron) == "success"
        commands = [text for text in started if "tmux" in text]
        assert all(text.startswith("runuser -l dev -c ") for text in commands)
        assert any("--resume conversation" in text for text in commands)

    @pytest.mark.parametrize(("conversation", "user"), [(None, "coder"), ("conversation", "dev")])
    async def test_the_ui_resumes_as_the_same_user_as_a_cron(
        self, db_session, started, conversation, user
    ):
        db_session.add(
            WorkspaceServer(name="p", hostname="h", server_type="local", worker_user="coder")
        )
        db_session.add(
            LocalTerminalSession(
                session_id="s",
                agent_name="claude",
                tmux_name="lt-s",
                agent_session_id=conversation,
                run_as_user="dev",
            )
        )
        await db_session.commit()
        await local_terminals.resume_local_session("s", db_session)
        starts = [text for text in started if "tmux" in text and "has-session" not in text]
        assert starts and all(text.startswith(f"runuser -l {user} -c ") for text in starts)

    async def test_starting_with_the_login_off_removes_terminal_tokens(self, db_session):
        repo = AuthRepository(db_session)
        terminal = await repo.create_terminal_token("t")
        api, _ = await repo.create_api_token("ci")
        await ensure_admin_password(db_session, Settings(auth_disabled=True))
        assert not await repo.is_valid(terminal, "terminal")
        assert await repo.is_valid(api, "api")

    async def test_tokens_of_terminals_that_are_gone_are_removed(self, db_session):
        repo = AuthRepository(db_session)
        token = await repo.create_terminal_token("gone")
        await repo.delete_orphaned_terminal_tokens()
        assert not await repo.is_valid(token, "terminal")


@pytest.mark.parametrize("value", ["*", "example.com", "https://a.example/", "https://a.example,*"])
def test_cors_origins_must_be_named(value):
    with pytest.raises(ValidationError, match="CORS_ORIGINS"):
        Settings(cors_origins=value)


def test_cors_origins_are_split():
    parsed = Settings(cors_origins="https://a.example, http://b.example:81")
    assert parsed.cors_origin_list == ["https://a.example", "http://b.example:81"]


def test_cli_sends_the_token(monkeypatch):
    from click.testing import CliRunner

    from backend.cli import cli

    seen = {}

    def get(url, headers, **_):
        seen.update(headers)
        return SimpleNamespace(status_code=401, text="")

    monkeypatch.setattr("backend.cli.http.httpx.get", get)
    result = CliRunner().invoke(cli, ["projects", "list"], env={AGENT_TOKEN_ENV: "abc"})
    assert seen == {"Authorization": "Bearer abc"}
    assert "Make an API token" in result.output
