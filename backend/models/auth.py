# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Who may use the API: the one admin password, login sessions and API tokens."""

from sqlalchemy import Column, DateTime, Integer, Text, func

from backend.models.base import Base

ADMIN_ACCOUNT_ID = 1


class AdminAccount(Base):
    """The admin password, as a salted hash. Holds a single row."""

    __tablename__ = "admin_account"

    id = Column(Integer, primary_key=True)
    password_hash = Column(Text, nullable=False)


class AuthToken(Base):
    """A login session (cookie) or a token (Bearer header); only its hash is stored."""

    __tablename__ = "auth_tokens"

    id = Column(Integer, primary_key=True, autoincrement=True)
    kind = Column(Text, nullable=False)  # "session", "api", or "terminal" (name: its session id)
    name = Column(Text, nullable=False, default="")
    token_hash = Column(Text, nullable=False, unique=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at = Column(DateTime(timezone=True), nullable=True)  # NULL: valid until deleted
