"""Endpointy katalogowe: taryfy, scenariusze i strategie sterowania.

Interfejs uzytkownika buduje na ich podstawie formularze konfiguracji, dzieki
czemu lista dostepnych taryf i scenariuszy pozostaje w jednym miejscu - w bazie
danych (zasianej z plikow), a nie w kodzie frontendu.
"""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import get_simulation_service, get_tariff_service, get_tariffs, get_workspace
from app.api.schemas import (
    ScenarioSummary,
    StrategyView,
    TariffCurveResponse,
    TariffSummary,
    TariffVersionSummary,
)
from app.control.registry import available_strategies
from app.services.simulation_service import ScenarioNotFoundError, SimulationService
from app.services.tariff_service import TariffService
from app.services.workspace import Workspace
from app.simulation.factory import build_devices
from app.simulation.scenario import ScenarioConfig
from app.storage.repository import TariffVersionView
from app.tariff.models import TariffDefinition
from app.tariff.provider import TariffProvider
from app.tariff.registry import TariffNotFoundError, TariffRegistry

tariffs_router = APIRouter(prefix="/tariffs", tags=["taryfy"])
scenarios_router = APIRouter(prefix="/scenarios", tags=["scenariusze"])
strategies_router = APIRouter(prefix="/strategies", tags=["strategie"])


# ----------------------------------------------------------------------
# Taryfy
# ----------------------------------------------------------------------
@tariffs_router.get("", response_model=list[TariffSummary])
def list_tariffs(registry: TariffRegistry = Depends(get_tariffs)) -> list[TariffSummary]:
    """Wszystkie taryfy w obowiazujacych (najnowszych) wersjach cennika."""
    return [_summarize_tariff(provider) for provider in registry.providers()]


@tariffs_router.get("/{tariff_id}", response_model=TariffDefinition)
def get_tariff(tariff_id: str, registry: TariffRegistry = Depends(get_tariffs)) -> TariffDefinition:
    """Obowiazujaca definicja taryfy w formacie pliku: oplaty, strefy, cenniki, harmonogram."""
    try:
        return registry.get(tariff_id).definition
    except TariffNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@tariffs_router.get("/{tariff_id}/versions", response_model=list[TariffVersionSummary])
def list_tariff_versions(
    tariff_id: str, tariffs: TariffService = Depends(get_tariff_service)
) -> list[TariffVersionSummary]:
    """Historia cennika, od najnowszej wersji."""
    try:
        return [version_summary(view) for view in tariffs.versions(tariff_id)]
    except TariffNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@tariffs_router.get("/{tariff_id}/versions/{version}", response_model=TariffDefinition)
def get_tariff_version(
    tariff_id: str, version: int, tariffs: TariffService = Depends(get_tariff_service)
) -> TariffDefinition:
    """Definicja taryfy w podanej wersji - ceny, z ktorymi liczono starsze przebiegi."""
    try:
        return TariffDefinition.model_validate(tariffs.version(tariff_id, version).definition)
    except TariffNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


def version_summary(view: TariffVersionView) -> TariffVersionSummary:
    return TariffVersionSummary(
        tariff_id=view.tariff_id,
        version=view.version,
        valid_from=view.valid_from,
        note=view.note,
        created_at=view.created_at,
        created_by=view.created_by,
    )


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
    season, day_type = provider.classify(target)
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


def _summarize_tariff(provider: TariffProvider) -> TariffSummary:
    definition = provider.definition
    return TariffSummary(
        id=definition.id,
        name=definition.name,
        description=definition.description,
        version=provider.version,
        valid_from=definition.valid_from,
        currency=definition.currency,
        prices_include_vat=definition.prices_include_vat,
        co2_intensity_kg_per_kwh=definition.co2_intensity_kg_per_kwh,
        feed_in_price_pln_per_kwh=definition.feed_in_price_pln_per_kwh,
        fixed_fees_monthly_pln=definition.fixed_fees.total_monthly,
        zone_labels={zone: definition.zone_label(zone) for zone in definition.used_zones()},
    )


# ----------------------------------------------------------------------
# Scenariusze
# ----------------------------------------------------------------------
@scenarios_router.get("", response_model=list[ScenarioSummary])
def list_scenarios(
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
) -> list[ScenarioSummary]:
    """Trzy konfiguracje domyslne i wlasne budynki wywolujacego, jako scenariusze."""
    return [
        summarize_scenario(scenario, custom=service.is_custom(scenario.id, workspace))
        for scenario in service.scenarios(workspace)
    ]


@scenarios_router.get("/{scenario_id}", response_model=ScenarioConfig)
def get_scenario(
    scenario_id: str,
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
) -> ScenarioConfig:
    """Pelna konfiguracja scenariusza - budynek, urzadzenia i reguly zgloszen."""
    try:
        return service.scenario(scenario_id, workspace)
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
