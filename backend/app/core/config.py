"""Konfiguracja aplikacji.

Wszystkie sciezki sa wyprowadzane z katalogu ``backend/``, dzieki czemu aplikacja
dziala tak samo uruchomiona lokalnie, jak i w kontenerze.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Ustawienia czytane ze zmiennych srodowiskowych z prefiksem ``SBS_``."""

    model_config = SettingsConfigDict(env_prefix="SBS_", env_file=".env", extra="ignore")

    app_name: str = "Smart Building Energy Simulator"
    api_prefix: str = "/api"

    base_dir: Path = BASE_DIR
    data_dir: Path = BASE_DIR / "data"
    exports_dir: Path = BASE_DIR / "exports"

    database_url: str = f"sqlite:///{(BASE_DIR / 'data' / 'simulations.db').as_posix()}"

    # Domyslna lokalizacja budynku (Krakow) - uzywana przez model sloneczny i Open-Meteo.
    latitude: float = 50.0647
    longitude: float = 19.9450
    timezone: str = "Europe/Warsaw"
    utc_offset_hours: float = 1.0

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

    @property
    def tariffs_dir(self) -> Path:
        return self.data_dir / "tariffs"

    @property
    def scenarios_dir(self) -> Path:
        return self.data_dir / "scenarios"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    def ensure_directories(self) -> None:
        for path in (self.data_dir, self.cache_dir, self.exports_dir):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
