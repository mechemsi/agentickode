# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""How each platform proves that a webhook request is its own.

Every function takes the configured secret, the raw body and the request
headers, and returns True only for a request that carries a valid proof.
"""

import base64
import hashlib
import hmac
from collections.abc import Callable, Mapping

from backend.services.webhook_security import (
    is_fresh,
    verify_hmac_sha256,
    verify_shared_secret,
)

WebhookCheck = Callable[[str, bytes, Mapping[str, str]], bool]

# For platforms that do not sign their requests but can send a custom header.
TOKEN_HEADER = "X-AgenticKode-Token"

_MAX_AGE_SECONDS = 300
_GITLAB_SIGNING_TOKEN_PREFIX = "whsec_"


def check_plane(secret: str, raw: bytes, headers: Mapping[str, str]) -> bool:
    return verify_hmac_sha256(secret, raw, headers.get("X-Plane-Signature"))


def check_sentry(secret: str, raw: bytes, headers: Mapping[str, str]) -> bool:
    return verify_hmac_sha256(secret, raw, headers.get("Sentry-Hook-Signature"))


def check_datadog(secret: str, raw: bytes, headers: Mapping[str, str]) -> bool:
    return verify_shared_secret(secret, headers.get(TOKEN_HEADER))


def check_notion(secret: str, raw: bytes, headers: Mapping[str, str]) -> bool:
    """Database automations send a custom header, API subscriptions a signature."""
    return verify_shared_secret(secret, headers.get(TOKEN_HEADER)) or verify_hmac_sha256(
        secret, raw, headers.get("X-Notion-Signature")
    )


def check_grafana(secret: str, raw: bytes, headers: Mapping[str, str]) -> bool:
    """The timestamp is optional in Grafana; when sent, it is part of the signature."""
    signature = headers.get("X-Grafana-Alerting-Signature")
    timestamp = headers.get("X-Grafana-Alerting-Timestamp")
    if timestamp is None:
        return verify_hmac_sha256(secret, raw, signature)
    return is_fresh(timestamp, _MAX_AGE_SECONDS) and verify_hmac_sha256(
        secret, timestamp.encode() + b":" + raw, signature
    )


def check_pagerduty(secret: str, raw: bytes, headers: Mapping[str, str]) -> bool:
    """The header lists one ``v1=`` signature per active secret, comma-separated."""
    candidates = [part.strip() for part in headers.get("X-PagerDuty-Signature", "").split(",")]
    return any(
        verify_hmac_sha256(secret, raw, candidate)
        for candidate in candidates
        if candidate.startswith("v1=")
    )


def check_gitlab(secret: str, raw: bytes, headers: Mapping[str, str]) -> bool:
    """A ``whsec_`` value is a GitLab signing token, anything else a secret token."""
    if not secret.startswith(_GITLAB_SIGNING_TOKEN_PREFIX):
        return verify_shared_secret(secret, headers.get("X-Gitlab-Token"))
    timestamp = headers.get("webhook-timestamp", "")
    if not is_fresh(timestamp, _MAX_AGE_SECONDS):
        return False
    try:
        key = base64.b64decode(secret.removeprefix(_GITLAB_SIGNING_TOKEN_PREFIX), validate=True)
    except ValueError:
        return False
    message = f"{headers.get('webhook-id', '')}.{timestamp}.".encode() + raw
    digest = hmac.new(key, message, hashlib.sha256).digest()
    expected = "v1," + base64.b64encode(digest).decode()
    return any(
        verify_shared_secret(expected, candidate)
        for candidate in headers.get("webhook-signature", "").split(" ")
    )
