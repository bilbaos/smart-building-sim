"""Baza danych: migracje, ograniczenia, zasiew, import starej bazy, kodek szeregow."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from conftest import API, USER_PASSWORD, WINTER_START
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from test_catalog import HOUSE_DEVICES, USER_FRIDGE

from app.auth.passwords import verify_password
from app.core.config import Settings, get_settings, normalize_database_url
from app.storage.codec import decode_samples, encode_samples
from app.storage.database import get_session_factory, session_scope
from app.storage.legacy import LegacyImportError, import_legacy_database
from app.storage.migrations import alembic_config, upgrade_database
from app.storage.models import (
    Base,
    Device,
    DeviceStatus,
    Run,
    RunTimeseries,
    User,
    UserSession,
)
from app.storage.seed import SeedError, ensure_admin, seed_defaults
from app.storage.transfer import DatabaseTransferError, copy_database


# ----------------------------------------------------------------------
# Migracje
# ----------------------------------------------------------------------
class TestMigrations:
    def test_migrations_create_exactly_the_model_schema(self, tmp_path: Path) -> None:
        url = f"sqlite:///{(tmp_path / 'schema.db').as_posix()}"

        upgrade_database(url)

        engine = create_engine(url)
        with engine.connect() as connection:
            context = MigrationContext.configure(connection, opts={"compare_type": True})
            differences = compare_metadata(context, Base.metadata)
        engine.dispose()
        assert differences == []

    def test_downgrade_removes_the_schema(self, tmp_path: Path) -> None:
        url = f"sqlite:///{(tmp_path / 'downgrade.db').as_posix()}"
        upgrade_database(url)

        command.downgrade(alembic_config(url), "base")

        engine = create_engine(url)
        tables = set(inspect(engine).get_table_names())
        engine.dispose()
        assert tables <= {"alembic_version"}

    def test_foreign_keys_are_enforced(self, client: TestClient) -> None:
        with get_session_factory()() as session:
            session.add(
                Device(
                    slug="osierocone-urzadzenie",
                    category="refrigerator",
                    name="Bez wlasciciela",
                    data={},
                    owner_id=999_999,
                    status=DeviceStatus.PRIVATE.value,
                )
            )
            with pytest.raises(IntegrityError):
                session.flush()

    def test_approved_device_cannot_have_an_owner(self, client: TestClient) -> None:
        with get_session_factory()() as session:
            owner = session.scalar(select(User.id).limit(1))
            session.add(
                Device(
                    slug="zatwierdzone-prywatne",
                    category="refrigerator",
                    name="Sprzeczny stan",
                    data={},
                    owner_id=owner,
                    status=DeviceStatus.APPROVED.value,
                )
            )
            with pytest.raises(IntegrityError):
                session.flush()


# ----------------------------------------------------------------------
# Zasiew
# ----------------------------------------------------------------------
class TestSeed:
    def test_seed_is_idempotent(self, client: TestClient) -> None:
        with session_scope() as session:
            report = seed_defaults(session, get_settings())

        assert report.tariffs == []
        assert report.devices == []
        assert report.configurations == []
        assert report.admin is None

    def test_admin_comes_only_from_environment(self, client: TestClient) -> None:
        with get_session_factory()() as session:
            assert ensure_admin(session, Settings(admin_login=None, admin_password=None)) is None
            created = ensure_admin(
                session, Settings(admin_login="Drugi.Szef", admin_password="Inne-Mocne-Haslo-8")
            )
            role = session.scalar(select(User.role).where(User.login == "drugi.szef"))
            session.rollback()

        assert created == "drugi.szef"
        assert role == "admin"

    def test_weak_admin_password_stops_the_seed(self, client: TestClient) -> None:
        with get_session_factory()() as session, pytest.raises(SeedError):
            ensure_admin(session, Settings(admin_login="szef3", admin_password="haslo"))

    def test_existing_admin_password_is_not_reset(self, client: TestClient) -> None:
        settings = get_settings()
        with get_session_factory()() as session:
            ensure_admin(
                session,
                Settings(admin_login=settings.admin_login, admin_password="Calkiem-Inne-Haslo-5"),
            )
            account = session.scalar(select(User).where(User.login == settings.admin_login))

        assert account is not None
        assert settings.admin_password is not None
        assert verify_password(account.password_hash, settings.admin_password.get_secret_value())


# ----------------------------------------------------------------------
# Import starej bazy
# ----------------------------------------------------------------------
LEGACY_SCHEMA = """
CREATE TABLE catalog_devices (id TEXT PRIMARY KEY, data_json TEXT, created_at TEXT);
CREATE TABLE buildings (id TEXT PRIMARY KEY, spec_json TEXT, created_at TEXT);
CREATE TABLE simulation_runs (
    id TEXT PRIMARY KEY, created_at TEXT, scenario_id TEXT, tariff_id TEXT, strategy TEXT,
    label TEXT, start TEXT, days REAL, seed INTEGER, step_minutes INTEGER, mode TEXT,
    weather_source TEXT, import_kwh REAL, total_cost_pln REAL,
    weighted_average_price_pln_per_kwh REAL, peak_grid_import_kw REAL, co2_kg REAL,
    comfort_acceptable INTEGER, report_json TEXT, samples_json TEXT
);
CREATE TABLE comparisons (
    id TEXT PRIMARY KEY, created_at TEXT, baseline_run_id TEXT, optimized_run_id TEXT,
    scenario_id TEXT, tariff_id TEXT, start TEXT, days REAL, seed INTEGER,
    baseline_strategy TEXT, optimized_strategy TEXT, cost_saving_pln REAL,
    cost_saving_percent REAL, price_reduction_pln_per_kwh REAL, annual_saving_pln REAL,
    comparable INTEGER, report_json TEXT
);
"""


def _legacy_run_row(report: dict[str, Any], run_id: str, samples: list[Any]) -> tuple[Any, ...]:
    return (
        run_id,
        "2026-01-20T10:00:00",
        report["scenario_id"],
        report["tariff_id"],
        report["strategy"],
        "",
        report["start"],
        report["days"],
        report["seed"],
        15,
        "batch",
        report["weather_source"],
        report["energy"]["import_kwh"],
        report["cost"]["total_pln"],
        report["weighted_average_price_pln_per_kwh"],
        report["peak_grid_import_kw"],
        report["co2_kg"],
        1,
        json.dumps({**report, "run_id": run_id}),
        json.dumps(samples),
    )


@pytest.fixture(scope="module")
def legacy_database(client: TestClient, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Stara baza z jednym urzadzeniem, budynkiem, dwoma przebiegami i porownaniem."""
    comparison = client.post(
        f"{API}/comparisons",
        json={"start": WINTER_START.isoformat(), "days": 0.25, "allow_network": False},
    ).json()
    samples = client.get(f"{API}/simulations/{comparison['baseline']['run_id']}/timeseries").json()
    baseline_id, optimized_id = "legacy-baseline-0001", "legacy-optimized-001"
    device = {
        "category": USER_FRIDGE["category"],
        "id": "stara-lodowka",
        "name": "Stara lodowka",
        "source": "stara baza",
        **USER_FRIDGE["values"],
    }
    building = {
        "id": "stary-dom",
        "name": "Stary dom",
        "kind": "house",
        "floor_area_m2": 100.0,
        "insulation": "medium",
        "residents": 3,
        "devices": {**HOUSE_DEVICES, "refrigerator": "stara-lodowka"},
    }
    legacy_comparison = {
        **comparison,
        "comparison_id": "legacy-comparison-01",
        "baseline": {**comparison["baseline"], "run_id": baseline_id},
        "optimized": {**comparison["optimized"], "run_id": optimized_id},
    }

    path = tmp_path_factory.mktemp("legacy") / "simulations.db"
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(LEGACY_SCHEMA)
        connection.execute(
            "INSERT INTO catalog_devices VALUES (?, ?, ?)",
            ("stara-lodowka", json.dumps(device), "2026-01-01T08:00:00"),
        )
        connection.execute(
            "INSERT INTO buildings VALUES (?, ?, ?)",
            ("stary-dom", json.dumps(building), "2026-01-02T08:00:00"),
        )
        placeholders = ", ".join("?" * 20)
        for report, run_id in (
            (comparison["baseline"], baseline_id),
            (comparison["optimized"], optimized_id),
        ):
            connection.execute(
                f"INSERT INTO simulation_runs VALUES ({placeholders})",
                _legacy_run_row(report, run_id, samples),
            )
        savings = comparison["savings"]
        connection.execute(
            f"INSERT INTO comparisons VALUES ({', '.join('?' * 17)})",
            (
                "legacy-comparison-01",
                "2026-01-20T10:05:00",
                baseline_id,
                optimized_id,
                comparison["scenario_id"],
                comparison["tariff_id"],
                comparison["baseline"]["start"],
                comparison["baseline"]["days"],
                comparison["seed"],
                comparison["baseline"]["strategy"],
                comparison["optimized"]["strategy"],
                savings["cost_saving_pln"],
                savings["cost_saving_percent"],
                savings["price_reduction_pln_per_kwh"],
                savings["annual_saving_pln"],
                1,
                json.dumps(legacy_comparison),
            ),
        )
        connection.commit()
    return path


