# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""The API with the login on: what is closed, what is open, and how to get in."""

import re

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from backend.config import settings
from backend.main import app
from backend.repositories.auth_repo import AuthRepository
from backend.services.auth.access import OPEN_ROUTES, SESSION_COOKIE
from backend.services.auth.credentials import hash_password
from backend.services.auth.internal_token import internal_auth_headers
from backend.services.auth.login_limiter import login_limiter
from backend.services.webhook_settings_check import REQUIRED_WEBHOOK_SETTINGS, WEBHOOK_SETTINGS

PASSWORD = "correct horse battery"
WEBHOOKS = (
    "datadog discord gitea gitea-pr github github-pr github-pr-comment gitlab grafana "
    "linear notion pagerduty plane pr-review sentry slack"
)


@pytest.fixture()
async def locked(client, db_engine, monkeypatch):
    """The test client with the login on and PASSWORD set."""
    sessions = async_sessionmaker(db_engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(settings, "auth_disabled", False)
    monkeypatch.setattr("backend.database.async_session", sessions)
    login_limiter._failures.clear()
    async with sessions() as session:
        await AuthRepository(session).set_password_hash(hash_password(PASSWORD))
    yield client
    login_limiter._failures.clear()


async def _login(client) -> None:
    response = await client.post("/api/auth/login", json={"password": PASSWORD})
    assert response.status_code == 204


def test_the_open_routes_are_these_and_no_others():
    """A new entry here is a decision: anyone on the network can call it."""
    assert (
        {
            ("GET", "/api/health"),
            ("GET", "/api/auth/status"),
            ("POST", "/api/auth/login"),
        }
        | {("POST", f"/api/webhooks/{name}") for name in WEBHOOKS.split()}
    ) == OPEN_ROUTES


async def test_every_other_route_needs_a_login(locked):
    routes = {
        (method.upper(), path)
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    }
    assert routes >= OPEN_ROUTES, "an open route does not exist"
    assert len(routes) > 100
    closed = sorted(routes - OPEN_ROUTES)
    pages = [("GET", path) for path in ("/docs", "/redoc", "/openapi.json", "/mcp/sse")]
    messages = [
        ("POST", "/mcp/messages/"),
        ("PUT", "/api/webhooks/1"),
        ("DELETE", "/api/webhooks/1"),
    ]
    for method, path in [*closed, *pages, *messages]:
        response = await locked.request(method, re.sub(r"\{[^}]+\}", "1", path))
        assert response.status_code == 401, f"{method} {path} is open"


def _set_webhook_secrets(monkeypatch, value: str) -> None:
    for setting in WEBHOOK_SETTINGS | REQUIRED_WEBHOOK_SETTINGS:
        monkeypatch.setattr(settings, setting, value)


@pytest.mark.parametrize("name", WEBHOOKS.split())
async def test_webhooks_with_a_secret_refuse_unsigned_requests_themselves(
    locked, monkeypatch, name
):
    """No login needed, and the answer is the endpoint's own."""
    _set_webhook_secrets(monkeypatch, "ab" * 32)
    body = {"repo": "owner/name", "pr_number": 1}
    response = await locked.post(f"/api/webhooks/{name}", json=body)
    assert response.status_code in (401, 403)
    assert "WWW-Authenticate" not in response.headers


@pytest.mark.parametrize("name", WEBHOOKS.split())
async def test_webhooks_without_a_secret_are_closed(locked, monkeypatch, name):
    _set_webhook_secrets(monkeypatch, "")
    response = await locked.post(f"/api/webhooks/{name}", content=b"{}")
    [setting] = [key for key, names in WEBHOOK_SETTINGS.items() if name in names] or [None]
    if setting is None:
        assert response.status_code == 503, "the endpoint itself is off"
    else:
        assert response.status_code == 401
        assert setting.upper() in response.text


async def test_a_webhook_without_a_secret_accepts_an_api_token(locked, monkeypatch):
    _set_webhook_secrets(monkeypatch, "")
    url = "/api/webhooks/github"
    response = await locked.post(url, json={}, headers=internal_auth_headers())
    assert response.status_code == 200


@pytest.mark.parametrize("path", ["/api/auth/login", "/api/webhooks/github"])
async def test_open_routes_refuse_pages_of_other_origins(locked, monkeypatch, path):
    _set_webhook_secrets(monkeypatch, "ab" * 32)
    evil = {"Origin": "https://evil.example"}
    response = await locked.post(path, json={"password": PASSWORD}, headers=evil)
    assert response.status_code == 403
    assert "CORS_ORIGINS" in response.text


async def test_health_tells_strangers_only_the_status(locked):
    assert set((await locked.get("/api/health")).json()) == {"status"}
    await _login(locked)
    assert "services" in (await locked.get("/api/health")).json()


async def test_login_then_logout(locked):
    assert (await locked.get("/api/auth/status")).json()["logged_in"] is False
    await _login(locked)
    assert (await locked.get("/api/auth/status")).json()["logged_in"] is True
    assert (await locked.get("/api/projects")).status_code == 200

    cookie = locked.cookies[SESSION_COOKIE]
    assert (await locked.post("/api/auth/logout")).status_code == 204
    locked.cookies.set(SESSION_COOKIE, cookie)
    assert (await locked.get("/api/projects")).status_code == 401


async def test_the_cookie_is_kept_from_scripts_and_other_sites(locked):
    url = "/api/auth/login"
    plain = (await locked.post(url, json={"password": PASSWORD})).headers["set-cookie"]
    assert "HttpOnly" in plain and "SameSite=strict" in plain and "Secure" not in plain

    behind_https = await locked.post(
        url, json={"password": PASSWORD}, headers={"X-Forwarded-Proto": "https"}
    )
    assert "Secure" in behind_https.headers["set-cookie"]


async def test_guessing_the_password_is_slowed_down(locked):
    for _ in range(10):
        assert (await locked.post("/api/auth/login", json={"password": "wrong"})).status_code == 403
    response = await locked.post("/api/auth/login", json={"password": PASSWORD})
    assert response.status_code == 429
    assert 0 < int(response.headers["Retry-After"]) <= 61


async def test_api_token_works_until_it_is_deleted(locked):
    await _login(locked)
    created = (await locked.post("/api/auth/tokens", json={"name": " ci "})).json()
    listed = (await locked.get("/api/auth/tokens")).json()
    assert [(t["id"], t["name"]) for t in listed] == [(created["id"], "ci")]
    assert "token" not in listed[0]
    headers = {"Authorization": f"Bearer {created['token']}"}
    assert (await locked.get("/api/projects", headers=headers)).status_code == 200
    assert (await locked.delete(f"/api/auth/tokens/{created['id']}")).status_code == 204
    locked.cookies.clear()
    assert (await locked.get("/api/projects", headers=headers)).status_code == 401


@pytest.mark.parametrize("kind", ["api", "terminal", "internal"])
async def test_only_a_login_manages_tokens(locked, db_session, kind):
    repo = AuthRepository(db_session)
    api_token, row = await repo.create_api_token("ci")
    headers = {
        "api": {"Authorization": f"Bearer {api_token}"},
        "terminal": {"Authorization": f"Bearer {await repo.create_terminal_token('t')}"},
        "internal": internal_auth_headers(),
    }[kind]
    url = "/api/auth/tokens"
    assert (await locked.get(url, headers=headers)).status_code == 401
    assert (await locked.post(url, json={"name": "x"}, headers=headers)).status_code == 401
    assert (await locked.delete(f"{url}/{row.id}", headers=headers)).status_code == 401
    assert await repo.is_valid(api_token, "api")


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/api/projects", 200),
        ("/api/runs", 200),
        ("/api/sessions", 200),
        ("/api/workspace-servers", 200),
        ("/api/app-settings", 401),
        ("/api/local-terminals", 401),
        ("/api/webhooks", 401),
        ("/docs", 401),
    ],
)
async def test_a_terminal_token_opens_only_what_its_agent_uses(locked, db_session, path, status):
    token = await AuthRepository(db_session).create_terminal_token("t")
    headers = {"Authorization": f"Bearer {token}"}
    assert (await locked.get(path, headers=headers)).status_code == status


