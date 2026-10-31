"""Model danych historii przebiegow (SQLite przez SQLModel).

Kolumny skalarne sluza do szybkiego listowania i sortowania w interfejsie, a pelne
raporty oraz szeregi czasowe przechowywane sa jako dokumenty JSON. Taki uklad
pozwala rozwijac strukture raportu bez migracji bazy - istotne w projekcie
badawczym, w ktorym zestaw wskaznikow jeszcze ewoluuje.
"""

from __future__ import annotations

from datetime import datetime

from sqlmodel import Field, SQLModel


class SimulationRunRecord(SQLModel, table=True):
    """Zapisany wynik pojedynczego przebiegu."""

    __tablename__ = "simulation_runs"

    id: str = Field(primary_key=True)
    created_at: datetime = Field(default_factory=datetime.now, index=True)

    scenario_id: str = Field(index=True)
    tariff_id: str = Field(index=True)
    strategy: str = Field(index=True)
    label: str = ""
    start: datetime
    days: float
    seed: int
    step_minutes: int
    mode: str
    weather_source: str = "synthetic"

    import_kwh: float = 0.0
    total_cost_pln: float = 0.0
    weighted_average_price_pln_per_kwh: float = 0.0
    peak_grid_import_kw: float = 0.0
    co2_kg: float = 0.0
    comfort_acceptable: bool = True

    #: Pelny ``RunReport`` w postaci JSON.
    report_json: str = ""
    #: Szereg czasowy (lista ``TickSample``) w postaci JSON.
    samples_json: str = "[]"


class ComparisonRecord(SQLModel, table=True):
    """Zapisane porownanie przebiegu bazowego z zoptymalizowanym."""

    __tablename__ = "comparisons"

    id: str = Field(primary_key=True)
    created_at: datetime = Field(default_factory=datetime.now, index=True)

    scenario_id: str = Field(index=True)
    tariff_id: str = Field(index=True)
    start: datetime
    days: float
    seed: int

    baseline_run_id: str
    optimized_run_id: str
    baseline_strategy: str
    optimized_strategy: str

    cost_saving_pln: float = 0.0
    cost_saving_percent: float = 0.0
    price_reduction_pln_per_kwh: float = 0.0
    annual_saving_pln: float = 0.0
    comparable: bool = True

    #: Pelny ``ComparisonReport`` w postaci JSON.
    report_json: str = ""


class CatalogDeviceRecord(SQLModel, table=True):
    """Urzadzenie dodane do katalogu przez uzytkownika."""

    __tablename__ = "catalog_devices"

    id: str = Field(primary_key=True)
    created_at: datetime = Field(default_factory=datetime.now, index=True)
    category: str = Field(index=True)
    name: str = ""

    #: Pelne dane urzadzenia (model kategorii z ``app.catalog.models``) w postaci JSON.
    data_json: str = ""


class BuildingRecord(SQLModel, table=True):
    """Budynek utworzony w kreatorze."""

    __tablename__ = "buildings"

    id: str = Field(primary_key=True)
    created_at: datetime = Field(default_factory=datetime.now, index=True)
    name: str = ""

    #: ``BuildingSpec`` w postaci JSON.
    spec_json: str = ""