class TestLegacyImport:
    def test_import_assigns_everything_to_the_owner(
        self, legacy_database: Path, make_user: Callable[[], TestClient]
    ) -> None:
        owner = make_user()
        login = owner.get(f"{API}/auth/me").json()["login"]

        with session_scope() as session:
            report = import_legacy_database(session, legacy_database, login)
        with session_scope() as session:
            again = import_legacy_database(session, legacy_database, login)

        assert (report.devices, report.configurations, report.runs, report.comparisons) == (
            1,
            1,
            2,
            1,
        )
        assert (again.devices, again.configurations, again.runs, again.comparisons) == (0,) * 4
        devices = {item["id"]: item for item in owner.get(f"{API}/catalog/devices").json()}
        assert devices["stara-lodowka"]["status"] == "private"
        assert "stary-dom" in {item["id"] for item in owner.get(f"{API}/scenarios").json()}
        history = {item["id"]: item for item in owner.get(f"{API}/simulations").json()}
        assert history["legacy-baseline-0001"]["tariff_version"] == 1
        samples = owner.get(f"{API}/simulations/legacy-baseline-0001/timeseries").json()
        assert len(samples) > 1
        comparisons = [item["id"] for item in owner.get(f"{API}/comparisons").json()]
        assert "legacy-comparison-01" in comparisons

    def test_other_users_do_not_see_imported_data(
        self, legacy_database: Path, make_user: Callable[[], TestClient]
    ) -> None:
        stranger = make_user()

        assert stranger.get(f"{API}/simulations/legacy-baseline-0001").status_code == 404
        assert stranger.get(f"{API}/scenarios/stary-dom").status_code == 404

    def test_missing_source_or_owner_is_reported(
        self, legacy_database: Path, tmp_path: Path
    ) -> None:
        with session_scope() as session:
            with pytest.raises(LegacyImportError):
                import_legacy_database(session, tmp_path / "brak.db", "admin")
            with pytest.raises(LegacyImportError):
                import_legacy_database(session, legacy_database, "nie-ma-konta")