async def test_no_api_token_is_made_while_the_login_is_off(locked, monkeypatch):
    """Anyone could make one and keep using it after the login is on again."""
    monkeypatch.setattr(settings, "auth_disabled", True)
    assert (await locked.post("/api/auth/tokens", json={"name": "x"})).status_code == 409
    assert (await locked.get("/api/auth/tokens")).json() == []


async def test_a_session_and_an_api_token_are_not_interchangeable(locked):
    await _login(locked)
    session = locked.cookies[SESSION_COOKIE]
    token = (await locked.post("/api/auth/tokens", json={"name": "x"})).json()["token"]
    locked.cookies.clear()

    as_bearer = {"Authorization": f"Bearer {session}"}
    assert (await locked.get("/api/projects", headers=as_bearer)).status_code == 401
    locked.cookies.set(SESSION_COOKIE, token)
    assert (await locked.get("/api/projects")).status_code == 401


async def test_own_calls_need_no_api_token(locked):
    response = await locked.get("/api/projects", headers=internal_auth_headers())
    assert response.status_code == 200


@pytest.mark.parametrize(
    ("origin", "status"),
    [
        ("http://test", 200),
        ("http://localhost:5173", 200),  # APP_BASE_URL
        ("http://test:3000", 403),
        ("https://evil.example", 403),
        ("null", 403),
    ],
)
async def test_a_login_is_no_use_to_pages_of_other_origins(locked, monkeypatch, origin, status):
    monkeypatch.setattr(settings, "app_base_url", "http://localhost:5173")
    await _login(locked)
    response = await locked.get("/api/projects", headers={"Origin": origin})
    assert response.status_code == status
    assert "access-control-allow-origin" not in response.headers


async def test_switched_off_still_refuses_pages_of_other_origins(locked, monkeypatch):
    monkeypatch.setattr(settings, "auth_disabled", True)
    assert (await locked.get("/api/projects")).status_code == 200
    evil = {"Origin": "https://evil.example"}
    assert (await locked.get("/api/projects", headers=evil)).status_code == 403


@pytest.mark.parametrize(
    ("host", "status"),
    [
        ("localhost:8222", 200),
        ("192.168.1.5:8222", 200),
        ("[::1]:8222", 200),
        ("autodev.localhost", 200),
        ("ui.example.com", 200),  # APP_BASE_URL
        ("rebound.example:8222", 403),
        ("192.168.1.5.example", 403),
    ],
)
async def test_switched_off_answers_only_to_known_names(locked, monkeypatch, host, status):
    """A page can point its own name at this server; then no origin is foreign."""
    monkeypatch.setattr(settings, "auth_disabled", True)
    monkeypatch.setattr(settings, "app_base_url", "https://ui.example.com")
    response = await locked.get("/api/projects", headers={"Host": host})
    assert response.status_code == status


async def test_with_the_login_on_any_name_works(locked):
    await _login(locked)
    cookie = f"{SESSION_COOKIE}={locked.cookies[SESSION_COOKIE]}"
    headers = {"Host": "anything.example", "Cookie": cookie}
    assert (await locked.get("/api/projects", headers=headers)).status_code == 200
