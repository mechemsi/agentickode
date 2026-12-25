# Copyright (c) 2026 Mechemsi. All rights reserved.
# Licensed under AGPLv3. See LICENSE file.
# Commercial licensing: info@mechemsi.com

"""Login, logout and API tokens."""

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import settings
from backend.database import get_db
from backend.repositories.auth_repo import SESSION_LIFETIME, AuthRepository
from backend.schemas.auth import (
    ApiTokenCreate,
    ApiTokenCreated,
    ApiTokenOut,
    AuthStatus,
    LoginRequest,
)
from backend.services.auth.access import SESSION_COOKIE, client_address, is_logged_in
from backend.services.auth.credentials import verify_password
from backend.services.auth.login_limiter import login_limiter

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/status", response_model=AuthStatus)
async def auth_status(request: Request) -> AuthStatus:
    return AuthStatus(logged_in=await is_logged_in(request), auth_disabled=settings.auth_disabled)


@router.post("/login", status_code=204)
async def login(
    body: LoginRequest, request: Request, response: Response, db: AsyncSession = Depends(get_db)
) -> None:
    address = await client_address(request)
    wait = login_limiter.seconds_to_wait(address)
    if wait:
        raise HTTPException(
            429,
            f"Too many wrong passwords. Try again in {wait} seconds.",
            headers={"Retry-After": str(wait)},
        )
    # Counted before the check, so that parallel guesses cannot slip past the limit.
    login_limiter.record_failure(address)
    repo = AuthRepository(db)
    stored = await repo.password_hash()
    if stored is None or not await asyncio.to_thread(verify_password, body.password, stored):
        raise HTTPException(403, "Wrong password.")
    login_limiter.reset(address)

    is_https = "https" in (request.url.scheme, request.headers.get("x-forwarded-proto"))
    response.set_cookie(
        SESSION_COOKIE,
        await repo.create_session(),
        max_age=int(SESSION_LIFETIME.total_seconds()),
        httponly=True,
        samesite="strict",
        secure=is_https,
    )


@router.post("/logout", status_code=204)
async def logout(request: Request, response: Response, db: AsyncSession = Depends(get_db)) -> None:
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie:
        await AuthRepository(db).end_session(cookie)
    response.delete_cookie(SESSION_COOKIE, httponly=True, samesite="strict")


@router.get("/tokens", response_model=list[ApiTokenOut])
async def list_tokens(db: AsyncSession = Depends(get_db)):
    return await AuthRepository(db).list_api_tokens()


@router.post("/tokens", response_model=ApiTokenCreated, status_code=201)
async def create_token(body: ApiTokenCreate, db: AsyncSession = Depends(get_db)) -> ApiTokenCreated:
    if settings.auth_disabled:
        raise HTTPException(409, "The login is switched off, so no token is needed or made.")
    value, row = await AuthRepository(db).create_api_token(body.name)
    return ApiTokenCreated(id=row.id, name=row.name, created_at=row.created_at, token=value)


@router.delete("/tokens/{token_id}", status_code=204)
async def delete_token(token_id: int, db: AsyncSession = Depends(get_db)) -> None:
    if not await AuthRepository(db).delete_api_token(token_id):
        raise HTTPException(404, "API token not found")