# ----------------------------------------------------------------------
# Szeregi czasowe
# ----------------------------------------------------------------------
class TestTimeseriesCodec:
    def test_roundtrip_is_lossless_and_compact(self) -> None:
        samples = [
            {"timestamp": f"2026-01-12T{hour:02d}:00:00", "grid_import_kw": hour * 0.37}
            for hour in range(24)
        ] * 20

        encoded = encode_samples(samples)

        assert decode_samples(encoded) == samples
        assert len(encoded) < len(json.dumps(samples).encode()) / 5

    def test_runs_store_the_series_separately(self, client: TestClient) -> None:
        response = client.post(
            f"{API}/simulations",
            json={"start": WINTER_START.isoformat(), "days": 0.25, "allow_network": False},
        )
        run_id = response.json()["run_id"]

        samples = client.get(f"{API}/simulations/{run_id}/timeseries").json()

        with session_scope() as session:
            run = session.get(Run, run_id)
            series = session.get(RunTimeseries, run_id)
            assert run is not None and series is not None
            assert run.owner_id is not None
            assert series.sample_count == len(samples)
            assert decode_samples(series.data, series.encoding) == samples


# ----------------------------------------------------------------------
# Przeniesienie na inny serwer
# ----------------------------------------------------------------------
class TestDatabaseTransfer:
    def test_copy_moves_every_row_and_keeps_data_usable(
        self, client: TestClient, tmp_path: Path
    ) -> None:
        response = client.post(
            f"{API}/simulations",
            json={"start": WINTER_START.isoformat(), "days": 0.25, "allow_network": False},
        )
        run_id = response.json()["run_id"]
        target = f"sqlite:///{(tmp_path / 'kopia.db').as_posix()}"

        report = copy_database(get_settings().database_url, target)

        assert report.rows["users"] >= 1
        assert report.rows["run_timeseries"] >= 1
        assert "user_sessions" not in report.rows
        engine = create_engine(target)
        with Session(engine) as session:
            run = session.get(Run, run_id)
            series = session.get(RunTimeseries, run_id)
            assert run is not None and series is not None
            assert run.report["run_id"] == run_id
            assert decode_samples(series.data, series.encoding)
            assert session.scalar(select(func.count()).select_from(UserSession)) == 0
        engine.dispose()

    def test_occupied_target_requires_replace(self, client: TestClient, tmp_path: Path) -> None:
        target = f"sqlite:///{(tmp_path / 'zajeta.db').as_posix()}"
        source = get_settings().database_url
        first = copy_database(source, target)

        with pytest.raises(DatabaseTransferError, match="nie jest pusta"):
            copy_database(source, target)
        again = copy_database(source, target, replace=True)

        assert again.rows["users"] == first.rows["users"]
        with pytest.raises(DatabaseTransferError):
            copy_database(source, source)

    def test_provider_postgres_url_gets_the_installed_driver(self) -> None:
        expected = "postgresql+psycopg://u:p@host/db?sslmode=require"

        assert normalize_database_url("postgresql://u:p@host/db?sslmode=require") == expected
        assert normalize_database_url("postgres://u:p@host/db?sslmode=require") == expected
        assert normalize_database_url(expected) == expected
        assert normalize_database_url("sqlite:///plik.db") == "sqlite:///plik.db"
        assert Settings(database_url="postgres://u:p@host/db").database_url.startswith(
            "postgresql+psycopg://"
        )


def test_user_password_is_never_stored_in_plain_text(client: TestClient) -> None:
    with session_scope() as session:
        hashes = list(session.scalars(select(User.password_hash)))

    assert hashes
    assert all(item.startswith("$argon2id$") for item in hashes)
    assert all(USER_PASSWORD not in item for item in hashes)
