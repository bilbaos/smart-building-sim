"""Raport pojedynczego przebiegu symulacji.

Struktura raportu odpowiada zestawowi wskaznikow wymaganych w czesci badawczej
pracy: obok kosztu calkowitego raportowana jest cena srednioważona, czyli wielkosc,
na ktorej TAURON opiera rozliczenie oferty Tanie Godziny. To wlasnie ona pokazuje
efekt optymalizacji niezaleznie od tego, ile energii zuzyto, i pozwala zestawic
ze soba taryfy roznych sprzedawcow.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from pydantic import BaseModel, computed_field

from app.metrics.comfort import ComfortMetrics
from app.tariff.models import Zone
from app.tariff.provider import TariffProvider

if TYPE_CHECKING:
    # Silnik importuje ``app.metrics.comfort``, wiec import wyniku przebiegu moze
    # istniec wylacznie na poziomie adnotacji - inaczej powstalby cykl importow.
    from app.simulation.runner import SimulationResult

DAYS_IN_MONTH = 30.4375
DAYS_IN_YEAR = 365.0

#: Strefy uznawane za tanie przy raportowaniu udzialu energii kupionej korzystnie -
#: wszystkie poza ``day_peak``, czyli strefa najdrozsza dnia roboczego w kazdej taryfie.
LOW_PRICE_ZONES: frozenset[Zone] = frozenset({Zone.NIGHT, Zone.DAY_OFFPEAK})


class CostBreakdown(BaseModel):
    """Rozbicie rachunku na skladniki zgodne z faktura."""

    energy_pln: float
    distribution_pln: float
    fixed_pln: float
    export_revenue_pln: float

    @computed_field
    @property
    def variable_pln(self) -> float:
        return round(self.energy_pln + self.distribution_pln, 4)

    @computed_field
    @property
    def total_pln(self) -> float:
        return round(
            self.energy_pln + self.distribution_pln + self.fixed_pln - self.export_revenue_pln,
            4,
        )


class EnergySummary(BaseModel):
    """Bilans energii przebiegu."""

    import_kwh: float
    export_kwh: float
    consumption_kwh: float
    generation_kwh: float

    @computed_field
    @property
    def self_consumption_kwh(self) -> float:
        return round(max(0.0, self.generation_kwh - self.export_kwh), 4)

    @computed_field
    @property
    def self_sufficiency_ratio(self) -> float:
        if self.consumption_kwh <= 0.0:
            return 0.0
        covered = max(0.0, self.consumption_kwh - self.import_kwh)
        return round(min(1.0, covered / self.consumption_kwh), 4)


class ZoneShare(BaseModel):
    """Udzial energii pobranej w danej strefie dystrybucyjnej."""

    zone: Zone
    label: str
    energy_kwh: float
    share: float


class DeviceEnergyShare(BaseModel):
    """Udzial urzadzenia w zuzyciu energii."""

    id: str
    name: str
    category: str
    energy_kwh: float
    share: float


class Projection(BaseModel):
    """Ekstrapolacja kosztu na dluzsze okresy - do wnioskow w pracy."""

    daily_pln: float
    monthly_pln: float
    annual_pln: float


class RunReport(BaseModel):
    """Komplet wskaznikow jednego przebiegu."""

    run_id: str
    label: str
    strategy: str
    scenario_id: str
    tariff_id: str
    tariff_name: str
    start: datetime
    end: datetime
    days: float
    seed: int
    weather_source: str
    #: ``open-meteo`` - planer korzystal z prognoz archiwalnych, ``perfect`` - z pogody
    #: rzeczywistej (brak sieci albo prognoz dla tego okresu).
    forecast_source: str = "perfect"
    #: Pasmo komfortu przebiegu; brak w raportach zapisanych przed wprowadzeniem pola.
    comfort_min_c: float | None = None
    comfort_max_c: float | None = None

    energy: EnergySummary
    cost: CostBreakdown
    weighted_average_price_pln_per_kwh: float
    weighted_average_energy_price_pln_per_kwh: float
    zones: list[ZoneShare]
    low_price_zone_share: float
    peak_grid_import_kw: float
    grid_limit_exceedance_steps: int
    #: Energia odebrana ladowarkom przez uklad zarzadzania moca przylacza.
    curtailed_energy_kwh: float = 0.0
    load_management_steps: int = 0
    co2_kg: float
    comfort: ComfortMetrics
    devices: list[DeviceEnergyShare]
    projection: Projection
    dispatched_appliance_requests: int
    dispatched_charge_requests: int


def build_report(
    result: SimulationResult,
    tariff: TariffProvider,
    label: str = "",
) -> RunReport:
    """Skada raport z surowego wyniku przebiegu."""
    totals = result.totals
    config = result.config

    zones = _zone_shares(totals.import_kwh_by_zone, totals.import_kwh, tariff)
    low_price_share = sum(item.share for item in zones if item.zone in LOW_PRICE_ZONES)

    cost = CostBreakdown(
        energy_pln=round(totals.energy_cost_pln, 4),
        distribution_pln=round(totals.distribution_cost_pln, 4),
        fixed_pln=round(totals.fixed_cost_pln, 4),
        export_revenue_pln=round(totals.export_revenue_pln, 4),
    )

    days = max(config.days, 1e-9)
    daily = cost.total_pln / days

    return RunReport(
        run_id=result.run_id,
        label=label or config.label or config.strategy,
        strategy=config.strategy,
        scenario_id=config.scenario_id,
        tariff_id=config.tariff_id,
        tariff_name=tariff.name,
        start=config.start,
        end=config.end,
        days=config.days,
        seed=config.seed,
        weather_source=result.weather_source,
        forecast_source=result.forecast_source,
        comfort_min_c=config.comfort_min_c,
        comfort_max_c=config.comfort_max_c,
        energy=EnergySummary(
            import_kwh=round(totals.import_kwh, 4),
            export_kwh=round(totals.export_kwh, 4),
            consumption_kwh=round(totals.consumption_kwh, 4),
            generation_kwh=round(totals.generation_kwh, 4),
        ),
        cost=cost,
        weighted_average_price_pln_per_kwh=totals.weighted_average_price_pln_per_kwh,
        weighted_average_energy_price_pln_per_kwh=(
            totals.weighted_average_energy_price_pln_per_kwh
        ),
        zones=zones,
        low_price_zone_share=round(low_price_share, 4),
        peak_grid_import_kw=round(totals.peak_grid_import_kw, 4),
        grid_limit_exceedance_steps=totals.grid_limit_exceedance_steps,
        curtailed_energy_kwh=round(totals.curtailed_energy_kwh, 4),
        load_management_steps=totals.load_management_steps,
        co2_kg=round(totals.co2_kg, 4),
        comfort=result.comfort,
        devices=_device_shares(result),
        projection=Projection(
            daily_pln=round(daily, 4),
            monthly_pln=round(daily * DAYS_IN_MONTH, 2),
            annual_pln=round(daily * DAYS_IN_YEAR, 2),
        ),
        dispatched_appliance_requests=result.dispatched_appliance_requests,
        dispatched_charge_requests=result.dispatched_charge_requests,
    )


def _zone_shares(
    by_zone: dict[Zone, float], total_kwh: float, tariff: TariffProvider
) -> list[ZoneShare]:
    if total_kwh <= 0.0:
        return []
    shares = [
        ZoneShare(
            zone=zone,
            label=tariff.zone_label(zone),
            energy_kwh=round(energy, 4),
            share=round(energy / total_kwh, 4),
        )
        for zone, energy in by_zone.items()
        if energy > 0.0
    ]
    return sorted(shares, key=lambda item: item.energy_kwh, reverse=True)


def _device_shares(result: SimulationResult) -> list[DeviceEnergyShare]:
    total = sum(result.device_energy_kwh.values())
    names = {snapshot.id: snapshot for snapshot in result.final_snapshots}

    shares: list[DeviceEnergyShare] = []
    for device_id, energy in result.device_energy_kwh.items():
        snapshot = names.get(device_id)
        shares.append(
            DeviceEnergyShare(
                id=device_id,
                name=snapshot.name if snapshot else device_id,
                category=snapshot.category.value if snapshot else "unknown",
                energy_kwh=round(energy, 4),
                share=round(energy / total, 4) if total > 0.0 else 0.0,
            )
        )
    return sorted(shares, key=lambda item: item.energy_kwh, reverse=True)
