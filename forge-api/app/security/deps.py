"""FastAPI dependencies for authentication and request context."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.db import get_db
from app.core.errors import Unauthorized
from app.models import User, UserSession
from app.services.auth import ClientInfo, resolve_session


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def client_info(request: Request) -> ClientInfo:
    settings: Settings = request.app.state.settings
    ip = request.client.host if request.client else None
    # Only trust X-Forwarded-For when the direct peer is our own local proxy (Next.js).
    if ip in settings.trusted_proxies:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            ip = forwarded.split(",")[0].strip()[:45] or ip
    return ClientInfo(ip=ip, user_agent=request.headers.get("user-agent"))


@dataclass(frozen=True)
class CurrentSession:
    user: User
    session: UserSession


async def current_session(request: Request, db: Annotated[AsyncSession, Depends(get_db)]) -> CurrentSession:
    settings: Settings = request.app.state.settings
    token = request.cookies.get(settings.session_cookie_name)
    if not token or len(token) > 128:
        raise Unauthorized("Not authenticated")
    found = await resolve_session(db, token)
    if found is None:
        raise Unauthorized("Session expired or invalid")
    session, user = found
    return CurrentSession(user=user, session=session)


async def current_user(cs: Annotated[CurrentSession, Depends(current_session)]) -> User:
    return cs.user


DB = Annotated[AsyncSession, Depends(get_db)]
CurrentUser = Annotated[User, Depends(current_user)]
Client = Annotated[ClientInfo, Depends(client_info)]
AppSettings = Annotated[Settings, Depends(get_settings_dep)]
