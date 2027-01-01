# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Decide whether a request may pass. Everything is closed unless it is listed here."""

import asyncio
import hmac
import ipaddress
import logging
import re
import socket
from functools import lru_cache
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection

from backend import database
from backend.config import settings
from backend.repositories.auth_repo import AuthRepository
from backend.services.auth.internal_token import internal_token
from backend.services.auth.terminal_request import is_terminal_request
from backend.services.webhook_settings_check import REQUIRED_WEBHOOK_SETTINGS, WEBHOOK_SETTINGS

logger = logging.getLogger("agentickode.auth")

SESSION_COOKIE = "agentickode_session"
# In the scope of a request: the token AuthGate accepted, empty for a login. Code behind the
# gate reads this and never the headers, which can say something else.
ACCEPTED_TOKEN = "agentickode.accepted_token"

# Inbound webhooks check their own secrets. Named one by one: PUT and DELETE
# /api/webhooks/{id} manage callbacks and need a login.
_WEBHOOK_ROUTES = {
    ("POST", f"/api/webhooks/{endpoint}")
    for by_setting in (WEBHOOK_SETTINGS, REQUIRED_WEBHOOK_SETTINGS)
    for endpoints in by_setting.values()
    for endpoint in endpoints
}
# These would accept unsigned requests without their secret, so then they need a login.
# The ones in REQUIRED_WEBHOOK_SETTINGS refuse by themselves.
_SETTING_THAT_OPENS = {
    f"/api/webhooks/{endpoint}": setting
    for setting, endpoints in WEBHOOK_SETTINGS.items()
    for endpoint in endpoints
}
OPEN_ROUTES = frozenset(
    {
        ("GET", "/api/health"),
        ("GET", "/api/auth/status"),
        ("POST", "/api/auth/login"),
        *_WEBHOOK_ROUTES,
    }
)

# What an agent in a terminal uses: the MCP server and its tools, the command line tool and
# the skills. It changes no servers and no agents: both decide what runs as root here.
_TERMINAL_PATHS = (
    "/mcp",
    "/api/automation-rules",
    "/api/memory",
    "/api/projects",
    "/api/runs",
    "/api/scheduled-tasks",
    "/api/sessions",
)
_TERMINAL_READS = ("/api/agents", "/api/analytics", "/api/health", "/api/workspace-servers")
_TERMINAL_SERVER_CALL = re.compile(r"/api/workspace-servers/\d+/(exec|test)")


def is_open(method: str, path: str) -> bool:
    return (method, path) in OPEN_ROUTES and not _missing_setting(path)


def _missing_setting(path: str) -> str | None:
    setting = _SETTING_THAT_OPENS.get(path)
    return setting if setting and not getattr(settings, setting) else None


def refusal(path: str) -> str:
    setting = _missing_setting(path)
    if setting:
        return f"Set {setting.upper()} to accept this webhook, or send an API token."
    return "Log in, or send an API token."


def _bearer_token(connection: HTTPConnection) -> str:
    scheme, _, token = connection.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def has_two_logins(connection: HTTPConnection) -> bool:
    """Programs that read the headers in another order would each see another caller."""
    return len(connection.headers.getlist("authorization")) > 1


async def _is_stored(value: str, *kinds: str) -> bool:
    async with database.async_session() as session:
        return await AuthRepository(session).is_valid(value, *kinds)


def is_foreign_origin(connection: HTTPConnection) -> bool:
    """True for a request made by a web page of another site or port.

    Browsers send the session cookie along for every port of the same host, and CORS does
    not apply to WebSockets, so the cookie alone does not show who asks.
    """
    origin = connection.headers.get("origin")
    if origin is None:
        return False
    if origin in settings.allowed_origins:
        return False
    try:
        return urlsplit(origin).netloc.lower() != connection.headers.get("host", "").lower()
    except ValueError:  # such as "http://["
        return True


UNKNOWN_HOST = (
    "AgenticKode is not known by this name. With AUTH_DISABLED, set APP_BASE_URL to the "
    "address in your browser or add it to CORS_ORIGINS."
)


