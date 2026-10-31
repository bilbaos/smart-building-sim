"""Warstwa HTTP aplikacji - agregacja routerow pod wspolnym prefiksem."""

from fastapi import APIRouter

from app.api import comparisons, simulations
from app.api.buildings import buildings_router, catalog_router
from app.api.catalog import scenarios_router, strategies_router, tariffs_router

api_router = APIRouter()
api_router.include_router(simulations.router)
api_router.include_router(comparisons.router)
api_router.include_router(tariffs_router)
api_router.include_router(scenarios_router)
api_router.include_router(strategies_router)
api_router.include_router(catalog_router)
api_router.include_router(buildings_router)

__all__ = ["api_router"]
