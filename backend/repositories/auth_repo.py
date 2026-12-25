# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Repository for the admin password, login sessions and API tokens."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.auth import ADMIN_ACCOUNT_ID, AdminAccount, AuthToken
from backend.models.local_sessions import LocalTerminalSession
from backend.services.auth.credentials import hash_token, new_token

SESSION_LIFETIME = timedelta(days=30)


class AuthRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def password_hash(self) -> str | None:
        account = await self._session.get(AdminAccount, ADMIN_ACCOUNT_ID)
        return str(account.password_hash) if account else None

    async def set_password_hash(self, password_hash: str) -> list[str]:
        """Store a new password and end all other access. Return the names of the API tokens."""
        names = [str(token.name) for token in await self.list_api_tokens()]
        await self._session.merge(AdminAccount(id=ADMIN_ACCOUNT_ID, password_hash=password_hash))
        await self._session.execute(delete(AuthToken))
        await self._session.commit()
        return names

    async def create_session(self) -> str:
        """Return the cookie value of a new login session."""
        now = datetime.now(UTC)
        await self._session.execute(delete(AuthToken).where(AuthToken.expires_at < now))
        value, _ = await self._create("session", "", now + SESSION_LIFETIME)
        return value

    async def create_api_token(self, name: str) -> tuple[str, AuthToken]:
        """Return the token value, which is not stored, and its row."""
        return await self._create("api", name, None)

    async def create_terminal_token(self, session_id: str) -> str:
        """Return a token for one local terminal; an earlier one of it stops working."""
        await self.delete_terminal_token(session_id)
        value, _ = await self._create("terminal", session_id, None)
        return value

    async def delete_terminal_token(self, session_id: str) -> None:
        await self._session.execute(
            delete(AuthToken).where(AuthToken.kind == "terminal", AuthToken.name == session_id)
        )
        await self._session.commit()

    async def delete_all_terminal_tokens(self) -> None:
        await self._session.execute(delete(AuthToken).where(AuthToken.kind == "terminal"))
        await self._session.commit()

    async def delete_orphaned_terminal_tokens(self) -> None:
        known = select(LocalTerminalSession.session_id)
        await self._session.execute(
            delete(AuthToken).where(AuthToken.kind == "terminal", AuthToken.name.not_in(known))
        )
        await self._session.commit()

    async def _create(
        self, kind: str, name: str, expires_at: datetime | None
    ) -> tuple[str, AuthToken]:
        value = new_token()
        row = AuthToken(kind=kind, name=name, token_hash=hash_token(value), expires_at=expires_at)
        self._session.add(row)
        await self._session.commit()
        await self._session.refresh(row)
        return value, row

    async def is_valid(self, value: str, *kinds: str) -> bool:
        found = await self._session.execute(
            select(AuthToken.id).where(
                AuthToken.kind.in_(kinds),
                AuthToken.token_hash == hash_token(value),
                or_(AuthToken.expires_at.is_(None), AuthToken.expires_at > datetime.now(UTC)),
            )
        )
        return found.scalar_one_or_none() is not None

    async def end_session(self, value: str) -> None:
        await self._session.execute(
            delete(AuthToken).where(
                AuthToken.kind == "session", AuthToken.token_hash == hash_token(value)
            )
        )
        await self._session.commit()

    async def list_api_tokens(self) -> list[AuthToken]:
        rows = await self._session.execute(
            select(AuthToken).where(AuthToken.kind == "api").order_by(AuthToken.id)
        )
        return list(rows.scalars().all())

    async def delete_api_token(self, token_id: int) -> bool:
        token = await self._session.get(AuthToken, token_id)
        if token is None or token.kind != "api":
            return False
        await self._session.delete(token)
        await self._session.commit()
        return True
