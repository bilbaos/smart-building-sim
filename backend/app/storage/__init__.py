"""Trwale przechowywanie wynikow symulacji (SQLite)."""

from app.storage.database import get_engine, init_database, session_scope
from app.storage.models import ComparisonRecord, SimulationRunRecord
from app.storage.repository import (
    ComparisonNotFoundError,
    RunNotFoundError,
    SimulationRepository,
)

__all__ = [
    "ComparisonNotFoundError",
    "ComparisonRecord",
    "RunNotFoundError",
    "SimulationRepository",
    "SimulationRunRecord",
    "get_engine",
    "init_database",
    "session_scope",
]
