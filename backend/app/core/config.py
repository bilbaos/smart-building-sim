"""Konfiguracja aplikacji.

Wszystkie sciezki sa wyprowadzane z katalogu ``backend/``, dzieki czemu aplikacja
dziala tak samo uruchomiona lokalnie, jak i w kontenerze.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]

_POSTGRES_SCHEMES = ("postgres://", "postgresql://")


def normalize_database_url(url: str) -> str:
    """Adres PostgreSQL od dostawcy (``postgresql://...``) ze sterownikiem psycopg 3.

    Bez jawnego sterownika SQLAlchemy siega po psycopg2, ktorego projekt nie instaluje.
    """
    for scheme in _POSTGRES_SCHEMES:
        if url.startswith(scheme):
            return "postgresql+psycopg://" + url[len(scheme) :]
    return url


class Settings(BaseSettings):
    """Ustawienia czytane ze zmiennych srodowiskowych z prefiksem ``SBS_``."""

    model_config = SettingsConfigDict(env_prefix="SBS_", env_file=".env", extra="ignore")

    app_name: str = "Smart Building Energy Simulator"
    api_prefix: str = "/api"

    base_dir: Path = BASE_DIR
    data_dir: Path = BASE_DIR / "data"
    exports_dir: Path = BASE_DIR / "exports"

    # SQLite wystarcza dla jednego procesu serwera; schemat i zapytania sa przenosne,
    # wiec PostgreSQL to tylko inny adres, np. ``postgresql://uzytkownik:haslo@host/baza``.
    # Dane z istniejacej bazy przenosi ``scripts/copy_database.py``.
    database_url: str = f"sqlite:///{(BASE_DIR / 'data' / 'smart_building.db').as_posix()}"
    # Baza sprzed wprowadzenia kont - zrodlo jednorazowego importu (scripts/migrate_legacy.py).
    legacy_database_path: Path = BASE_DIR / "data" / "simulations.db"
    # Przy starcie: migracje Alembic do najnowszej rewizji i zasianie danych domyslnych.
    auto_migrate: bool = True

    # Pierwsze konto administratora - tylko ze zmiennych srodowiskowych.
    admin_login: str | None = None
    admin_password: SecretStr | None = None

    session_cookie_name: str = "sbs_session"
    # Token CSRF przychodzi w odpowiedzi /api/auth/me, a wraca w tym naglowku.
    csrf_header_name: str = "X-CSRF-Token"
    # Wlacz za HTTPS (np. Codespaces, produkcja) - ciasteczka nie pojda wtedy po HTTP.
    cookie_secure: bool = False
    session_ttl_hours: int = 168

    # Sesja goscia zyje w pamieci serwera i wygasa po okresie bezczynnosci.
    guest_idle_minutes: int = 120
    guest_max_sessions: int = 500
    guest_max_runs: int = 40
    guest_max_items: int = 50

    # Limit nieudanych logowan w oknie czasowym (na login i na adres IP).
    login_max_failures: int = 5
    login_window_seconds: int = 900
    # Limit zakladania kont i sesji goscia z jednego adresu IP.
    signup_max_per_window: int = 20
    signup_window_seconds: int = 3600

    # Puste - bez sprawdzania naglowka Origin (ciasteczko SameSite=Lax i tak nie
    # trafia do polaczen z obcych stron).
    ws_allowed_origins: list[str] = []

    # Gdy False, klient pogody nie probuje polaczen sieciowych i od razu uzywa
    # generatora syntetycznego. Przydatne w testach i przy pracy offline.
    allow_network: bool = True
    weather_request_timeout_s: float = 10.0

    # Ile probek szeregu czasowego zapisywac (co ile minut symulacji).
    timeseries_resolution_minutes: int = 15
    # Co ile krokow symulacji wysylac ramke po WebSocket w trybie live.
    live_broadcast_every_ticks: int = 5

    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
    ]

    @field_validator("database_url")
    @classmethod
    def _driver_for_postgres(cls, value: str) -> str:
        return normalize_database_url(value)

    @property
    def tariffs_dir(self) -> Path:
        return self.data_dir / "tariffs"

    @property
    def catalog_path(self) -> Path:
        return self.data_dir / "catalog" / "devices.yaml"

    @property
    def buildings_dir(self) -> Path:
        return self.data_dir / "buildings"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def migrations_dir(self) -> Path:
        return self.base_dir / "migrations"

    def ensure_directories(self) -> None:
        for path in (self.data_dir, self.cache_dir, self.exports_dir):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
