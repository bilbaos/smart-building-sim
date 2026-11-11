"""Polaczenie z baza danych i sesje SQLAlchemy.

Schemat tworza wylacznie migracje Alembic. ``init_database`` uruchamia je (oraz
zasiewa dane domyslne) raz na proces - przy starcie aplikacji albo leniwie przy
pierwszej sesji, zeby skrypty offline i testy dzialaly bez recznej inicjalizacji.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import Engine, create_engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


def _sqlite_pragmas(dbapi_connection: Any, _record: Any) -> None:
    # SQLite domyslnie ignoruje klucze obce - bez tego nie dzialalyby kaskady.
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


def create_database_engine(database_url: str) -> Engine:
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        # Serwery w chmurze zamykaja bezczynne polaczenia - pula sprawdza je przed uzyciem.
        return create_engine(url, pool_pre_ping=True, pool_recycle=300)
    # ``check_same_thread`` jest wymagane, bo FastAPI obsluguje zapytania w puli watkow.
    engine = create_engine(url, connect_args={"check_same_thread": False})
    event.listen(engine, "connect", _sqlite_pragmas)
    return engine


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    settings = get_settings()
    settings.ensure_directories()
    return create_database_engine(settings.database_url)


@lru_cache(maxsize=1)
def get_session_factory() -> sessionmaker[Session]:
    # Obiekty zostaja czytelne po zatwierdzeniu transakcji - repozytoria zwracaja je dalej.
    return sessionmaker(get_engine(), expire_on_commit=False)


@lru_cache(maxsize=1)
def init_database() -> None:
    """Migracje do najnowszej rewizji i zasianie danych domyslnych (idempotentne)."""
    settings = get_settings()
    if not settings.auto_migrate:
        return
    from app.storage.migrations import upgrade_database
    from app.storage.seed import seed_defaults

    upgrade_database(settings.database_url)
    with get_session_factory()() as session:
        seed_defaults(session, settings)
        session.commit()


def reset_connections() -> None:
    """Zapomina silnik i stan inicjalizacji. Uzywane w testach przy podmianie bazy."""
    if get_engine.cache_info().currsize:
        get_engine().dispose()
    get_engine.cache_clear()
    get_session_factory.cache_clear()
    init_database.cache_clear()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Sesja z automatycznym zatwierdzeniem albo wycofaniem transakcji."""
    init_database()
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
