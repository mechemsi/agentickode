# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Send a signed Plane webhook to the test client."""

import hashlib
import hmac
import json
from unittest.mock import patch

from httpx import AsyncClient, Response

from backend.config import settings

_SECRET = "topsecret"


async def post_plane_webhook(client: AsyncClient, payload: dict) -> Response:
    raw = json.dumps(payload).encode()
    signature = hmac.new(_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    with patch.object(settings, "plane_webhook_secret", _SECRET):
        return await client.post(
            "/api/webhooks/plane", content=raw, headers={"X-Plane-Signature": signature}
        )
