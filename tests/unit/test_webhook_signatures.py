# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Signature checks of the GitHub, Gitea and Linear issue webhooks."""

import hashlib
import hmac
import json
import time

import pytest
from httpx import AsyncClient, Response

from backend.config import settings

SECRET = "topsecret"

GITHUB = ("github", "github_webhook_secret", "X-Hub-Signature-256", "sha256=")
GITEA = ("gitea", "gitea_webhook_secret", "X-Gitea-Signature", "")
LINEAR = ("linear", "linear_webhook_secret", "Linear-Signature", "")


def _raw(age_seconds: int = 0) -> bytes:
    sent_at = int((time.time() - age_seconds) * 1000)
    return json.dumps({"action": "none", "webhookTimestamp": sent_at}).encode()


def _sign(raw: bytes) -> str:
    return hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()


async def _post(client: AsyncClient, name: str, headers: dict, raw: bytes = b"{}") -> Response:
    return await client.post(f"/api/webhooks/{name}", content=raw, headers=headers)


@pytest.mark.parametrize(("name", "setting", "header", "prefix"), [GITHUB, GITEA, LINEAR])
class TestIssueWebhookSignature:
    async def test_right_signature_is_accepted(
        self, client, monkeypatch, name, setting, header, prefix
    ):
        monkeypatch.setattr(settings, setting, SECRET)
        raw = _raw()
        resp = await _post(client, name, {header: prefix + _sign(raw)}, raw)
        assert resp.status_code == 200

    async def test_wrong_signature_is_rejected(
        self, client, monkeypatch, name, setting, header, prefix
    ):
        monkeypatch.setattr(settings, setting, SECRET)
        resp = await _post(client, name, {header: prefix + "0" * 64})
        assert resp.status_code == 401

    async def test_missing_signature_is_rejected_before_the_body_is_parsed(
        self, client, monkeypatch, name, setting, header, prefix
    ):
        monkeypatch.setattr(settings, setting, SECRET)
        resp = await _post(client, name, {}, raw=b"{not json")
        assert resp.status_code == 401

    async def test_unsigned_request_works_without_a_secret(
        self, client, monkeypatch, name, setting, header, prefix
    ):
        monkeypatch.setattr(settings, setting, "")
        resp = await _post(client, name, {})
        assert resp.status_code == 200


@pytest.mark.parametrize("age", [70, -70])
async def test_stale_linear_request_is_rejected(client, monkeypatch, age):
    monkeypatch.setattr(settings, "linear_webhook_secret", SECRET)
    raw = _raw(age)
    resp = await _post(client, "linear", {"Linear-Signature": _sign(raw)}, raw)
    assert resp.status_code == 401


@pytest.mark.parametrize("raw", [b"{}", b'{"webhookTimestamp": "now"}'])
async def test_linear_request_without_a_valid_time_is_rejected(client, monkeypatch, raw):
    monkeypatch.setattr(settings, "linear_webhook_secret", SECRET)
    resp = await _post(client, "linear", {"Linear-Signature": _sign(raw)}, raw)
    assert resp.status_code == 401
