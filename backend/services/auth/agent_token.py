# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""A token for one chat message. It may do what the token of a terminal may."""

from backend import database
from backend.config import settings
from backend.repositories.auth_repo import AuthRepository


async def make_agent_token(name: str) -> str:
    if settings.auth_disabled:  # else it would stay valid when the login is on again
        return ""
    async with database.async_session() as session:
        return await AuthRepository(session).create_terminal_token(name)


async def remove_agent_token(name: str) -> None:
    """Tokens left over after a crash are removed at the next start."""
    async with database.async_session() as session:
        await AuthRepository(session).delete_terminal_token(name)
