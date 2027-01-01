# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""ASGI middleware in front of every route, WebSocket and mounted app."""

import asyncio
import logging

from starlette.datastructures import Headers
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from backend.services.auth.access import (
    ACCEPTED_TOKEN,
    UNKNOWN_HOST,
    has_two_logins,
    has_valid_token,
    is_foreign_origin,
    is_logged_in,
    is_open,
    is_unknown_host,
    refusal,
)
from backend.services.auth.terminal_request import is_terminal_request

logger = logging.getLogger("agentickode.auth")

# How long a WebSocket or event stream may outlive the login or token that opened it
RECHECK_SECONDS = 30


class AuthGate:
    """Not a FastAPI dependency: those do not reach the mounted MCP app."""

    def __init__(self, app: ASGIApp):
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._app(scope, receive, send)
            return

        # has_valid_token finds out
        caller = is_terminal_request.set(False)
        scope[ACCEPTED_TOKEN] = ""
        try:
            await self._check(HTTPConnection(scope), receive, send)
        finally:
            is_terminal_request.reset(caller)

    async def _check(self, connection: HTTPConnection, receive: Receive, send: Send) -> None:
        scope = connection.scope
        if has_two_logins(connection):
            await _refuse(scope, receive, send, 400, "Send one Authorization header.")
        elif await has_valid_token(connection):
            await self._run(connection, receive, send)
        elif is_unknown_host(connection):
            await _refuse(scope, receive, send, 403, UNKNOWN_HOST)
        elif is_foreign_origin(connection):
            detail = "This origin is not allowed. Add it to CORS_ORIGINS if it is yours."
            await _refuse(scope, receive, send, 403, detail)
        elif is_open(scope.get("method", ""), scope["path"]) or await is_logged_in(connection):
            await self._run(connection, receive, send)
        else:
            await _refuse(scope, receive, send, 401, refusal(scope["path"]))

    async def _run(self, connection: HTTPConnection, receive: Receive, send: Send) -> None:
        """Run the app, and end a WebSocket or event stream when its access ends."""
        scope = connection.scope
        request = asyncio.current_task()
        assert request is not None
        watcher: asyncio.Task[None] | None = None
        is_ended = False

        async def end_with_access() -> None:
            nonlocal is_ended
            while await _is_still_allowed(connection):
                pass
            is_ended = True
            request.cancel()

        async def send_and_watch(message: Message) -> None:
            nonlocal watcher
            if watcher is None and _is_event_stream(scope, message):
                watcher = asyncio.create_task(end_with_access())
            await send(message)

        async def receive_and_watch() -> Message:
            message = await receive()
            if watcher and message["type"] == "websocket.disconnect":
                watcher.cancel()  # nothing left to end, but the handler may still clean up
            return message

        if scope["type"] == "websocket":
            watcher = asyncio.create_task(end_with_access())
        try:
            await self._app(scope, receive_and_watch, send_and_watch)
        except asyncio.CancelledError:
            if not is_ended:
                raise
            request.uncancel()
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008, "reason": "Logged out."})
        finally:
            if watcher:
                watcher.cancel()


async def _is_still_allowed(connection: HTTPConnection) -> bool:
    await asyncio.sleep(RECHECK_SECONDS)
    try:
        return await is_logged_in(connection)
    except Exception:
        logger.exception("Could not check whether an open connection may go on")
        return True


def _is_event_stream(scope: Scope, message: Message) -> bool:
    return (
        scope.get("method") == "GET"
        and message["type"] == "http.response.start"
        and Headers(raw=message.get("headers", []))
        .get("content-type", "")
        .startswith("text/event-stream")
    )


async def _refuse(scope: Scope, receive: Receive, send: Send, status: int, detail: str) -> None:
    if scope["type"] == "websocket":
        await receive()  # websocket.connect
        await send({"type": "websocket.close", "code": 1008, "reason": detail})
        return
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    await JSONResponse({"detail": detail}, status, headers)(scope, receive, send)
