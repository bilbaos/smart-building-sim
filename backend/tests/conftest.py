"""Wspolna konfiguracja testow.

Testy nie moga korzystac z produkcyjnej bazy ani z sieci: kazda sesja dostaje wlasny
plik SQLite w katalogu tymczasowym (schemat tworza migracje, jak w produkcji), a pogoda
pochodzi z generatora syntetycznego. Dzieki temu caly zestaw jest deterministyczny
i mozliwy do uruchomienia offline.

Dane konta administratora sa ustawiane w zmiennych srodowiskowych tylko na czas testow.
"""

from __future__ import annotations

import itertools
import os
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.api.deps import reset_services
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

API = "/api"
CSRF_HEADER = "X-CSRF-Token"
ADMIN_LOGIN = "admin"
ADMIN_PASSWORD = "Testowe-Haslo-Szefa-42"
#: Haslo spelniajace polityke - wspolne dla kont zakladanych w testach.
USER_PASSWORD = "Mocne-Haslo-Testowe-7"

TEST_ENVIRONMENT = {
    "SBS_ALLOW_NETWORK": "false",
    "SBS_ADMIN_LOGIN": ADMIN_LOGIN,
    "SBS_ADMIN_PASSWORD": ADMIN_PASSWORD,
    # Wszystkie konta testowe zakladane sa z jednego adresu klienta testowego.
    "SBS_SIGNUP_MAX_PER_WINDOW": "100000",
}

_login_numbers = itertools.count(1)


def unique_login(prefix: str = "user") -> str:
    return f"{prefix}{next(_login_numbers):04d}"


def start_session(client: TestClient, path: str, payload: dict[str, Any] | None = None) -> Any:
    """Zaklada sesje (``register``/``login``/``guest``) i ustawia token CSRF klienta."""
    response = client.post(f"{API}/auth/{path}", json=payload, headers={CSRF_HEADER: "nowa"})
    assert response.status_code in (200, 201), response.text
    me = response.json()
    client.headers[CSRF_HEADER] = me["csrf_token"]
    return me


@pytest.fixture(scope="session", autouse=True)
def isolated_environment(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Settings]:
    """Podmienia baze danych i wylacza siec dla calej sesji testowej."""
    directory = tmp_path_factory.mktemp("smart-building-sim")
    database = (directory / "test.db").as_posix()
    environment = {
        **TEST_ENVIRONMENT,
        "SBS_DATABASE_URL": f"sqlite:///{database}",
        "SBS_EXPORTS_DIR": (directory / "exports").as_posix(),
        "SBS_LEGACY_DATABASE_PATH": (directory / "legacy.db").as_posix(),
    }
    os.environ.update(environment)

    get_settings.cache_clear()
    reset_connections()
    reset_services()
    settings = get_settings()
    settings.ensure_directories()

    yield settings

    for key in environment:
        os.environ.pop(key, None)
    get_settings.cache_clear()
    reset_connections()
    reset_services()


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
    """Zalogowany uzytkownik z wlasnym cyklem zycia aplikacji (lifespan uruchamia baze).

    Tylko ten klient utrzymuje petle zdarzen miedzy zadaniami, wiec przebiegi na zywo
    testuje sie przez niego; pozostali klienci dziela te sama aplikacje.
    """
    reset_services()
    with TestClient(create_app()) as test_client:
        start_session(test_client, "register", {"login": unique_login(), "password": USER_PASSWORD})
        yield test_client
    reset_services()


@pytest.fixture(scope="module")
def new_client(client: TestClient) -> Callable[[], TestClient]:
    """Fabryka klientow bez sesji, podlaczonych do tej samej aplikacji co ``client``."""

    def factory() -> TestClient:
        return TestClient(client.app)

    return factory


@pytest.fixture(scope="module")
def make_user(new_client: Callable[[], TestClient]) -> Callable[[], TestClient]:
    """Fabryka klientow zalogowanych jako nowe, osobne konta uzytkownikow."""

    def factory() -> TestClient:
        user = new_client()
        start_session(user, "register", {"login": unique_login(), "password": USER_PASSWORD})
        return user

    return factory


@pytest.fixture(scope="module")
def make_guest(new_client: Callable[[], TestClient]) -> Callable[[], TestClient]:
    def factory() -> TestClient:
        guest = new_client()
        start_session(guest, "guest")
        return guest

    return factory


@pytest.fixture(scope="module")
def admin_client(new_client: Callable[[], TestClient]) -> TestClient:
    admin = new_client()
    start_session(admin, "login", {"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD})
    return admin


@pytest.fixture(scope="module")
def guest_client(make_guest: Callable[[], TestClient]) -> TestClient:
    return make_guest()


@pytest.fixture
def scenario(scenarios: dict[str, ScenarioConfig]) -> ScenarioConfig:
    return scenarios["default"]


@pytest.fixture(scope="session")
def tariff_registry(isolated_environment: Settings) -> TariffRegistry:
    return get_tariff_registry()


@pytest.fixture
def tariff(tariff_registry: TariffRegistry) -> TariffProvider:
    return tariff_registry.get("tauron_g13s")
