# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Store worker user passwords encrypted, or not at all.

Without ENCRYPTION_KEY the encryption service uses a key that is gone after a restart, so a
value encrypted with it would be lost without a sign.
"""

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import settings
from backend.repositories.workspace_server_repo import WorkspaceServerRepository
from backend.services.encryption import encrypt_value

logger = logging.getLogger("agentickode.worker_password")

NOT_STORED = (
    "The password is set on the server, but AgenticKode did not store it: ENCRYPTION_KEY is empty."
)


def password_columns(password: str) -> dict[str, str | None]:
    """The columns to update when the password on the server becomes this one."""
    encrypted = encrypt_value(password) if settings.encryption_key else None
    return {"worker_user_password": None, "worker_user_password_enc": encrypted}


async def encrypt_stored_passwords(db: AsyncSession) -> None:
    """Startup: encrypt what older versions stored as plain text."""
    repo = WorkspaceServerRepository(db)
    servers = await repo.list_with_plain_password()
    if not servers:
        return
    if not settings.encryption_key:
        logger.warning(
            "%d worker user password(s) are stored unencrypted. Set ENCRYPTION_KEY and restart "
            "to encrypt them. Servers: %s",
            len(servers),
            ", ".join(str(server.name) for server in servers),
        )
        return
    try:
        encrypt_value("")
    except ValueError:
        logger.error("ENCRYPTION_KEY is not a valid key: stored passwords stay unencrypted.")
        return
    for server in servers:
        await repo.update(server, password_columns(str(server.worker_user_password)))
    logger.info("Encrypted %d stored worker user password(s).", len(servers))
