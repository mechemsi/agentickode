# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""The token AgenticKode uses for its own API. Agents and terminals never get it.

docker-entrypoint.sh makes a new one at every container start. It leaves the process
environment as soon as it is read, so that child processes do not inherit it.
"""

import os
from functools import cache

from backend.services.auth.credentials import new_token

# Not the name below: that one holds a token a user made and may delete.
INTERNAL_TOKEN_ENV = "AGENTICKODE_INTERNAL_TOKEN"
# What agents, the skills and the command line tool read
AGENT_TOKEN_ENV = "AGENTICKODE_TOKEN"


@cache
def internal_token() -> str:
    return os.environ.pop(INTERNAL_TOKEN_ENV, "") or new_token()


def internal_auth_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {internal_token()}"}
