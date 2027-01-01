# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""What agents get, and when access ends."""

import asyncio
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import yaml
from starlette.datastructures import Headers

from backend import main
from backend.api import auth_gate
from backend.config import Settings, settings
from backend.mcp.tools import admin, automation, projects, scheduling
from backend.services.auth import process_env
from backend.services.auth.access import client_address
from backend.services.auth.admin_password import ensure_admin_password
from backend.services.auth.internal_token import internal_token
from backend.services.auth.login_limiter import LoginLimiter
from backend.services.chat import agent_process
from backend.services.workspace.local_command_service import LocalCommandService
from backend.services.workspace.worker_user_service import WorkerUserService
from backend.worker.broadcaster import broadcaster

ROOT = Path(__file__).parents[2]


class TestWorkerPassword:
    async def test_it_travels_on_stdin_and_not_in_the_command(self):
        ssh = AsyncMock()
        ssh.run_command.return_value = ("", "", 0)
        await WorkerUserService(ssh).set_password("coder", "s3cret")
        call = ssh.run_command.call_args
        assert call.args == ("chpasswd",)
        assert call.kwargs["stdin"] == "coder:s3cret\n"

    async def test_a_second_line_cannot_set_another_password(self):
        ssh = AsyncMock()
        info = await WorkerUserService(ssh).set_password("coder", "a\nroot:b")
        assert info.error
        ssh.run_command.assert_not_called()

    async def test_local_commands_read_stdin(self):
        assert (await LocalCommandService().run_command("cat", stdin="text"))[0] == "text"


class TestChildProcesses:
    def test_the_apps_secrets_leave_the_environment(self, monkeypatch):
        dropped = "ADMIN_PASSWORD ENCRYPTION_KEY DATABASE_URL SLACK_BOT_TOKEN GITHUB_WEBHOOK_SECRET"
        kept = "GITHUB_TOKEN GITLAB_TOKEN ANTHROPIC_API_KEY AGENTICKODE_TOKEN PATH"
        for name in f"{dropped} {kept}".split():
            monkeypatch.setenv(name, os.environ.get(name, "x"))
        process_env.drop_secrets()
        assert not set(dropped.split()) & set(os.environ)
        assert set(kept.split()) <= set(os.environ)

    async def test_the_crons_do_not_keep_an_older_copy(self, monkeypatch):
        from backend.services import platform_cron_executor as crons

        given = {}

        async def shell(command, env=None, **_):
            given.update(env or {})
            communicate = AsyncMock(return_value=(b"", b""))
            return SimpleNamespace(returncode=1, communicate=communicate, wait=AsyncMock())

        monkeypatch.setattr("asyncio.create_subprocess_shell", shell)
        monkeypatch.setattr(settings, "auth_disabled", True)
        monkeypatch.setenv("SET_LATER", "1")
        session = SimpleNamespace(
            session_id="s",
            tmux_name="t",
            agent_session_id="a",
            agent_name="claude",
            run_as_user=None,
        )
        await crons.PlatformCronExecutor(AsyncMock())._resume_session(session)
        assert given["SET_LATER"] == "1"

    @pytest.mark.parametrize("streaming", [False, True])
    async def test_a_chat_agent_gets_a_token_of_its_own_for_one_message(
        self, monkeypatch, streaming
    ):
        monkeypatch.setattr(agent_process, "is_agent_available", lambda name: True)
        made, removed, envs = [], [], []

        async def make(name):
            made.append(name)
            return "one-message"

        async def shell(command, env, **_):
            envs.append(env)
            raise OSError("not started")

        monkeypatch.setattr(agent_process, "make_agent_token", make)
        monkeypatch.setattr(
            agent_process, "remove_agent_token", AsyncMock(side_effect=removed.append)
        )
        monkeypatch.setattr("asyncio.create_subprocess_shell", shell)
        with pytest.raises(OSError, match="not started"):
            if streaming:
                async for _ in agent_process.invoke_agent_streaming("claude", "hi", "sid"):
                    pass
            else:
                await agent_process.invoke_agent("claude", "hi", "sid")
        assert envs[0]["AGENTICKODE_TOKEN"] == "one-message"
        assert internal_token() not in envs[0].values()
        assert made and made == removed


