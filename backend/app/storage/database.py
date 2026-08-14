"""Polaczenie z baza SQLite i tworzenie schematu."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine

from app.core.config import get_settings


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    settings = get_settings()
    settings.ensure_directories()
    # ``check_same_thread`` jest wymagane, bo FastAPI obsluguje zapytania w puli watkow.
    return create_engine(
        settings.database_url,
        echo=False,
        connect_args={"check_same_thread": False},
    )


@lru_cache(maxsize=1)
def init_database() -> None:
    """Tworzy tabele, jesli jeszcze nie istnieja.

    Wolane przy starcie aplikacji, ale takze leniwie przy pierwszym otwarciu sesji,
    zeby skrypty offline i testy dzialaly bez recznej inicjalizacji.
    """
    # Import modeli jest konieczny, by trafily do metadanych SQLModel.
    from app.storage import models  # noqa: F401

    SQLModel.metadata.create_all(get_engine())


def reset_connections() -> None:
    """Zapomina silnik i schemat. Uzywane w testach przy podmianie sciezki bazy."""
    get_engine.cache_clear()
    init_database.cache_clear()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Sesja bazodanowa z automatycznym zatwierdzeniem lub wycofaniem transakcji."""
    init_database()
    session = Session(get_engine())
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
