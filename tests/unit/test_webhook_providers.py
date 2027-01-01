# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Signature or token checks of the webhooks that are off until a secret is set."""

import base64
import hashlib
import hmac
import logging
import time
from collections.abc import Callable
from typing import NamedTuple

import pytest

from backend.config import settings

RAW = b'{"action": "none"}'
SECRET = "topsecret"
SIGNING_KEY = b"0123456789abcdef0123456789abcdef"
SIGNING_TOKEN = "whsec_" + base64.b64encode(SIGNING_KEY).decode()


def _hex(message: bytes) -> str:
    return hmac.new(SECRET.encode(), message, hashlib.sha256).hexdigest()


def _now(offset: int = 0) -> str:
    return str(int(time.time()) + offset)


def _gitlab_signed(timestamp: str) -> dict[str, str]:
    digest = hmac.new(SIGNING_KEY, f"id-1.{timestamp}.".encode() + RAW, hashlib.sha256).digest()
    return {
        "webhook-id": "id-1",
        "webhook-timestamp": timestamp,
        "webhook-signature": "v1,b3RoZXI= v1," + base64.b64encode(digest).decode(),
    }


def _grafana_signed(timestamp: str) -> dict[str, str]:
    return {
        "X-Grafana-Alerting-Timestamp": timestamp,
        "X-Grafana-Alerting-Signature": _hex(f"{timestamp}:".encode() + RAW),
    }


class Provider(NamedTuple):
    name: str
    secret: str
    right: Callable[[], dict[str, str]]
    wrong: dict[str, str]


BAD_HEX = "0" * 64
PROVIDERS = {
    "plane": Provider(
        "plane",
        SECRET,
        lambda: {"X-Plane-Signature": _hex(RAW)},
        {"X-Plane-Signature": BAD_HEX},
    ),
    "sentry": Provider(
        "sentry",
        SECRET,
        lambda: {"Sentry-Hook-Signature": _hex(RAW)},
        {"Sentry-Hook-Signature": BAD_HEX},
    ),
    "datadog": Provider(
        "datadog",
        SECRET,
        lambda: {"X-AgenticKode-Token": SECRET},
        {"X-AgenticKode-Token": "wrong"},
    ),
    "grafana": Provider(
        "grafana",
        SECRET,
        lambda: {"X-Grafana-Alerting-Signature": _hex(RAW)},
        {"X-Grafana-Alerting-Signature": BAD_HEX},
    ),
    "grafana-with-timestamp": Provider(
        "grafana",
        SECRET,
        lambda: _grafana_signed(_now()),
        {"X-Grafana-Alerting-Timestamp": _now(), "X-Grafana-Alerting-Signature": _hex(RAW)},
    ),
    "pagerduty": Provider(
        "pagerduty",
        SECRET,
        lambda: {"X-PagerDuty-Signature": f"v1={BAD_HEX},v1={_hex(RAW)}"},
        {"X-PagerDuty-Signature": f"v1={BAD_HEX},v2={_hex(RAW)}"},
    ),
    "gitlab-secret-token": Provider(
        "gitlab",
        SECRET,
        lambda: {"X-Gitlab-Token": SECRET},
        {"X-Gitlab-Token": "wr\u00f6ng"},
    ),
    "gitlab-signing-token": Provider(
        "gitlab",
        SIGNING_TOKEN,
        lambda: _gitlab_signed(_now()),
        {"webhook-id": "id-2", "webhook-timestamp": _now(), "webhook-signature": "v1,b3RoZXI="},
    ),
    "notion-automation": Provider(
        "notion",
        SECRET,
        lambda: {"X-AgenticKode-Token": SECRET},
        {"X-AgenticKode-Token": "wrong"},
    ),
    "notion-subscription": Provider(
        "notion",
        SECRET,
        lambda: {"X-Notion-Signature": "sha256=" + _hex(RAW)},
        {"X-Notion-Signature": "sha256=" + BAD_HEX},
    ),
}


@pytest.fixture(params=PROVIDERS.values(), ids=PROVIDERS.keys())
def provider(request, monkeypatch) -> Provider:
    monkeypatch.setattr(settings, f"{request.param.name}_webhook_secret", request.param.secret)
    return request.param


async def _post(client, name: str, headers: dict[str, str], raw: bytes = RAW):
    encoded = {key: value.encode("latin-1") for key, value in headers.items()}
    return await client.post(f"/api/webhooks/{name}", content=raw, headers=encoded)


async def test_right_proof_is_accepted(client, provider):
    resp = await _post(client, provider.name, provider.right())
    assert resp.status_code == 200
    assert resp.json()["status"] == "ignored"


async def test_wrong_proof_is_rejected(client, provider):
    assert (await _post(client, provider.name, provider.wrong)).status_code == 401


async def test_missing_proof_is_rejected_before_the_body_is_parsed(client, provider):
    assert (await _post(client, provider.name, {}, raw=b"{not json")).status_code == 401


async def test_refused_and_logged_without_a_secret(client, provider, monkeypatch, caplog):
    setting = f"{provider.name}_webhook_secret"
    monkeypatch.setattr(settings, setting, "")
    with caplog.at_level(logging.ERROR, logger="agentickode.webhooks"):
        resp = await _post(client, provider.name, provider.right())
    assert resp.status_code == 503
    assert setting.upper() in caplog.text


@pytest.mark.parametrize("age", [-310, 310])
async def test_stale_gitlab_signature_is_rejected(client, monkeypatch, age):
    monkeypatch.setattr(settings, "gitlab_webhook_secret", SIGNING_TOKEN)
    resp = await _post(client, "gitlab", _gitlab_signed(_now(age)))
    assert resp.status_code == 401


async def test_malformed_gitlab_signing_token_rejects_requests(client, monkeypatch):
    monkeypatch.setattr(settings, "gitlab_webhook_secret", "whsec_not base64")
    assert (await _post(client, "gitlab", _gitlab_signed(_now()))).status_code == 401


@pytest.mark.parametrize("age", [-310, 310])
async def test_stale_grafana_signature_is_rejected(client, monkeypatch, age):
    monkeypatch.setattr(settings, "grafana_webhook_secret", SECRET)
    resp = await _post(client, "grafana", _grafana_signed(_now(age)))
    assert resp.status_code == 401


async def test_notion_handshake_needs_proof_once_the_secret_is_set(client, monkeypatch):
    monkeypatch.setattr(settings, "notion_webhook_secret", SECRET)
    resp = await _post(client, "notion", {}, raw=b'{"verification_token": "t"}')
    assert resp.status_code == 401
