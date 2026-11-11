"""Uruchamianie migracji Alembic z kodu (start aplikacji, testy, skrypty)."""

from __future__ import annotations

from alembic import command
from alembic.config import Config

from app.core.config import get_settings, normalize_database_url


def alembic_config(database_url: str | None = None) -> Config:
    """Konfiguracja bez pliku ``alembic.ini`` - nie nadpisuje ustawien logowania aplikacji."""
    settings = get_settings()
    config = Config()
    config.set_main_option("script_location", settings.migrations_dir.as_posix())
    # ConfigParser traktuje ``%`` jako interpolacje (np. w hasle w adresie PostgreSQL).
    url = normalize_database_url(database_url or settings.database_url)
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    return config


def upgrade_database(database_url: str | None = None, revision: str = "head") -> None:
    command.upgrade(alembic_config(database_url), revision)
