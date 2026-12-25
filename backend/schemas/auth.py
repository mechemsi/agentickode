# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Schemas for login and API tokens."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, StringConstraints


class LoginRequest(BaseModel):
    password: str


class AuthStatus(BaseModel):
    logged_in: bool
    auth_disabled: bool


class ApiTokenCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class ApiTokenOut(BaseModel):
    id: int
    name: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ApiTokenCreated(ApiTokenOut):
    token: str
