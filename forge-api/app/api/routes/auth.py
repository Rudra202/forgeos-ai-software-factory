from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from app.core.config import Settings
from app.schemas.auth import LoginRequest, RegisterRequest, UserOut
from app.security.deps import DB, AppSettings, Client, CurrentSession, CurrentUser, current_session
from app.services import auth as service

router = APIRouter(prefix="/auth", tags=["auth"])


def _set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        settings.session_cookie_name,
        token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def _clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        settings.session_cookie_name, path="/", httponly=True, secure=settings.cookie_secure, samesite="lax"
    )


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest, response: Response, db: DB, client: Client, settings: AppSettings) -> UserOut:
    result = await service.register(
        db, email=body.email, password=body.password, display_name=body.display_name, client=client, settings=settings
    )
    _set_session_cookie(response, result.token, settings)
    return UserOut.model_validate(result.user)


@router.post("/login", response_model=UserOut)
async def login(
    body: LoginRequest, request: Request, response: Response, db: DB, client: Client, settings: AppSettings
) -> UserOut:
    result = await service.login(
        db, email=body.email, password=body.password, client=client, settings=settings,
        limiter=request.app.state.login_limiter,
    )
    _set_session_cookie(response, result.token, settings)
    return UserOut.model_validate(result.user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    cs: Annotated[CurrentSession, Depends(current_session)], db: DB, client: Client, settings: AppSettings
) -> Response:
    await service.logout(db, session=cs.session, user=cs.user, client=client)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_session_cookie(response, settings)
    return response


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all(user: CurrentUser, db: DB, client: Client, settings: AppSettings) -> Response:
    await service.logout_all(db, user=user, client=client)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_session_cookie(response, settings)
    return response


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> UserOut:
    return UserOut.model_validate(user)
