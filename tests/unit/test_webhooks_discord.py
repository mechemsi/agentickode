# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Tests for the signature check of POST /webhooks/discord."""

import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from httpx import AsyncClient, Response

from backend.config import settings

PING = b'{"type": 1}'
TIMESTAMP = "1700000000"


@pytest.fixture(autouse=True)
def _now(monkeypatch):
    """A time taken on import is stale when the suite before this file takes 5 minutes."""
    monkeypatch.setattr(time, "time", lambda: float(TIMESTAMP))


@pytest.fixture()
def private_key(monkeypatch) -> Ed25519PrivateKey:
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(settings, "discord_public_key", key.public_key().public_bytes_raw().hex())
    return key


async def _post(
    client: AsyncClient, signature: str, raw: bytes = PING, timestamp: str = TIMESTAMP
) -> Response:
    headers = {"X-Signature-Ed25519": signature, "X-Signature-Timestamp": timestamp}
    return await client.post("/api/webhooks/discord", content=raw, headers=headers)


async def test_right_signature_is_accepted(client, private_key):
    signature = private_key.sign(TIMESTAMP.encode() + PING).hex()
    resp = await _post(client, signature)
    assert resp.status_code == 200
    assert resp.json() == {"type": 1}


@pytest.mark.parametrize("signature", ["00" * 64, "abcd", "not hex"])
async def test_wrong_signature_is_rejected(client, private_key, signature):
    assert (await _post(client, signature)).status_code == 401


async def test_signature_covers_the_timestamp(client, private_key):
    signature = private_key.sign(TIMESTAMP.encode() + PING).hex()
    assert (await _post(client, signature, timestamp=str(int(TIMESTAMP) + 1))).status_code == 401


@pytest.mark.parametrize("age", [-310, 310])
async def test_stale_request_is_rejected(client, private_key, age):
    timestamp = str(int(time.time()) + age)
    signature = private_key.sign(timestamp.encode() + PING).hex()
    assert (await _post(client, signature, timestamp=timestamp)).status_code == 401


@pytest.mark.parametrize("timestamp", ["", "soon", "nan"])
async def test_request_without_a_valid_time_is_rejected(client, private_key, timestamp):
    signature = private_key.sign(timestamp.encode() + PING).hex()
    assert (await _post(client, signature, timestamp=timestamp)).status_code == 401


async def test_missing_signature_is_rejected_before_the_body_is_parsed(client, private_key):
    resp = await client.post("/api/webhooks/discord", content=b"{not json")
    assert resp.status_code == 401


async def test_malformed_public_key_rejects_requests(client, private_key, monkeypatch):
    signature = private_key.sign(TIMESTAMP.encode() + PING).hex()
    monkeypatch.setattr(settings, "discord_public_key", "not hex")
    assert (await _post(client, signature)).status_code == 401


async def test_unsigned_request_works_without_a_public_key(client, monkeypatch):
    monkeypatch.setattr(settings, "discord_public_key", "")
    resp = await client.post("/api/webhooks/discord", content=PING)
    assert resp.status_code == 200
