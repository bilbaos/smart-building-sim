"""Schemat bazy danych (SQLAlchemy 2, deklaratywnie).

Tabele powstaja wylacznie przez migracje Alembic (``backend/migrations``); ten modul
jest ich zrodlem prawdy przy generowaniu kolejnych rewizji. Konwencja nazw
ograniczen jest jawna, bo SQLite zmienia schemat przez kopiowanie tabeli
(tryb ``batch``) i wymaga nazwanych ograniczen.

Zasady integralnosci:

* Usuniecie uzytkownika kaskadowo usuwa jego sesje, prywatne urzadzenia,
  konfiguracje, przebiegi i porownania. Urzadzenia zatwierdzone jako globalne
  nie maja wlasciciela (``owner_id IS NULL``), wiec zostaja; ich ``author_id``
  przechodzi na NULL.
* Urzadzenia uzytego w konfiguracji nie da sie usunac (``NO ACTION`` sprawdzane na
  koncu instrukcji, dzieki czemu kaskada usuwajaca konfiguracje i urzadzenia
  tego samego uzytkownika przechodzi w jednej instrukcji).
* Wersje cennikow sa niezmienne i nieusuwalne, bo wskazuja na nie przebiegi.
"""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    MetaData,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

LOGIN_MAX_LENGTH = 32
SLUG_MAX_LENGTH = 48
RUN_ID_LENGTH = 32


def now() -> datetime:
    """Czas lokalny serwera bez strefy - ta sama konwencja co w raportach przebiegow."""
    return datetime.now()


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class UserRole(StrEnum):
    USER = "user"
    ADMIN = "admin"


class DeviceStatus(StrEnum):
    """Cykl zycia urzadzenia uzytkownika.

    ``private`` -> ``pending`` (zgloszenie) -> ``approved`` (globalne) albo
    ``rejected`` (z uzasadnieniem). Zgloszenie mozna wycofac, odrzucone poprawic
    i zglosic ponownie, a zatwierdzenie cofnac - urzadzenie wraca wtedy do autora.
    """

    PRIVATE = "private"
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


