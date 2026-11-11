"""Modele odpowiedzi API.

Warstwa HTTP celowo ma wlasne modele - dzieki temu wewnetrzna reprezentacja
symulacji moze sie zmieniac bez zrywania kontraktu z interfejsem uzytkownika.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field

from app.auth.principal import Role
from app.catalog.composer import BuildingFields, BuildingSpec, PreviewParameter
from app.catalog.models import ID_PATTERN, DeviceCategory
from app.metrics.report import RunReport
from app.simulation.runner import SimulationMode, TickSample
from app.storage.models import DeviceStatus
from app.tariff.models import DayType, PricePoint, Season, TariffDefinition, Zone


class RunSummary(BaseModel):
    """Skrocony opis zapisanego przebiegu - do listy historii."""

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
    #: Numer wersji cennika uzytej w przebiegu.
    tariff_version: int | None = None
    #: Czas obliczen (zegar sciany) w milisekundach.
    duration_ms: float | None = None
    #: Wlasciciel - wypelniany tylko w widoku administratora.
    owner_login: str | None = None


class RunInputs(BaseModel):
    """Dane wejsciowe przebiegu - pozwalaja go odtworzyc z tymi samymi cenami."""

    run_id: str
    configuration_snapshot: dict[str, Any] | None
    parameters: dict[str, Any]
    tariff_id: str
    tariff_version: int
    tariff_definition: dict[str, Any]


class SimulationResponse(BaseModel):
    """Odpowiedz na zadanie uruchomienia przebiegu."""

    run_id: str
    mode: SimulationMode
    status: str
    websocket_url: str | None = None
    report: RunReport | None = None


class LiveRunView(BaseModel):
    """Stan przebiegu uruchomionego na zywo."""

    run_id: str
    status: str
    progress: float
    current_time: datetime
    start: datetime
    end: datetime
    scenario_id: str
    tariff_id: str
    strategy: str
    speed_minutes_per_second: float
    comfort_min_c: float | None = None
    comfort_max_c: float | None = None
    error: str | None = None
    last_sample: TickSample | None = None
    report: RunReport | None = None


class DeviceCommandRequest(BaseModel):
    """Reczne polecenie skierowane do urzadzenia w trwajacym przebiegu."""

    device_id: str
    action: str
    payload: dict[str, Any] = Field(default_factory=dict)


class SpeedRequest(BaseModel):
    """Zmiana tempa symulacji w trybie na zywo."""

    minutes_per_second: float = Field(gt=0.0, le=3600.0)


class ComparisonSummary(BaseModel):
    """Skrocony opis zapisanego porownania."""

    id: str
    created_at: datetime
    scenario_id: str
    tariff_id: str
    start: datetime
    days: float
    seed: int
    baseline_strategy: str
    optimized_strategy: str
    cost_saving_pln: float
    cost_saving_percent: float
    price_reduction_pln_per_kwh: float
    annual_saving_pln: float
    comparable: bool
    tariff_version: int | None = None
    owner_login: str | None = None


class TariffSummary(BaseModel):
    """Opis taryfy prezentowany w interfejsie."""

    id: str
    name: str
    description: str
    #: Obowiazujaca (najnowsza) wersja cennika.
    version: int | None = None
    valid_from: date | None = None
    currency: str
    prices_include_vat: bool
    co2_intensity_kg_per_kwh: float
    feed_in_price_pln_per_kwh: float
    fixed_fees_monthly_pln: float
    #: Strefy wystepujace w taryfie z nazwami nadanymi przez sprzedawce.
    zone_labels: dict[Zone, str] = Field(default_factory=dict)


class TariffCurveResponse(BaseModel):
    """Dobowa krzywa cen z podzialem na strefy - podstawa wykresu cenowego."""

    tariff_id: str
    tariff_name: str
    day: date
    season: Season
    day_type: DayType
    points: list[PricePoint]
    min_total: float
    max_total: float
    average_total: float


class ScenarioSummary(BaseModel):
    """Opis scenariusza budynku."""

    id: str
    name: str
    description: str
    location: str
    floor_area_m2: float
    residents: int
    grid_limit_kw: float
    comfort_min_c: float
    comfort_max_c: float
    device_count: int
    shiftable_ids: list[str]
    charger_ids: list[str]
    has_heat_pump: bool
    has_pv: bool
    has_battery: bool
    # Budynek utworzony przez uzytkownika w kreatorze (a nie wbudowany).
    custom: bool = False


class CatalogDeviceView(BaseModel):
    """Urzadzenie katalogu: identyfikacja, zrodlo danych i wartosci pol kategorii."""

    id: str
    category: DeviceCategory
    name: str
    eprel: str | None
    source: str
    #: Urzadzenie globalne (zatwierdzone) - tylko do odczytu dla uzytkownikow.
    built_in: bool
    values: dict[str, float | int | str | None]
    status: DeviceStatus = DeviceStatus.APPROVED
    #: Czy wywolujacy moze zmienic lub usunac urzadzenie.
    editable: bool = False
    review_note: str = ""
    owner_login: str | None = None
    author_login: str | None = None
    updated_at: datetime | None = None


class CatalogDeviceCreate(BaseModel):
    """Nowe urzadzenie; ``id`` moze nadac tylko administrator, inaczej powstaje z nazwy."""

    category: DeviceCategory
    name: str
    id: str | None = None
    eprel: str | None = None
    source: str = ""
    values: dict[str, float | int | str | None] = Field(default_factory=dict)


class CatalogDeviceUpdate(BaseModel):
    """Nowe parametry urzadzenia; kategoria i identyfikator sie nie zmieniaja."""

    name: str
    eprel: str | None = None
    source: str = ""
    values: dict[str, float | int | str | None] = Field(default_factory=dict)


class BuildingDraft(BuildingFields):
    """Budynek z kreatora; ``id`` moze nadac tylko administrator, inaczej powstaje z nazwy."""

    id: str | None = Field(default=None, pattern=ID_PATTERN)


class BuildingView(BaseModel):
    spec: BuildingSpec
    #: Budynek wlasny (edytowalny); False - jedna z konfiguracji domyslnych.
    custom: bool


# ----------------------------------------------------------------------
# Konta i administracja
# ----------------------------------------------------------------------
class Credentials(BaseModel):
    login: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class MeResponse(BaseModel):
    """Biezaca sesja; ``csrf_token`` trzeba odsylac w naglowku ``X-CSRF-Token``."""

    role: Role
    login: str | None = None
    user_id: int | None = None
    csrf_token: str


class UserSummary(BaseModel):
    id: int
    login: str
    role: str
    created_at: datetime
    devices: int
    configurations: int
    runs: int
    comparisons: int


class UserDeletionSummary(BaseModel):
    """Co usunieto razem z kontem, a co zostalo (urzadzenia globalne)."""

    login: str
    private_devices: int
    kept_global_devices: int
    configurations: int
    runs: int
    comparisons: int


class ReviewRequest(BaseModel):
    note: str = Field(default="", max_length=500)


class TariffVersionSummary(BaseModel):
    tariff_id: str
    version: int
    valid_from: date
    note: str
    created_at: datetime
    created_by: str | None


class TariffVersionCreate(BaseModel):
    """Nowa wersja cennika - pelna definicja w formacie pliku taryfy."""

    definition: TariffDefinition
    note: str = Field(default="", max_length=500)


class BuildingPreview(BaseModel):
    """Wyliczone parametry budynku pokazywane przed zapisem."""

    summary: ScenarioSummary
    parameters: list[PreviewParameter]


class StrategyView(BaseModel):
    """Opis dostepnej strategii sterowania."""

    id: str
    name: str
    description: str
    optimizing: bool
