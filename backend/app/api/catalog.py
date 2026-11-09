"""Endpointy katalogowe: taryfy, scenariusze i strategie sterowania.

Interfejs uzytkownika buduje na ich podstawie formularze konfiguracji, dzieki
czemu lista dostepnych taryf i scenariuszy pozostaje w jednym miejscu - w plikach
danych, a nie w kodzie frontendu.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import get_simulation_service, get_tariffs
from app.api.schemas import (
    ScenarioSummary,
    StrategyView,
    TariffCurveResponse,
    TariffSummary,
)
from app.control.registry import available_strategies
from app.services.simulation_service import ScenarioNotFoundError, SimulationService
from app.simulation.factory import build_devices
from app.simulation.scenario import ScenarioConfig
from app.tariff.models import PriceSetKey, TariffDefinition, Zone
from app.tariff.registry import TariffNotFoundError, TariffRegistry

tariffs_router = APIRouter(prefix="/tariffs", tags=["taryfy"])
scenarios_router = APIRouter(prefix="/scenarios", tags=["scenariusze"])
strategies_router = APIRouter(prefix="/strategies", tags=["strategie"])


# ----------------------------------------------------------------------
# Taryfy
# ----------------------------------------------------------------------
@tariffs_router.get("", response_model=list[TariffSummary])
def list_tariffs(registry: TariffRegistry = Depends(get_tariffs)) -> list[TariffSummary]:
    """Wszystkie taryfy wczytane z katalogu ``data/tariffs``."""
    return [_summarize_tariff(definition) for definition in registry.definitions()]


@tariffs_router.get("/{tariff_id}", response_model=TariffDefinition)
def get_tariff(tariff_id: str, registry: TariffRegistry = Depends(get_tariffs)) -> TariffDefinition:
    """Pelna definicja taryfy wraz z 24 stawkami godzinowymi kazdego zestawu."""
    try:
        return registry.get(tariff_id).definition
    except TariffNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@tariffs_router.get("/{tariff_id}/curve", response_model=TariffCurveResponse)
def get_tariff_curve(
    tariff_id: str,
    day: date | None = Query(default=None, description="Dzien w formacie RRRR-MM-DD"),
    registry: TariffRegistry = Depends(get_tariffs),
) -> TariffCurveResponse:
    """Dobowa krzywa cen - podstawa wykresu z podswietlonymi strefami."""
    try:
        provider = registry.get(tariff_id)
    except TariffNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc

    target = day or date.today()
    curve = provider.daily_curve(target)
    season, day_type, _ = provider.classify(target)
    totals = curve.totals()

    return TariffCurveResponse(
        tariff_id=provider.id,
        tariff_name=provider.name,
        day=target,
        season=season,
        day_type=day_type,
        points=curve.points,
        min_total=round(min(totals), 6),
        max_total=round(max(totals), 6),
        average_total=round(sum(totals) / len(totals), 6),
    )


def _summarize_tariff(definition: TariffDefinition) -> TariffSummary:
    return TariffSummary(
        id=definition.id,
        name=definition.name,
        description=definition.description,
        currency=definition.currency,
        prices_include_vat=definition.prices_include_vat,
        co2_intensity_kg_per_kwh=definition.co2_intensity_kg_per_kwh,
        feed_in_price_pln_per_kwh=definition.feed_in_price_pln_per_kwh,
        fixed_fees_monthly_pln=definition.fixed_fees.total_monthly,
        zone_labels={zone: definition.zone_label(zone) for zone in _used_zones(definition)},
    )


def _used_zones(definition: TariffDefinition) -> list[Zone]:
    used: set[Zone] = set()
    for key in PriceSetKey:
        used |= definition.distribution.zones_for_price_set(key)
    return [zone for zone in Zone if zone in used]


# ----------------------------------------------------------------------
# Scenariusze
# ----------------------------------------------------------------------
@scenarios_router.get("", response_model=list[ScenarioSummary])
def list_scenarios(
    service: SimulationService = Depends(get_simulation_service),
) -> list[ScenarioSummary]:
    """Budynki wbudowane (``data/buildings``) i utworzone w kreatorze, jako scenariusze."""
    return [
        summarize_scenario(scenario, custom=service.is_custom(scenario.id))
        for scenario in service.scenarios()
    ]


@scenarios_router.get("/{scenario_id}", response_model=ScenarioConfig)
def get_scenario(
    scenario_id: str,
    service: SimulationService = Depends(get_simulation_service),
) -> ScenarioConfig:
    """Pelna konfiguracja scenariusza - budynek, urzadzenia i reguly zgloszen."""
    try:
        return service.scenario(scenario_id)
    except ScenarioNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


def summarize_scenario(scenario: ScenarioConfig, *, custom: bool = False) -> ScenarioSummary:
    devices = scenario.devices
    return ScenarioSummary(
        id=scenario.id,
        name=scenario.name,
        description=scenario.description,
        location=scenario.location.name,
        floor_area_m2=scenario.building.floor_area_m2,
        residents=scenario.household.residents,
        grid_limit_kw=scenario.grid.connection_limit_kw,
        comfort_min_c=scenario.building.comfort_min_c,
        comfort_max_c=scenario.building.comfort_max_c,
        device_count=len(build_devices(scenario)),
        shiftable_ids=[item.id for item in devices.shiftables if item.enabled],
        charger_ids=[item.id for item in devices.chargers if item.enabled],
        has_heat_pump=devices.heat_pump.enabled,
        has_pv=devices.pv.enabled,
        has_battery=devices.battery.enabled,
        custom=custom,
    )


# ----------------------------------------------------------------------
# Strategie
# ----------------------------------------------------------------------
@strategies_router.get("", response_model=list[StrategyView])
def list_strategies() -> list[StrategyView]:
    """Strategie sterowania dostepne w tej instalacji."""
    return [
        StrategyView(
            id=info.id,
            name=info.name,
            description=info.description,
            optimizing=info.optimizing,
        )
        for info in available_strategies()
    ]