class TestInternalToken:
    def test_a_token_of_the_user_is_not_used(self, monkeypatch):
        monkeypatch.setenv("AGENTICKODE_TOKEN", "from-the-user")
        internal_token.cache_clear()
        try:
            assert internal_token() != "from-the-user"
        finally:
            internal_token.cache_clear()

    def test_the_entrypoint_always_makes_a_new_one(self):
        [line] = [
            line
            for line in (ROOT / "docker-entrypoint.sh").read_text().splitlines()
            if "token_urlsafe" in line
        ]
        script = f'python() {{ echo made; }}\n{line}\necho "$AGENTICKODE_INTERNAL_TOKEN"'
        env = {"AGENTICKODE_TOKEN": "user", "AGENTICKODE_INTERNAL_TOKEN": "old"}
        done = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
        assert done.stdout.strip() == "made"


class TestOpenConnections:
    @pytest.fixture()
    def access(self, monkeypatch):
        state = SimpleNamespace(allowed=True)

        async def is_logged_in(connection):
            return state.allowed

        monkeypatch.setattr(auth_gate, "RECHECK_SECONDS", 0.01)
        monkeypatch.setattr(auth_gate, "is_logged_in", is_logged_in)
        monkeypatch.setattr(auth_gate, "has_valid_token", AsyncMock(return_value=False))
        return state

    async def _open(self, access, scope, first_message, finish=False):
        sent, cleaned = [], []

        async def app(scope, receive, send):
            try:
                await send(first_message)
                await asyncio.sleep(0.1 if finish else 60)
            finally:
                await asyncio.sleep(0)  # a handler may still clean up
                cleaned.append(True)

        async def send(message):
            sent.append(message)

        scope = {"path": "/x", "headers": [(b"host", b"h")], "query_string": b"", **scope}
        connection = asyncio.create_task(auth_gate.AuthGate(app)(scope, AsyncMock(), send))
        await asyncio.sleep(0.05)
        assert not connection.done(), "ended while access was valid"
        access.allowed = False
        await asyncio.wait_for(connection, 2)
        assert cleaned == [True]
        return sent

    async def test_a_websocket_ends_with_its_login(self, access):
        sent = await self._open(access, {"type": "websocket"}, {"type": "websocket.accept"})
        assert sent[-1]["type"] == "websocket.close"
        assert sent[-1]["code"] == 1008

    async def test_a_websocket_whose_client_left_is_not_checked_any_more(self, monkeypatch):
        check = AsyncMock(return_value=True)
        monkeypatch.setattr(auth_gate, "RECHECK_SECONDS", 0.01)
        monkeypatch.setattr(auth_gate, "is_logged_in", check)
        scope = {"type": "websocket", "path": "/x", "headers": [], "query_string": b""}
        checks_at_the_end = []

        async def app(scope, receive, send):
            await receive()
            await asyncio.sleep(0.02)  # a check that had begun may finish
            before = check.await_count
            await asyncio.sleep(0.1)  # the handler still has work to do
            checks_at_the_end.append(check.await_count - before)

        receive = AsyncMock(return_value={"type": "websocket.disconnect", "code": 1001})
        await auth_gate.AuthGate(app)(scope, receive, AsyncMock())
        assert checks_at_the_end == [0]

    @pytest.mark.parametrize("path", ["/ws/runs/1/logs", "/ws/events", "/ws/office"])
    async def test_a_live_view_ends_when_its_client_leaves(self, monkeypatch, path):
        """They only send, so nobody noticed while there was nothing to send."""
        monkeypatch.setattr(settings, "auth_disabled", True)
        state = AsyncMock(return_value={"type": "state"})
        monkeypatch.setattr("backend.api.ws_office._build_initial_state", state)
        client_left = asyncio.Event()
        messages = [{"type": "websocket.connect"}, {"type": "websocket.receive", "text": "ping"}]
        sent = []

        async def receive():
            if messages:
                return messages.pop(0)
            await client_left.wait()
            return {"type": "websocket.disconnect", "code": 1001}

        async def send(message):
            sent.append(message)

        scope = {
            "type": "websocket",
            "path": path,
            "headers": [(b"host", b"localhost")],
            "query_string": b"",
            "subprotocols": [],
        }
        watching = asyncio.create_task(main.app(scope, receive, send))
        await asyncio.sleep(0.05)
        event = {"type": "agent_left", "agent_id": "x"}
        for queue in [
            *broadcaster._run_subs.get(1, []),
            *broadcaster._global_subs,
            *broadcaster._office_subs,
        ]:
            queue.put_nowait(event)
        await asyncio.sleep(0.05)
        assert json.loads(sent[-1]["text"]) == event
        assert not watching.done()

        client_left.set()
        await asyncio.wait_for(watching, 2)
        assert not broadcaster._run_subs
        assert not broadcaster._global_subs + broadcaster._office_subs

    async def test_an_event_stream_ends_with_its_login(self, access):
        start = {
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"text/event-stream; charset=utf-8")],
        }
        await self._open(access, {"type": "http", "method": "GET"}, start)

    async def test_other_requests_may_finish(self, access):
        start = {"type": "http.response.start", "status": 200, "headers": []}
        sent = await self._open(access, {"type": "http", "method": "POST"}, start, finish=True)
        assert sent == [start]

    async def test_a_database_error_does_not_end_them(self, access, monkeypatch):
        answers = [True, OSError("database is away"), OSError("still away"), False]
        check = AsyncMock(side_effect=answers)
        monkeypatch.setattr(auth_gate, "is_logged_in", check)
        scope = {"type": "websocket", "path": "/x", "headers": [], "query_string": b""}

        async def app(*_):
            await asyncio.sleep(60)

        await asyncio.wait_for(auth_gate.AuthGate(app)(scope, AsyncMock(), AsyncMock()), 2)
        assert check.await_count == 4


