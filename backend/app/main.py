"""Punkt wejscia aplikacji FastAPI."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import api_router
from app.api.deps import get_simulation_service
from app.core.config import get_settings
from app.storage.database import init_database
from app.ws import websocket_router

DESCRIPTION = """
Symulator energooszczednego inteligentnego budynku dla taryfy TAURON Tanie Godziny (G13s).

Aplikacja przelicza rownolegle dwa scenariusze na identycznych danych wejsciowych -
bez optymalizacji i z optymalizacja - a nastepnie porownuje koszt, cene srednioważona,
moc szczytowa, slad weglowy i naruszenia komfortu.
"""


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    settings.ensure_directories()
    init_database()
    yield
    await get_simulation_service().shutdown()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        description=DESCRIPTION,
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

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
