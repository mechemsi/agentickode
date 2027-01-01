# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""HTTP helpers for CLI commands."""

from __future__ import annotations

import click
import httpx

from backend.cli.output import error

# Reusable client with reasonable timeouts
_TIMEOUT = httpx.Timeout(30.0, connect=10.0)


def _base_url() -> str:
    ctx = click.get_current_context()
    return ctx.obj["url"]


def _headers() -> dict[str, str]:
    token = click.get_current_context().obj.get("token")
    return {"Authorization": f"Bearer {token}"} if token else {}


def _check(resp: httpx.Response) -> None:
    if resp.status_code == 401:
        error("Not logged in. Make an API token in Settings and set AGENTICKODE_TOKEN to it.")
    if resp.status_code >= 400:
        error(f"API error {resp.status_code}: {resp.text[:200]}")


def get(path: str, **params) -> dict | list:
    """GET request to the platform API."""
    url = f"{_base_url()}/api{path}"
    try:
        resp = httpx.get(url, headers=_headers(), params=params, timeout=_TIMEOUT)
    except httpx.ConnectError:
        error(f"Cannot connect to {_base_url()} — is the platform running?")
    _check(resp)
    return resp.json()


def post(path: str, json_data: dict | None = None) -> dict:
    """POST request to the platform API."""
    url = f"{_base_url()}/api{path}"
    try:
        resp = httpx.post(url, headers=_headers(), json=json_data or {}, timeout=_TIMEOUT)
    except httpx.ConnectError:
        error(f"Cannot connect to {_base_url()} — is the platform running?")
    _check(resp)
    return resp.json()


def put(path: str, json_data: dict | None = None) -> dict:
    """PUT request to the platform API."""
    url = f"{_base_url()}/api{path}"
    try:
        resp = httpx.put(url, headers=_headers(), json=json_data or {}, timeout=_TIMEOUT)
    except httpx.ConnectError:
        error(f"Cannot connect to {_base_url()} — is the platform running?")
    _check(resp)
    return resp.json()


def delete(path: str) -> None:
    """DELETE request to the platform API."""
    url = f"{_base_url()}/api{path}"
    try:
        resp = httpx.delete(url, headers=_headers(), timeout=_TIMEOUT)
    except httpx.ConnectError:
        error(f"Cannot connect to {_base_url()} — is the platform running?")
    _check(resp)


def stream_sse(path: str):
    """Stream SSE events from the platform API. Yields parsed data strings."""
    url = f"{_base_url()}/api{path}"
    try:
        with httpx.stream(
            "GET", url, headers=_headers(), timeout=httpx.Timeout(None, connect=10.0)
        ) as resp:
            if resp.status_code >= 400:
                resp.read()
                _check(resp)
            for line in resp.iter_lines():
                if line.startswith("data: "):
                    yield line[6:]
                elif line.startswith(": keepalive"):
                    continue
    except httpx.ConnectError:
        error(f"Cannot connect to {_base_url()}")
    except KeyboardInterrupt:
        pass