class TestLoginLimiter:
    def test_one_address_does_not_lock_out_another(self):
        limiter = LoginLimiter(max_failures=2)
        for _ in range(2):
            limiter.record_failure("10.0.0.1")
        assert limiter.seconds_to_wait("10.0.0.1") > 0
        assert limiter.seconds_to_wait("10.0.0.2") == 0

    def test_old_addresses_are_forgotten(self):
        limiter = LoginLimiter(window_seconds=0)
        for number in range(100):
            limiter.record_failure(f"10.0.0.{number}")
        limiter.seconds_to_wait("10.0.0.1")
        assert len(limiter._failures) == 0

    @pytest.mark.parametrize(
        ("peer", "forwarded", "expected"),
        [
            ("203.0.113.9", None, "203.0.113.9"),
            ("203.0.113.9", "1.1.1.1", "203.0.113.9"),  # not a proxy of ours: ignored
            ("10.0.0.5", "198.51.100.7", "198.51.100.7"),
            ("10.0.0.5", "1.1.1.1, ::ffff:198.51.100.7", "198.51.100.7"),  # first one is made up
            ("10.0.0.5", "198.51.100.7, 10.0.0.6", "198.51.100.7"),
            ("10.0.0.5", None, "10.0.0.5"),
            ("10.0.0.5", "nonsense", "10.0.0.5"),
            ("2001:db8:9::5", "198.51.100.7", "198.51.100.7"),
            ("2001:db8:9::6", "198.51.100.7", "2001:db8:9::"),  # a neighbour of the proxy
            ("::ffff:10.0.0.5", "198.51.100.7", "198.51.100.7"),
            ("2001:db8:1:2:aaaa::1", None, "2001:db8:1:2::"),  # one home has a whole /64
        ],
    )
    async def test_whose_address_counts(self, monkeypatch, peer, forwarded, expected):
        monkeypatch.setattr(
            settings, "trusted_proxies", "10.0.0.5, 10.0.0.6, 2001:db8:9::5, no-such.invalid"
        )
        headers = Headers({"x-forwarded-for": forwarded} if forwarded else {})
        connection = SimpleNamespace(client=SimpleNamespace(host=peer), headers=headers)
        assert await client_address(connection) == expected

    async def test_the_line_of_the_proxy_counts_not_the_one_the_client_sent(self, monkeypatch):
        monkeypatch.setattr(settings, "trusted_proxies", "10.0.0.5")
        lines = [(b"x-forwarded-for", b"1.1.1.1"), (b"x-forwarded-for", b"198.51.100.7")]
        connection = SimpleNamespace(
            client=SimpleNamespace(host="10.0.0.5"), headers=Headers(raw=lines)
        )
        assert await client_address(connection) == "198.51.100.7"

    async def test_a_proxy_that_cannot_be_one_is_ignored_and_named_once(self, monkeypatch, caplog):
        monkeypatch.setattr(settings, "trusted_proxies", "proxy..typo, 10.1.0.0/16, 10.0.0.5")
        connection = SimpleNamespace(
            client=SimpleNamespace(host="10.0.0.5"),
            headers=Headers({"x-forwarded-for": "198.51.100.7"}),
        )
        for _ in range(2):
            assert await client_address(connection) == "198.51.100.7"
        assert caplog.text.count("proxy..typo") == 1
        assert caplog.text.count("10.1.0.0/16") == 1

    def test_the_traefik_overlay_trusts_traefik(self):
        overlay = yaml.safe_load((ROOT / "docker-compose.traefik.yml").read_text())
        proxies = overlay["services"]["backend"]["environment"]["TRUSTED_PROXIES"]
        assert proxies == "${TRUSTED_PROXIES:-frontend},traefik"


