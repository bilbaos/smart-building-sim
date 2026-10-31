"""Wspolna konfiguracja testow.

Testy nie moga korzystac z produkcyjnej bazy ani z sieci: kazda sesja dostaje wlasny
plik SQLite w katalogu tymczasowym, a pogoda pochodzi z generatora syntetycznego.
Dzieki temu caly zestaw jest deterministyczny i mozliwy do uruchomienia offline.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_simulation_service
from app.catalog.catalog import DeviceCatalog, load_builtin_devices
from app.catalog.composer import compose_all, load_building_specs
from app.core.config import Settings, get_settings
from app.main import create_app
from app.simulation.scenario import ScenarioConfig
from app.storage.database import reset_connections
from app.tariff.provider import TariffProvider
from app.tariff.registry import TariffRegistry, get_tariff_registry

#: Poniedzialek w sezonie grzewczym - dzien roboczy z pelnym zestawem stref taryfowych.
WINTER_START = datetime(2026, 1, 12, 0, 0)
#: Piatek w sezonie letnim - pozwala sprawdzic granice sezonu i prace klimatyzacji.
SUMMER_START = datetime(2026, 8, 7, 0, 0)


@pytest.fixture(scope="session", autouse=True)
def isolated_environment(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Settings]:
    """Podmienia baze danych i wylacza siec dla calej sesji testowej."""
    directory = tmp_path_factory.mktemp("smart-building-sim")
    database = (directory / "test.db").as_posix()

    os.environ["SBS_DATABASE_URL"] = f"sqlite:///{database}"
    os.environ["SBS_ALLOW_NETWORK"] = "false"
    os.environ["SBS_EXPORTS_DIR"] = (directory / "exports").as_posix()

    get_settings.cache_clear()
    reset_connections()
    settings = get_settings()
    settings.ensure_directories()

    yield settings

    for key in ("SBS_DATABASE_URL", "SBS_ALLOW_NETWORK", "SBS_EXPORTS_DIR"):
        os.environ.pop(key, None)
    get_settings.cache_clear()
    reset_connections()


@pytest.fixture(scope="session")
def data_dir(isolated_environment: Settings) -> Path:
    return isolated_environment.data_dir


@pytest.fixture(scope="session")
def catalog(isolated_environment: Settings) -> DeviceCatalog:
    return DeviceCatalog(load_builtin_devices(isolated_environment.catalog_path))


@pytest.fixture(scope="session")
def scenarios(isolated_environment: Settings, catalog: DeviceCatalog) -> dict[str, ScenarioConfig]:
    """Wbudowane budynki zlozone w scenariusze - te same, ktore widzi serwis."""
    return compose_all(load_building_specs(isolated_environment.buildings_dir), catalog)


@pytest.fixture(scope="module")
def client(isolated_environment: Settings) -> Iterator[TestClient]:
    """Klient testowy z wlasnym cyklem zycia aplikacji (lifespan uruchamia baze)."""
    with TestClient(create_app()) as test_client:
        yield test_client
    get_simulation_service.cache_clear()


@pytest.fixture
def scenario(scenarios: dict[str, ScenarioConfig]) -> ScenarioConfig:
    return scenarios["default"]


@pytest.fixture(scope="session")
def tariff_registry(isolated_environment: Settings) -> TariffRegistry:
    return get_tariff_registry()


@pytest.fixture
def tariff(tariff_registry: TariffRegistry) -> TariffProvider:
    return tariff_registry.get("tauron_g13s")