def is_unknown_host(connection: HTTPConnection) -> bool:
    """Without a login, a page can reach us by pointing its own domain name at our address.

    To the browser that is one site, so there is no foreign origin. Such a name has a dot
    and is not an address.
    """
    host = connection.headers.get("host", "").lower()
    try:
        name = urlsplit(f"//{host}").hostname or ""
    except ValueError:  # such as "["
        return True
    if not settings.auth_disabled:
        return False
    if any(urlsplit(origin).netloc.lower() == host for origin in settings.allowed_origins):
        return False
    return "." in name and not name.endswith(".localhost") and _address(name) is None


def _address(text: str) -> str | None:
    """The exact address in one spelling, or None if the text is not one."""
    try:
        address = ipaddress.ip_address(text.strip())
    except ValueError:
        return None
    return str(getattr(address, "ipv4_mapped", None) or address)


async def client_address(connection: HTTPConnection) -> str:
    """Whose wrong passwords count together: an address, or the /64 an IPv6 client has.

    X-Forwarded-For counts only as far as TRUSTED_PROXIES wrote it.
    """
    peer = connection.client.host if connection.client else ""
    client = _address(peer) or peer
    # Some proxies add a line of their own instead of extending the one a client sent.
    forwarded = ",".join(connection.headers.getlist("x-forwarded-for"))
    if forwarded:
        proxies = await _proxy_addresses()
        for hop in reversed(forwarded.split(",")):
            address = _address(hop)
            if client not in proxies or address is None:
                break
            client = address
    if ":" not in client:
        return client
    return str(ipaddress.ip_network(f"{client}/64", strict=False).network_address)


@lru_cache  # once per entry, not at every login
def _warn_about_proxy(entry: str) -> None:
    logger.warning(
        "TRUSTED_PROXIES: %r is ignored. Use names and single addresses, ranges are not supported.",
        entry,
    )


async def _proxy_addresses() -> set[str | None]:
    """Looked up each time: a container can get another address."""
    found: set[str | None] = set()
    for name in filter(None, (item.strip() for item in settings.trusted_proxies.split(","))):
        if "/" in name:
            _warn_about_proxy(name)
            continue
        try:
            answers = await asyncio.get_running_loop().getaddrinfo(name, None)
        except socket.gaierror:
            continue
        except UnicodeError:  # not even a possible name, such as "a..b"
            _warn_about_proxy(name)
            continue
        found.update(_address(str(answer[4][0])) for answer in answers)
    return found


def _is_under(path: str, *prefixes: str) -> bool:
    return any(path == prefix or path.startswith(f"{prefix}/") for prefix in prefixes)


def _may_come_from_a_terminal(method: str, path: str) -> bool:
    if _is_under(path, *_TERMINAL_PATHS):
        return True
    if method == "POST":
        return _TERMINAL_SERVER_CALL.fullmatch(path) is not None
    return method == "GET" and _is_under(path, *_TERMINAL_READS)


async def has_valid_token(connection: HTTPConnection) -> bool:
    token = _bearer_token(connection)
    path = connection.scope["path"]
    # A leaked token must not make others, so only someone logged in manages tokens.
    if not token or _is_under(path, "/api/auth/tokens"):
        return False
    is_ours = hmac.compare_digest(token.encode(), internal_token().encode())
    if is_ours or await _is_stored(token, "api"):
        connection.scope[ACCEPTED_TOKEN] = token
        return True
    method = connection.scope.get("method", "")
    if not _may_come_from_a_terminal(method, path) or not await _is_stored(token, "terminal"):
        return False
    is_terminal_request.set(True)
    connection.scope[ACCEPTED_TOKEN] = token
    return True


async def is_logged_in(connection: HTTPConnection) -> bool:
    if settings.auth_disabled:
        return True
    cookie = connection.cookies.get(SESSION_COOKIE)
    if cookie and await _is_stored(cookie, "session"):
        return True
    return await has_valid_token(connection)
