"""Punkt wejscia aplikacji FastAPI."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api import api_router
from app.api.deps import get_auth_service, get_simulation_service, get_tariff_service
from app.auth.errors import (
    AccessDeniedError,
    AuthError,
    CsrfError,
    InvalidCredentialsError,
    NotAuthenticatedError,
    RateLimitedError,
    ResourceNotFoundError,
)
from app.core.config import get_settings
from app.services.guest_store import GuestLimitError
from app.storage.database import init_database
from app.ws import websocket_router

DESCRIPTION = """
Symulator energooszczednego inteligentnego budynku dla taryf wielostrefowych.

Aplikacja przelicza rownolegle dwa scenariusze na identycznych danych wejsciowych -
bez optymalizacji i z optymalizacja - a nastepnie porownuje koszt, cene srednioważona,
moc szczytowa, slad weglowy i naruszenia komfortu.

Dostep: konto uzytkownika, konto administratora albo sesja goscia (``POST
/api/auth/guest``) - dane goscia zyja tylko w pamieci serwera.
"""

AUTH_ERROR_STATUS: tuple[tuple[type[AuthError], int], ...] = (
    (NotAuthenticatedError, status.HTTP_401_UNAUTHORIZED),
    (InvalidCredentialsError, status.HTTP_401_UNAUTHORIZED),
    (CsrfError, status.HTTP_403_FORBIDDEN),
    (AccessDeniedError, status.HTTP_403_FORBIDDEN),
    (ResourceNotFoundError, status.HTTP_404_NOT_FOUND),
    (RateLimitedError, status.HTTP_429_TOO_MANY_REQUESTS),
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    settings.ensure_directories()
    init_database()
    get_tariff_service().reload()
    get_auth_service().sessions.purge_expired()
    yield
    await get_simulation_service().shutdown()


async def auth_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    code = next(
        (code for kind, code in AUTH_ERROR_STATUS if isinstance(exc, kind)),
        status.HTTP_403_FORBIDDEN,
    )
    headers = {"Retry-After": str(exc.retry_after_s)} if isinstance(exc, RateLimitedError) else None
    return JSONResponse({"detail": str(exc)}, status_code=code, headers=headers)


async def guest_limit_handler(_request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse({"detail": str(exc)}, status_code=status.HTTP_409_CONFLICT)


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        description=DESCRIPTION,
        version="0.2.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_exception_handler(AuthError, auth_error_handler)
    app.add_exception_handler(GuestLimitError, guest_limit_handler)

    app.include_router(api_router, prefix=settings.api_prefix)
    app.include_router(websocket_router)

    @app.get("/health", tags=["diagnostyka"])
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "app": settings.app_name,
            "api_prefix": settings.api_prefix,
        }

    return app


app = create_app()
