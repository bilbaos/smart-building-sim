"""Jednorazowy import bazy sprzed wprowadzenia kont (``data/simulations.db``).

Stara baza nie znala wlascicieli, wiec wszystkie dane trafiaja do wskazanego
konta: urzadzenia i budynki uzytkownika jako jego wlasne (u administratora
urzadzenia od razu globalne), przebiegi i porownania do jego historii. Przebiegi
dostaja wersje 1 cennika swojej taryfy - te same stawki, ktore obowiazywaly przy
ich liczeniu. Import jest idempotentny: rekordy o istniejacych id sa pomijane.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.catalog.composer import BuildingSpec
from app.catalog.models import parse_device
from app.metrics.comparison import ComparisonReport
from app.metrics.report import RunReport
from app.storage.codec import ENCODING, encode_samples
from app.storage.models import (
    Comparison,
    Configuration,
    ConfigurationDevice,
    Device,
    DeviceStatus,
    Run,
    RunTimeseries,
    TariffVersion,
    User,
    UserRole,
)

logger = logging.getLogger(__name__)

LEGACY_TABLES = ("catalog_devices", "buildings", "simulation_runs", "comparisons")


class LegacyImportError(RuntimeError):
    pass


@dataclass
class LegacyImportReport:
    devices: int = 0
    configurations: int = 0
    runs: int = 0
    comparisons: int = 0
    skipped: list[str] = field(default_factory=list)


def _rows(connection: sqlite3.Connection, table: str) -> list[sqlite3.Row]:
    if table not in LEGACY_TABLES:
        raise LegacyImportError(f"Nieznana tabela starej bazy: {table}")
    exists = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    if exists is None:
        return []
    # Nazwa tabeli pochodzi ze stalej LEGACY_TABLES, nie od uzytkownika.
    return list(connection.execute(f"SELECT * FROM {table} ORDER BY created_at"))


def import_legacy_database(session: Session, source: Path, owner_login: str) -> LegacyImportReport:
    if not source.is_file():
        raise LegacyImportError(f"Nie ma pliku starej bazy: {source}")
    owner = session.scalar(select(User).where(User.login == owner_login.strip().lower()))
    if owner is None:
        raise LegacyImportError(f"Nie ma konta {owner_login!r} - utworz je przed importem")

    report = LegacyImportReport()
    with closing(sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        _import_devices(session, connection, owner, report)
        _import_buildings(session, connection, owner, report)
        _import_runs(session, connection, owner, report)
        _import_comparisons(session, connection, owner, report)
    session.flush()
    return report


def _import_devices(
    session: Session, connection: sqlite3.Connection, owner: User, report: LegacyImportReport
) -> None:
    existing = set(session.scalars(select(Device.slug)))
    is_admin = owner.role == UserRole.ADMIN.value
    for row in _rows(connection, "catalog_devices"):
        if row["id"] in existing:
            report.skipped.append(f"urzadzenie {row['id']} (id zajete)")
            continue
        try:
            device = parse_device(json.loads(row["data_json"]))
        except (ValueError, TypeError) as exc:
            report.skipped.append(f"urzadzenie {row['id']} ({exc})")
            continue
        session.add(
            Device(
                slug=device.id,
                category=str(device.category),
                name=device.name,
                data=device.model_dump(mode="json", exclude={"built_in"}),
                owner_id=None if is_admin else owner.id,
                author_id=owner.id,
                status=(DeviceStatus.APPROVED if is_admin else DeviceStatus.PRIVATE).value,
                review_note="",
                created_at=_datetime(row["created_at"]),
            )
        )
        existing.add(device.id)
        report.devices += 1
    session.flush()


def _import_buildings(
    session: Session, connection: sqlite3.Connection, owner: User, report: LegacyImportReport
) -> None:
    existing = set(session.scalars(select(Configuration.slug)))
    device_ids = dict(session.execute(select(Device.slug, Device.id)).tuples().all())
    for row in _rows(connection, "buildings"):
        if row["id"] in existing:
            report.skipped.append(f"budynek {row['id']} (id zajete)")
            continue
        try:
            spec = BuildingSpec.model_validate_json(row["spec_json"])
        except ValidationError as exc:
            report.skipped.append(f"budynek {row['id']} ({exc.error_count()} bledow)")
            continue
        missing = sorted(set(spec.devices.values()) - set(device_ids))
        if missing:
            report.skipped.append(f"budynek {spec.id} (brak urzadzen: {', '.join(missing)})")
            continue
        configuration = Configuration(
            slug=spec.id,
            name=spec.name,
            owner_id=owner.id,
            is_default=False,
            spec=spec.model_dump(mode="json", exclude={"id", "devices"}),
            created_at=_datetime(row["created_at"]),
        )
        configuration.devices = [
            ConfigurationDevice(category=str(category), device_id=device_ids[slug])
            for category, slug in sorted(spec.devices.items())
        ]
        session.add(configuration)
        existing.add(spec.id)
        report.configurations += 1
    session.flush()


def _first_versions(session: Session) -> dict[str, int]:
    rows = session.execute(
        select(TariffVersion.tariff_id, TariffVersion.id).where(TariffVersion.version == 1)
    )
    return dict(rows.tuples().all())


def _import_runs(
    session: Session, connection: sqlite3.Connection, owner: User, report: LegacyImportReport
) -> None:
    existing = set(session.scalars(select(Run.id)))
    versions = _first_versions(session)
    configurations = dict(
        session.execute(select(Configuration.slug, Configuration.id)).tuples().all()
    )
    for row in _rows(connection, "simulation_runs"):
        if row["id"] in existing:
            continue
        version_id = versions.get(row["tariff_id"])
        if version_id is None:
            report.skipped.append(f"przebieg {row['id']} (nieznana taryfa {row['tariff_id']})")
            continue
        try:
            run_report = RunReport.model_validate_json(row["report_json"])
            samples: list[dict[str, Any]] = json.loads(row["samples_json"] or "[]")
        except (ValidationError, ValueError) as exc:
            report.skipped.append(f"przebieg {row['id']} ({type(exc).__name__})")
            continue
        session.add(
            Run(
                id=row["id"],
                owner_id=owner.id,
                configuration_id=configurations.get(row["scenario_id"]),
                scenario_id=row["scenario_id"],
                configuration_snapshot=None,
                tariff_id=row["tariff_id"],
                tariff_version_id=version_id,
                strategy=row["strategy"],
                label=row["label"] or "",
                start=_datetime(row["start"]),
                days=row["days"],
                seed=row["seed"],
                step_minutes=row["step_minutes"],
                mode=row["mode"],
                weather_source=row["weather_source"] or "synthetic",
                parameters={"imported_from": "simulations.db"},
                import_kwh=row["import_kwh"],
                total_cost_pln=row["total_cost_pln"],
                weighted_average_price_pln_per_kwh=row["weighted_average_price_pln_per_kwh"],
                peak_grid_import_kw=row["peak_grid_import_kw"],
                co2_kg=row["co2_kg"],
                comfort_acceptable=bool(row["comfort_acceptable"]),
                report=run_report.model_dump(mode="json"),
                duration_ms=None,
                created_at=_datetime(row["created_at"]),
            )
        )
        session.add(
            RunTimeseries(
                run_id=row["id"],
                encoding=ENCODING,
                sample_count=len(samples),
                data=encode_samples(samples),
            )
        )
        existing.add(row["id"])
        report.runs += 1
    session.flush()


def _import_comparisons(
    session: Session, connection: sqlite3.Connection, owner: User, report: LegacyImportReport
) -> None:
    existing = set(session.scalars(select(Comparison.id)))
    runs = dict(
        session.execute(select(Run.id, Run.tariff_version_id).where(Run.owner_id == owner.id))
        .tuples()
        .all()
    )
    for row in _rows(connection, "comparisons"):
        if row["id"] in existing:
            continue
        if row["baseline_run_id"] not in runs or row["optimized_run_id"] not in runs:
            report.skipped.append(f"porownanie {row['id']} (brak przebiegow)")
            continue
        try:
            comparison = ComparisonReport.model_validate_json(row["report_json"])
        except ValidationError:
            report.skipped.append(f"porownanie {row['id']} (uszkodzony raport)")
            continue
        session.add(
            Comparison(
                id=row["id"],
                owner_id=owner.id,
                baseline_run_id=row["baseline_run_id"],
                optimized_run_id=row["optimized_run_id"],
                scenario_id=row["scenario_id"],
                tariff_id=row["tariff_id"],
                tariff_version_id=runs[row["baseline_run_id"]],
                start=_datetime(row["start"]),
                days=row["days"],
                seed=row["seed"],
                baseline_strategy=row["baseline_strategy"],
                optimized_strategy=row["optimized_strategy"],
                cost_saving_pln=row["cost_saving_pln"],
                cost_saving_percent=row["cost_saving_percent"],
                price_reduction_pln_per_kwh=row["price_reduction_pln_per_kwh"],
                annual_saving_pln=row["annual_saving_pln"],
                comparable=bool(row["comparable"]),
                report=comparison.model_dump(mode="json"),
                created_at=_datetime(row["created_at"]),
            )
        )
        existing.add(row["id"])
        report.comparisons += 1
    session.flush()


def _datetime(value: Any) -> datetime:
    """SQLModel zapisywal daty jako tekst ISO."""
    return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