@pytest.mark.parametrize("auth_disabled", [False, True])
@pytest.mark.parametrize("header", [{"Origin": "http://["}, {"Host": "["}])
async def test_a_broken_origin_or_host_is_refused(monkeypatch, auth_disabled, header):
    monkeypatch.setattr(settings, "auth_disabled", auth_disabled)
    app = auth_gate.AuthGate(AsyncMock())
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        answer = await client.get("/api/health", headers=header)
    assert answer.status_code == 403


class TestShortAdminPassword:
    async def test_it_is_refused_with_a_reason_and_without_the_password(self, db_session):
        with pytest.raises(RuntimeError, match=r"ADMIN_PASSWORD.*12.*\.env") as refused:
            await ensure_admin_password(db_session, Settings(admin_password="eleven char"))
        assert "eleven char" not in str(refused.value)

    async def test_it_does_not_matter_while_the_login_is_off(self, db_session):
        off = Settings(admin_password="short", auth_disabled=True)
        await ensure_admin_password(db_session, off)


@pytest.mark.parametrize(
    "call",
    [
        lambda project: projects.get_project(None, project),
        lambda project: projects.update_project(None, project),
        lambda project: automation.list_automation_rules(None, project),
        lambda project: scheduling.list_scheduled_tasks(None, project),
        lambda name: admin.configure_agent(None, name, enabled=True),
    ],
)
async def test_mcp_ids_stay_one_part_of_the_url(monkeypatch, call):
    paths = []

    def answer(request):
        paths.append(request.url.raw_path.decode())
        return httpx.Response(200, json={})

    monkeypatch.setattr(projects, "standalone_token", "t")  # there is no request to take one from
    client = httpx.AsyncClient
    monkeypatch.setattr(
        projects.httpx,
        "AsyncClient",
        lambda **kwargs: client(transport=httpx.MockTransport(answer), **kwargs),
    )
    await call("../auth/tokens?a=1#b")
    assert "/..%2Fauth%2Ftokens%3Fa%3D1%23b" in paths[0]
    with pytest.raises(ValueError, match="not an id"):
        await call("..")


def test_the_mcp_server_on_its_own_sends_no_empty_token(monkeypatch):
    """With AUTH_DISABLED there is none, and "Bearer " alone is no header that can be sent."""
    monkeypatch.setattr(projects, "standalone_token", "")
    assert projects._auth_headers() == {}
