"""Kopiowanie zawartosci bazy do innej bazy (np. z pliku SQLite na serwer PostgreSQL).

Schemat bazy docelowej tworza migracje Alembic - kopiowane sa tylko dane, tabela po
tabeli w kolejnosci kluczy obcych, w jednej transakcji. Wiersze przechodza przez typy
SQLAlchemy, wiec JSON, daty, wartosci logiczne i szeregi czasowe (BLOB) trafiaja do
bazy docelowej w jej natywnych typach. Sesje logowania nie sa przenoszone - po zmianie
bazy uzytkownicy loguja sie ponownie.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import Integer, Table, func, select, text
from sqlalchemy.engine import Connection, Engine

from app.core.config import normalize_database_url
from app.storage.database import create_database_engine
from app.storage.migrations import upgrade_database
from app.storage.models import Base

SKIPPED_TABLES = frozenset({"user_sessions"})
BATCH_SIZE = 200


class DatabaseTransferError(RuntimeError):
    """Kopiowanie jest niemozliwe albo jego wynik nie zgadza sie ze zrodlem."""


@dataclass
class TransferReport:
    rows: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.rows.values())


def _copied_tables() -> list[Table]:
    return [table for table in Base.metadata.sorted_tables if table.name not in SKIPPED_TABLES]


def _count(connection: Connection, table: Table) -> int:
    return connection.execute(select(func.count()).select_from(table)).scalar_one()


def _reset_sequences(connection: Connection) -> None:
    """PostgreSQL: liczniki ``SERIAL`` za najwiekszym skopiowanym identyfikatorem."""
    for table in _copied_tables():
        columns = list(table.primary_key.columns)
        if len(columns) != 1 or not isinstance(columns[0].type, Integer):
            continue
        column = columns[0].name
        connection.execute(
            text(
                f"SELECT setval(pg_get_serial_sequence('{table.name}', '{column}'), "
                f'COALESCE(MAX("{column}"), 1), MAX("{column}") IS NOT NULL) '
                f'FROM "{table.name}"'
            )
        )


def copy_database(source_url: str, target_url: str, *, replace: bool = False) -> TransferReport:
    """Przenosi dane ze ``source_url`` do ``target_url``.

    Baza docelowa musi byc pusta (np. swiezo utworzona na serwerze). ``replace``
    najpierw usuwa jej zawartosc - przydaje sie, gdy aplikacja zdazyla ja juz zasiac.
    """
    source_url = normalize_database_url(source_url)
    target_url = normalize_database_url(target_url)
    if source_url == target_url:
        raise DatabaseTransferError("Baza zrodlowa i docelowa to ten sam adres")

    upgrade_database(source_url)
    upgrade_database(target_url)
    source: Engine = create_database_engine(source_url)
    target: Engine = create_database_engine(target_url)
    tables = _copied_tables()
    report = TransferReport()
    try:
        with source.connect() as reader, target.begin() as writer:
            occupied = [table.name for table in tables if _count(writer, table)]
            if occupied and not replace:
                raise DatabaseTransferError(
                    "Baza docelowa nie jest pusta (" + ", ".join(occupied) + ") - "
                    "uzyj --replace, aby zastapic jej zawartosc"
                )
            for table in reversed(Base.metadata.sorted_tables):
                writer.execute(table.delete())

            for table in tables:
                result = reader.execute(select(table).execution_options(yield_per=BATCH_SIZE))
                copied = 0
                for batch in result.mappings().partitions():
                    writer.execute(table.insert(), [dict(row) for row in batch])
                    copied += len(batch)
                report.rows[table.name] = copied

            mismatched = [
                table.name for table in tables if _count(writer, table) != _count(reader, table)
            ]
            if mismatched:
                raise DatabaseTransferError(
                    "Liczba wierszy po kopiowaniu nie zgadza sie: " + ", ".join(mismatched)
                )
            if writer.dialect.name == "postgresql":
                _reset_sequences(writer)
    finally:
        source.dispose()
        target.dispose()
    return report
