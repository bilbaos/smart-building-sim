"""Rekordy domenowe wspolne dla bazy danych i sesji goscia.

Serwisy i API pracuja na tych klasach, nie na modelach ORM - dzieki temu ten sam
kod obsluguje dane zalogowanego uzytkownika (baza) i goscia (pamiec sesji).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.catalog.composer import BuildingSpec
from app.catalog.models import CatalogDevice
from app.metrics.comparison import ComparisonReport
from app.metrics.report import RunReport
from app.storage.models import DeviceStatus, now


def user_owner_key(user_id: int | None) -> str | None:
    """Klucz wlasciciela porownywany przez polityke dostepu; NULL - zasob globalny."""
    return None if user_id is None else f"user:{user_id}"


def guest_owner_key(session_id: str) -> str:
    return f"guest:{session_id}"


@dataclass(frozen=True)
class DeviceEntry:
    device: CatalogDevice
    status: DeviceStatus
    #: ``user:<id>`` albo ``guest:<sesja>``; None - urzadzenie globalne.
    owner_key: str | None = None
    owner_id: int | None = None
    owner_login: str | None = None
    author_id: int | None = None
    author_login: str | None = None
    review_note: str = ""
    is_system: bool = False
    created_at: datetime = field(default_factory=now)
    updated_at: datetime = field(default_factory=now)

    @property
    def slug(self) -> str:
        return self.device.id

    @property
    def is_global(self) -> bool:
        return self.status is DeviceStatus.APPROVED


@dataclass(frozen=True)
class ConfigurationEntry:
    spec: BuildingSpec
    #: Jak w ``DeviceEntry``; None - jedna z konfiguracji domyslnych.
    owner_key: str | None = None
    owner_id: int | None = None
    is_default: bool = False
    created_at: datetime = field(default_factory=now)
    updated_at: datetime = field(default_factory=now)

    @property
    def slug(self) -> str:
        return self.spec.id


@dataclass(frozen=True)
class RunPayload:
    """Wszystko, co zapisuje sie po zakonczeniu przebiegu."""

    report: RunReport
    samples: list[dict[str, Any]]
    mode: str
    step_minutes: int
    snapshot: dict[str, Any] | None = None
    parameters: dict[str, Any] = field(default_factory=dict)
    tariff_version_id: int | None = None
    tariff_version: int | None = None
    duration_ms: float | None = None


@dataclass(frozen=True)
class RunEntry:
    """Opis przebiegu na liste historii (pola ``RunSummary``)."""

    id: str
    created_at: datetime
    scenario_id: str
    tariff_id: str
    strategy: str
    label: str
    start: datetime
    days: float
    seed: int
    mode: str
    weather_source: str
    import_kwh: float
    total_cost_pln: float
    weighted_average_price_pln_per_kwh: float
    peak_grid_import_kw: float
    co2_kg: float
    comfort_acceptable: bool
    tariff_version: int | None = None
    duration_ms: float | None = None
    owner_id: int | None = None
    owner_login: str | None = None

    @classmethod
    def from_payload(cls, payload: RunPayload, owner_id: int | None = None) -> RunEntry:
        report = payload.report
        return cls(
            id=report.run_id,
            created_at=now(),
            scenario_id=report.scenario_id,
            tariff_id=report.tariff_id,
            strategy=report.strategy,
            label=report.label,
            start=report.start,
            days=report.days,
            seed=report.seed,
            mode=payload.mode,
            weather_source=report.weather_source,
            import_kwh=report.energy.import_kwh,
            total_cost_pln=report.cost.total_pln,
            weighted_average_price_pln_per_kwh=report.weighted_average_price_pln_per_kwh,
            peak_grid_import_kw=report.peak_grid_import_kw,
            co2_kg=report.co2_kg,
            comfort_acceptable=report.comfort.is_acceptable,
            tariff_version=payload.tariff_version,
            duration_ms=payload.duration_ms,
            owner_id=owner_id,
        )


@dataclass(frozen=True)
class ComparisonEntry:
    """Opis porownania na liste historii (pola ``ComparisonSummary``)."""

    id: str
    created_at: datetime
    scenario_id: str
    tariff_id: str
    start: datetime
    days: float
    seed: int
    baseline_run_id: str
    optimized_run_id: str
    baseline_strategy: str
    optimized_strategy: str
    cost_saving_pln: float
    cost_saving_percent: float
    price_reduction_pln_per_kwh: float
    annual_saving_pln: float
    comparable: bool
    tariff_version: int | None = None
    owner_id: int | None = None
    owner_login: str | None = None

    @classmethod
    def from_report(
        cls,
        comparison: ComparisonReport,
        baseline_strategy: str,
        optimized_strategy: str,
        tariff_version: int | None = None,
        owner_id: int | None = None,
    ) -> ComparisonEntry:
        return cls(
            id=comparison.comparison_id,
            created_at=now(),
            scenario_id=comparison.scenario_id,
            tariff_id=comparison.tariff_id,
            start=comparison.start,
            days=comparison.days,
            seed=comparison.seed,
            baseline_run_id=comparison.baseline.run_id,
            optimized_run_id=comparison.optimized.run_id,
            baseline_strategy=baseline_strategy,
            optimized_strategy=optimized_strategy,
            cost_saving_pln=comparison.savings.cost_saving_pln,
            cost_saving_percent=comparison.savings.cost_saving_percent,
            price_reduction_pln_per_kwh=comparison.savings.price_reduction_pln_per_kwh,
            annual_saving_pln=comparison.savings.annual_saving_pln,
            comparable=comparison.comparable,
            tariff_version=tariff_version,
            owner_id=owner_id,
        )
