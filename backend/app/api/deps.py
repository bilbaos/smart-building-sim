"""Zaleznosci wspoldzielone przez routery API."""

from __future__ import annotations

from functools import lru_cache

from app.services.simulation_service import SimulationService
from app.storage.repository import SimulationRepository
from app.tariff.registry import TariffRegistry, get_tariff_registry


@lru_cache(maxsize=1)
def get_simulation_service() -> SimulationService:
    """Serwis symulacji zyje przez caly czas dzialania aplikacji.

    Trzyma rejestr przebiegow uruchomionych na zywo, wiec musi byc pojedyncza
    instancja wspolna dla wszystkich zapytan.
    """
    return SimulationService()


def get_repository() -> SimulationRepository:
    return get_simulation_service().repository


def get_tariffs() -> TariffRegistry:
    return get_tariff_registry()
