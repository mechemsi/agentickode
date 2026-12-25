# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Startup: make sure there is an admin password."""

import asyncio
import logging
import secrets

from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import Settings
from backend.repositories.auth_repo import AuthRepository
from backend.services.auth.credentials import hash_password, verify_password

logger = logging.getLogger("agentickode.auth")

_MIN_LENGTH = 12


async def ensure_admin_password(db: AsyncSession, settings: Settings) -> None:
    """Take ADMIN_PASSWORD, keep the stored password, or make one and log it once."""
    repo = AuthRepository(db)
    if settings.auth_disabled:
        logger.warning(
            "AUTH_DISABLED is set: anyone who can reach this server can use it, "
            "including running commands on your workspace servers."
        )
        await repo.delete_all_terminal_tokens()
        return

    stored = await repo.password_hash()
    wanted = settings.admin_password
    if wanted:
        if len(wanted) < _MIN_LENGTH:
            raise RuntimeError(
                f"AgenticKode does not start: ADMIN_PASSWORD needs at least {_MIN_LENGTH} "
                "characters. Set a longer one in .env, or leave it empty to keep the present "
                "password (or get one made at the first start), then recreate the backend "
                "container."
            )
        if stored is None or not await asyncio.to_thread(verify_password, wanted, stored):
            removed = await repo.set_password_hash(await asyncio.to_thread(hash_password, wanted))
            logger.info("The admin password is now the one in ADMIN_PASSWORD.")
            if removed:
                logger.warning(
                    "The new admin password removed these API tokens, make new ones: %s",
                    ", ".join(removed),
                )
    elif stored is None:
        generated = secrets.token_urlsafe(18)
        await repo.set_password_hash(await asyncio.to_thread(hash_password, generated))
        logger.warning(
            "AgenticKode now has a login. Admin password (shown only this once): %s  "
            "To choose your own, set ADMIN_PASSWORD in .env and recreate the backend container.",
            generated,
        )
