"""Warstwa HTTP aplikacji - agregacja routerow pod wspolnym prefiksem.

Wszystko poza ``/auth`` wymaga sesji (konto albo gosc): zaleznosc ``get_principal``
jest dolaczana na poziomie routerow, wiec nowy endpoint nie moze jej pominac.
"""

from fastapi import APIRouter, Depends

from app.api import admin, auth, comparisons, simulations
from app.api.buildings import buildings_router, catalog_router
from app.api.catalog import scenarios_router, strategies_router, tariffs_router
from app.api.deps import get_principal

PROTECTED = [Depends(get_principal)]

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(simulations.router, dependencies=PROTECTED)
api_router.include_router(comparisons.router, dependencies=PROTECTED)
api_router.include_router(tariffs_router, dependencies=PROTECTED)
api_router.include_router(scenarios_router, dependencies=PROTECTED)
api_router.include_router(strategies_router, dependencies=PROTECTED)
api_router.include_router(catalog_router, dependencies=PROTECTED)
api_router.include_router(buildings_router, dependencies=PROTECTED)
api_router.include_router(admin.router, dependencies=PROTECTED)

__all__ = ["api_router"]