def _in(values: type[StrEnum]) -> str:
    return ", ".join(f"'{item.value}'" for item in values)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint(f"role IN ({_in(UserRole)})", name="role"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: Login zapisany malymi literami - unikalnosc nie zalezy od wielkosci liter.
    login: Mapped[str] = mapped_column(String(LOGIN_MAX_LENGTH), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), default=UserRole.USER.value)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class UserSession(Base):
    """Sesja zalogowanego uzytkownika. Sesje gosci istnieja tylko w pamieci serwera."""

    __tablename__ = "user_sessions"

    #: Skrot SHA-256 tokenu z ciasteczka - wyciek bazy nie daje gotowych tokenow.
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class Device(Base):
    """Urzadzenie katalogu: globalne (``owner_id IS NULL``) albo prywatne uzytkownika."""

    __tablename__ = "devices"
    __table_args__ = (
        CheckConstraint(f"status IN ({_in(DeviceStatus)})", name="status"),
        # Globalne sa dokladnie urzadzenia zatwierdzone.
        CheckConstraint(
            "(status = 'approved' AND owner_id IS NULL)"
            " OR (status <> 'approved' AND owner_id IS NOT NULL)",
            name="owner_matches_status",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: Identyfikator publiczny, ten sam co ``CatalogDevice.id`` i w opisach budynkow.
    slug: Mapped[str] = mapped_column(String(SLUG_MAX_LENGTH), unique=True)
    category: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(120))
    #: Pelne parametry symulatora (model kategorii z ``app.catalog.models``).
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    author_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    status: Mapped[str] = mapped_column(String(16), index=True)
    #: Urzadzenie z pliku ``data/catalog/devices.yaml`` (zasiane przy inicjalizacji).
    is_system: Mapped[bool] = mapped_column(Boolean, default=False)
    review_note: Mapped[str] = mapped_column(String(500), default="")
    reviewed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    owner: Mapped[User | None] = relationship(foreign_keys=[owner_id])
    author: Mapped[User | None] = relationship(foreign_keys=[author_id])


class Configuration(Base):
    """Budynek (konfiguracja scenariusza): jedna z 3 domyslnych albo uzytkownika."""

    __tablename__ = "configurations"
    __table_args__ = (
        CheckConstraint("NOT is_default OR owner_id IS NULL", name="default_has_no_owner"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    #: Identyfikator publiczny - ``BuildingSpec.id`` i ``scenario_id`` przebiegow.
    slug: Mapped[str] = mapped_column(String(SLUG_MAX_LENGTH), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    #: Pola ``BuildingFields`` bez urzadzen - te sa w ``configuration_devices``.
    spec: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, onupdate=now)

    devices: Mapped[list[ConfigurationDevice]] = relationship(
        back_populates="configuration",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="ConfigurationDevice.category",
    )


class ConfigurationDevice(Base):
    """Urzadzenie wybrane w konfiguracji - po jednym na kategorie."""

    __tablename__ = "configuration_devices"

    configuration_id: Mapped[int] = mapped_column(
        ForeignKey("configurations.id", ondelete="CASCADE"), primary_key=True
    )
    category: Mapped[str] = mapped_column(String(32), primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("devices.id"), index=True)

    configuration: Mapped[Configuration] = relationship(back_populates="devices")
    device: Mapped[Device] = relationship()


class Tariff(Base):
    __tablename__ = "tariffs"

    id: Mapped[str] = mapped_column(String(SLUG_MAX_LENGTH), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class TariffVersion(Base):
    """Niezmienna wersja cennika. Edycja taryfy dopisuje kolejna wersje."""

    __tablename__ = "tariff_versions"
    __table_args__ = (
        UniqueConstraint("tariff_id", "version", name="uq_tariff_versions_tariff_id_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tariff_id: Mapped[str] = mapped_column(ForeignKey("tariffs.id"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    valid_from: Mapped[date] = mapped_column(Date)
    #: Pelna definicja w formacie pliku ``data/tariffs/*.json``.
    definition: Mapped[dict[str, Any]] = mapped_column(JSON)
    note: Mapped[str] = mapped_column(String(500), default="")
    created_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Run(Base):
    """Zapisany przebieg: migawka konfiguracji, uzyty cennik, parametry i wyniki."""

    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(RUN_ID_LENGTH), primary_key=True)
    #: NULL - przebieg systemowy (skrypt CLI), widoczny tylko dla administratora.
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    configuration_id: Mapped[int | None] = mapped_column(
        ForeignKey("configurations.id", ondelete="SET NULL"), index=True
    )
    scenario_id: Mapped[str] = mapped_column(String(SLUG_MAX_LENGTH), index=True)
    #: ``ScenarioConfig`` dokladnie w postaci uzytej w symulacji (z pasmem komfortu).
    configuration_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    tariff_id: Mapped[str] = mapped_column(String(SLUG_MAX_LENGTH), index=True)
    tariff_version_id: Mapped[int] = mapped_column(ForeignKey("tariff_versions.id"), index=True)
    strategy: Mapped[str] = mapped_column(String(64), index=True)
    label: Mapped[str] = mapped_column(String(200), default="")
    start: Mapped[datetime] = mapped_column(DateTime)
    days: Mapped[float] = mapped_column(Float)
    seed: Mapped[int] = mapped_column(Integer)
    step_minutes: Mapped[int] = mapped_column(Integer)
    mode: Mapped[str] = mapped_column(String(16))
    weather_source: Mapped[str] = mapped_column(String(32), default="synthetic")
    #: Parametry wejsciowe zadania (``SimulationRequest``).
    parameters: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)

    import_kwh: Mapped[float] = mapped_column(Float, default=0.0)
    total_cost_pln: Mapped[float] = mapped_column(Float, default=0.0)
    weighted_average_price_pln_per_kwh: Mapped[float] = mapped_column(Float, default=0.0)
    peak_grid_import_kw: Mapped[float] = mapped_column(Float, default=0.0)
    co2_kg: Mapped[float] = mapped_column(Float, default=0.0)
    comfort_acceptable: Mapped[bool] = mapped_column(Boolean, default=True)

    #: Pelny ``RunReport``.
    report: Mapped[dict[str, Any]] = mapped_column(JSON)
    #: Czas obliczen przebiegu (zegar sciany).
    duration_ms: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)

    owner: Mapped[User | None] = relationship()


class RunTimeseries(Base):
    """Szereg czasowy przebiegu jako jeden skompresowany dokument.

    Szereg zawsze czyta sie w calosci (wykres, eksport CSV), nigdy po pojedynczej
    probce, wiec wiersz na probke tylko mnozylby rozmiar bazy i czas zapisu.
    Osobna tabela sprawia, ze listy historii nie wczytuja megabajtow danych.
    """

    __tablename__ = "run_timeseries"

    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    encoding: Mapped[str] = mapped_column(String(16))
    sample_count: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary)


class Comparison(Base):
    """Para przebiegow (bez optymalizacji i z optymalizacja) na wspolnych danych."""

    __tablename__ = "comparisons"

    id: Mapped[str] = mapped_column(String(RUN_ID_LENGTH), primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    baseline_run_id: Mapped[str] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), index=True
    )
    optimized_run_id: Mapped[str] = mapped_column(
        ForeignKey("runs.id", ondelete="CASCADE"), index=True
    )
    scenario_id: Mapped[str] = mapped_column(String(SLUG_MAX_LENGTH), index=True)
    tariff_id: Mapped[str] = mapped_column(String(SLUG_MAX_LENGTH), index=True)
    tariff_version_id: Mapped[int] = mapped_column(ForeignKey("tariff_versions.id"))
    start: Mapped[datetime] = mapped_column(DateTime)
    days: Mapped[float] = mapped_column(Float)
    seed: Mapped[int] = mapped_column(Integer)
    baseline_strategy: Mapped[str] = mapped_column(String(64))
    optimized_strategy: Mapped[str] = mapped_column(String(64))

    cost_saving_pln: Mapped[float] = mapped_column(Float, default=0.0)
    cost_saving_percent: Mapped[float] = mapped_column(Float, default=0.0)
    price_reduction_pln_per_kwh: Mapped[float] = mapped_column(Float, default=0.0)
    annual_saving_pln: Mapped[float] = mapped_column(Float, default=0.0)
    comparable: Mapped[bool] = mapped_column(Boolean, default=True)

    #: Pelny ``ComparisonReport``.
    report: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)

    owner: Mapped[User | None] = relationship()
