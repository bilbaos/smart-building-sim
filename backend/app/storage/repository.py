"""Repozytoria bazy danych - jedyne miejsce znajace modele ORM.

Kazda metoda otwiera wlasna transakcje i zwraca rekordy domenowe
(``app.services.records``), a nie obiekty ORM. Zapytania o zasoby uzytkownikow
przyjmuja jawny zakres wlasciciela (``OwnerScope`` z ``app.auth.policy``):

* ``int`` - wlasne zasoby uzytkownika (plus globalne tam, gdzie istnieja),
* ``None`` - zasoby systemowe (przebiegi skryptow CLI, tylko globalne urzadzenia),
* ``ALL_OWNERS`` - bez filtra (wylacznie administrator).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import ColumnElement, delete, func, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import InstrumentedAttribute, Session, defer, joinedload, selectinload

from app.auth.policy import ALL_OWNERS, OwnerScope
from app.catalog.composer import BuildingSpec
from app.catalog.errors import CatalogConflictError, CatalogNotFoundError
from app.catalog.models import CatalogDevice, parse_device
from app.metrics.comparison import ComparisonReport
from app.metrics.report import RunReport
from app.services.records import (
    ComparisonEntry,
    ConfigurationEntry,
    DeviceEntry,
    RunEntry,
    RunPayload,
    user_owner_key,
)
from app.storage.codec import ENCODING, decode_samples, encode_samples
from app.storage.database import session_scope
from app.storage.models import (
    Comparison,
    Configuration,
    ConfigurationDevice,
    Device,
    DeviceStatus,
    Run,
    RunTimeseries,
    Tariff,
    TariffVersion,
    User,
    UserRole,
    UserSession,
    now,
)


class LoginTakenError(ValueError):
    """Login jest juz zajety."""


def _owner_clause(
    column: InstrumentedAttribute[int | None], scope: OwnerScope
) -> ColumnElement[bool]:
    if scope == ALL_OWNERS:
        return true()
    if scope is None:
        return column.is_(None)
    return column == scope


# ----------------------------------------------------------------------
# Uzytkownicy i sesje
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class UserView:
    id: int
    login: str
    role: str
    created_at: datetime
    password_hash: str = ""


@dataclass(frozen=True)
class UserStats:
    id: int
    login: str
    role: str
    created_at: datetime
    devices: int
    configurations: int
    runs: int
    comparisons: int


@dataclass(frozen=True)
class UserDeletion:
    """Skutki usuniecia konta - zwracane administratorowi."""

    login: str
    private_devices: int
    kept_global_devices: int
    configurations: int
    runs: int
    comparisons: int


def _user_view(user: User) -> UserView:
    return UserView(
        id=user.id,
        login=user.login,
        role=user.role,
        created_at=user.created_at,
        password_hash=user.password_hash,
    )


class UserRepository:
    def create(self, login: str, password_hash: str, role: UserRole = UserRole.USER) -> UserView:
        try:
            with session_scope() as session:
                user = User(login=login, password_hash=password_hash, role=role.value)
                session.add(user)
                session.flush()
                return _user_view(user)
        except IntegrityError as exc:
            raise LoginTakenError(f"Login {login!r} jest zajety") from exc

    def by_login(self, login: str) -> UserView | None:
        with session_scope() as session:
            user = session.scalar(select(User).where(User.login == login))
            return None if user is None else _user_view(user)

    def get(self, user_id: int) -> UserView | None:
        with session_scope() as session:
            user = session.get(User, user_id)
            return None if user is None else _user_view(user)

    def set_password_hash(self, user_id: int, password_hash: str) -> None:
        with session_scope() as session:
            session.execute(
                update(User).where(User.id == user_id).values(password_hash=password_hash)
            )

    def list_with_stats(self) -> list[UserStats]:
        def count(column: InstrumentedAttribute[int | None]) -> Any:
            return select(func.count()).where(column == User.id).correlate(User).scalar_subquery()

        with session_scope() as session:
            rows = session.execute(
                select(
                    User,
                    count(Device.owner_id),
                    count(Configuration.owner_id),
                    count(Run.owner_id),
                    count(Comparison.owner_id),
                ).order_by(User.created_at, User.id)
            ).all()
            return [
                UserStats(
                    id=user.id,
                    login=user.login,
                    role=user.role,
                    created_at=user.created_at,
                    devices=devices,
                    configurations=configurations,
                    runs=runs,
                    comparisons=comparisons,
                )
                for user, devices, configurations, runs, comparisons in rows
            ]

    def delete(self, user_id: int) -> UserDeletion | None:
        """Usuwa konto; kaskady w bazie usuwaja sesje, prywatne zasoby i przebiegi.

        Urzadzenia zatwierdzone nie maja wlasciciela, wiec zostaja jako globalne -
        klucz ``author_id`` przechodzi na NULL, a konfiguracje innych uzytkownikow
        nadal na nie wskazuja.
        """
        with session_scope() as session:
            user = session.get(User, user_id)
            if user is None:
                return None
            result = UserDeletion(
                login=user.login,
                private_devices=_count(session, Device, Device.owner_id == user_id),
                kept_global_devices=_count(
                    session,
                    Device,
                    Device.author_id == user_id,
                    Device.status == DeviceStatus.APPROVED.value,
                ),
                configurations=_count(session, Configuration, Configuration.owner_id == user_id),
                runs=_count(session, Run, Run.owner_id == user_id),
                comparisons=_count(session, Comparison, Comparison.owner_id == user_id),
            )
            session.execute(delete(User).where(User.id == user_id))
            return result


def _count(session: Session, model: type[Any], *criteria: ColumnElement[bool]) -> int:
    return int(session.scalar(select(func.count()).select_from(model).where(*criteria)) or 0)


class SessionRepository:
    #: Co ile najczesciej zapisywac znacznik aktywnosci (zeby nie pisac przy kazdym zadaniu).
    TOUCH_INTERVAL_S = 300

    def create(self, session_id: str, user_id: int, csrf_token: str, expires_at: datetime) -> None:
        with session_scope() as session:
            session.add(
                UserSession(
                    id=session_id, user_id=user_id, csrf_token=csrf_token, expires_at=expires_at
                )
            )

    def resolve(self, session_id: str) -> tuple[UserView, str] | None:
        """Uzytkownik i token CSRF waznej sesji; wygasla sesja jest usuwana."""
        with session_scope() as session:
            row = session.execute(
                select(UserSession, User)
                .join(User, User.id == UserSession.user_id)
                .where(UserSession.id == session_id)
            ).first()
            if row is None:
                return None
            record, user = row
            moment = now()
            if record.expires_at <= moment:
                session.delete(record)
                return None
            if (moment - record.last_seen_at).total_seconds() > self.TOUCH_INTERVAL_S:
                record.last_seen_at = moment
            return _user_view(user), record.csrf_token

    def delete(self, session_id: str) -> None:
        with session_scope() as session:
            session.execute(delete(UserSession).where(UserSession.id == session_id))

    def delete_for_user(self, user_id: int) -> None:
        with session_scope() as session:
            session.execute(delete(UserSession).where(UserSession.user_id == user_id))

    def purge_expired(self) -> int:
        with session_scope() as session:
            result = session.execute(delete(UserSession).where(UserSession.expires_at <= now()))
            return int(getattr(result, "rowcount", 0) or 0)


# ----------------------------------------------------------------------
# Urzadzenia
# ----------------------------------------------------------------------
def _device_entry(row: Device) -> DeviceEntry:
    status = DeviceStatus(row.status)
    device = parse_device({**row.data, "id": row.slug}).model_copy(
        update={"built_in": status is DeviceStatus.APPROVED}
    )
    return DeviceEntry(
        device=device,
        status=status,
        owner_key=user_owner_key(row.owner_id),
        owner_id=row.owner_id,
        owner_login=row.owner.login if row.owner is not None else None,
        author_id=row.author_id,
        author_login=row.author.login if row.author is not None else None,
        review_note=row.review_note,
        is_system=row.is_system,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def device_data(device: CatalogDevice) -> dict[str, Any]:
    data: dict[str, Any] = device.model_dump(mode="json", exclude={"built_in"})
    return data


def _devices_query() -> Any:
    return select(Device).options(joinedload(Device.owner), joinedload(Device.author))


class DeviceRepository:
    def list_global(self) -> list[DeviceEntry]:
        with session_scope() as session:
            rows = session.scalars(
                _devices_query()
                .where(Device.status == DeviceStatus.APPROVED.value)
                .order_by(Device.id)
            )
            return [_device_entry(row) for row in rows]

    def list_owned(self, owner_id: int) -> list[DeviceEntry]:
        with session_scope() as session:
            rows = session.scalars(
                _devices_query().where(Device.owner_id == owner_id).order_by(Device.id)
            )
            return [_device_entry(row) for row in rows]

    def list_all(self, status: DeviceStatus | None = None) -> list[DeviceEntry]:
        """Wszystkie urzadzenia - widok administratora."""
        query = _devices_query().order_by(Device.updated_at.desc(), Device.id)
        if status is not None:
            query = query.where(Device.status == status.value)
        with session_scope() as session:
            return [_device_entry(row) for row in session.scalars(query)]

    def get(self, slug: str, scope: OwnerScope) -> DeviceEntry | None:
        """Urzadzenie widoczne w zakresie: globalne albo wlasne (``ALL_OWNERS`` - kazde)."""
        visible = (
            true()
            if scope == ALL_OWNERS
            else or_(
                Device.status == DeviceStatus.APPROVED.value,
                _owner_clause(Device.owner_id, scope) if scope is not None else false_clause(),
            )
        )
        with session_scope() as session:
            row = session.scalar(_devices_query().where(Device.slug == slug, visible))
            return None if row is None else _device_entry(row)

    def slug_exists(self, slug: str) -> bool:
        with session_scope() as session:
            return session.scalar(select(Device.id).where(Device.slug == slug)) is not None

    def add(
        self,
        device: CatalogDevice,
        status: DeviceStatus,
        owner_id: int | None,
        author_id: int | None,
        *,
        is_system: bool = False,
    ) -> DeviceEntry:
        try:
            with session_scope() as session:
                row = Device(
                    slug=device.id,
                    category=str(device.category),
                    name=device.name,
                    data=device_data(device),
                    owner_id=owner_id,
                    author_id=author_id,
                    status=status.value,
                    is_system=is_system,
                    review_note="",
                )
                session.add(row)
                session.flush()
                session.refresh(row, ["owner", "author"])
                return _device_entry(row)
        except IntegrityError as exc:
            raise CatalogConflictError(f"Urzadzenie o id {device.id!r} juz istnieje") from exc

    def update(
        self, slug: str, device: CatalogDevice, status: DeviceStatus, scope: OwnerScope
    ) -> DeviceEntry:
        with session_scope() as session:
            row = session.scalar(
                _devices_query().where(Device.slug == slug, _owner_clause(Device.owner_id, scope))
            )
            if row is None:
                raise CatalogNotFoundError(f"Nie ma urzadzenia {slug!r}")
            row.name = device.name
            row.data = device_data(device.model_copy(update={"id": slug}))
            row.status = status.value
            row.updated_at = now()
            session.flush()
            return _device_entry(row)

    def set_status(
        self,
        slug: str,
        status: DeviceStatus,
        *,
        owner_id: int | None,
        scope: OwnerScope,
        reviewer_id: int | None = None,
        note: str | None = None,
    ) -> DeviceEntry:
        with session_scope() as session:
            row = session.scalar(
                _devices_query().where(Device.slug == slug, _owner_clause(Device.owner_id, scope))
            )
            if row is None:
                raise CatalogNotFoundError(f"Nie ma urzadzenia {slug!r}")
            row.status = status.value
            row.owner_id = owner_id
            if note is not None:
                row.review_note = note
            if reviewer_id is not None:
                row.reviewed_by_id = reviewer_id
                row.reviewed_at = now()
            row.updated_at = now()
            session.flush()
            session.refresh(row, ["owner", "author"])
            return _device_entry(row)

    def usage(self, slug: str) -> list[tuple[str, int | None]]:
        """Konfiguracje uzywajace urzadzenia: (slug konfiguracji, wlasciciel)."""
        with session_scope() as session:
            rows = session.execute(
                select(Configuration.slug, Configuration.owner_id)
                .join(ConfigurationDevice, ConfigurationDevice.configuration_id == Configuration.id)
                .join(Device, Device.id == ConfigurationDevice.device_id)
                .where(Device.slug == slug)
                .order_by(Configuration.slug)
            ).all()
            return [(row[0], row[1]) for row in rows]

    def delete(self, slug: str, scope: OwnerScope) -> bool:
        with session_scope() as session:
            result = session.execute(
                delete(Device).where(Device.slug == slug, _owner_clause(Device.owner_id, scope))
            )
            return bool(getattr(result, "rowcount", 0))


def false_clause() -> ColumnElement[bool]:
    return ~true()


# ----------------------------------------------------------------------
# Konfiguracje
# ----------------------------------------------------------------------
def _configuration_entry(row: Configuration) -> ConfigurationEntry:
    spec = BuildingSpec.model_validate(
        {
            **row.spec,
            "id": row.slug,
            "devices": {link.category: link.device.slug for link in row.devices},
        }
    )
    return ConfigurationEntry(
        spec=spec,
        owner_key=user_owner_key(row.owner_id),
        owner_id=row.owner_id,
        is_default=row.is_default,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _configurations_query() -> Any:
    return select(Configuration).options(
        selectinload(Configuration.devices).joinedload(ConfigurationDevice.device)
    )


def _spec_data(spec: BuildingSpec) -> dict[str, Any]:
    data: dict[str, Any] = spec.model_dump(mode="json", exclude={"id", "devices"})
    return data


def _device_links(session: Session, spec: BuildingSpec) -> list[ConfigurationDevice]:
    slugs = {str(category): slug for category, slug in spec.devices.items()}
    found = {
        row.slug: row.id
        for row in session.scalars(select(Device).where(Device.slug.in_(slugs.values())))
    }
    missing = sorted(set(slugs.values()) - set(found))
    if missing:
        raise CatalogNotFoundError(f"Nie ma urzadzen w katalogu: {', '.join(missing)}")
    return [
        ConfigurationDevice(category=category, device_id=found[slug])
        for category, slug in sorted(slugs.items())
    ]


class ConfigurationRepository:
    def list_defaults(self) -> list[ConfigurationEntry]:
        with session_scope() as session:
            rows = session.scalars(
                _configurations_query()
                .where(Configuration.is_default.is_(True))
                .order_by(Configuration.slug)
            )
            return [_configuration_entry(row) for row in rows]

    def list_owned(self, owner_id: int) -> list[ConfigurationEntry]:
        with session_scope() as session:
            rows = session.scalars(
                _configurations_query()
                .where(Configuration.owner_id == owner_id)
                .order_by(Configuration.created_at, Configuration.id)
            )
            return [_configuration_entry(row) for row in rows]

    def get(self, slug: str, scope: OwnerScope) -> ConfigurationEntry | None:
        """Konfiguracja domyslna albo wlasna w zakresie wywolujacego."""
        visible = or_(
            Configuration.is_default.is_(True),
            _owner_clause(Configuration.owner_id, scope) if scope is not None else false_clause(),
        )
        with session_scope() as session:
            row = session.scalar(_configurations_query().where(Configuration.slug == slug, visible))
            return None if row is None else _configuration_entry(row)

    def slug_exists(self, slug: str) -> bool:
        with session_scope() as session:
            return (
                session.scalar(select(Configuration.id).where(Configuration.slug == slug))
                is not None
            )

    def add(
        self, spec: BuildingSpec, owner_id: int | None, *, is_default: bool = False
    ) -> ConfigurationEntry:
        try:
            with session_scope() as session:
                row = Configuration(
                    slug=spec.id,
                    name=spec.name,
                    owner_id=owner_id,
                    is_default=is_default,
                    spec=_spec_data(spec),
                )
                row.devices = _device_links(session, spec)
                session.add(row)
                session.flush()
                return _configuration_entry(row)
        except IntegrityError as exc:
            raise CatalogConflictError(f"Budynek o id {spec.id!r} juz istnieje") from exc

    def update(self, spec: BuildingSpec, owner_id: int) -> ConfigurationEntry:
        with session_scope() as session:
            row = session.scalar(
                _configurations_query().where(
                    Configuration.slug == spec.id, Configuration.owner_id == owner_id
                )
            )
            if row is None:
                raise CatalogNotFoundError(f"Nie ma budynku {spec.id!r}")
            row.name = spec.name
            row.spec = _spec_data(spec)
            row.devices = _device_links(session, spec)
            row.updated_at = now()
            session.flush()
            return _configuration_entry(row)

    def delete(self, slug: str, owner_id: int) -> bool:
        with session_scope() as session:
            result = session.execute(
                delete(Configuration).where(
                    Configuration.slug == slug, Configuration.owner_id == owner_id
                )
            )
            return bool(getattr(result, "rowcount", 0))


# ----------------------------------------------------------------------
# Taryfy i wersje cennikow
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class TariffVersionView:
    id: int
    tariff_id: str
    version: int
    valid_from: date
    definition: dict[str, Any]
    note: str
    created_at: datetime
    created_by: str | None


def _version_view(row: TariffVersion, created_by: str | None) -> TariffVersionView:
    return TariffVersionView(
        id=row.id,
        tariff_id=row.tariff_id,
        version=row.version,
        valid_from=row.valid_from,
        definition=row.definition,
        note=row.note,
        created_at=row.created_at,
        created_by=created_by,
    )


def _versions_query() -> Any:
    return select(TariffVersion, User.login).outerjoin(User, User.id == TariffVersion.created_by_id)


class TariffRepository:
    def current_versions(self) -> list[TariffVersionView]:
        """Najnowsza wersja kazdej taryfy."""
        latest = (
            select(TariffVersion.tariff_id, func.max(TariffVersion.version).label("version"))
            .group_by(TariffVersion.tariff_id)
            .subquery()
        )
        with session_scope() as session:
            rows = session.execute(
                _versions_query()
                .join(
                    latest,
                    (latest.c.tariff_id == TariffVersion.tariff_id)
                    & (latest.c.version == TariffVersion.version),
                )
                .order_by(TariffVersion.tariff_id)
            ).all()
            return [_version_view(row, login) for row, login in rows]

    def versions(self, tariff_id: str) -> list[TariffVersionView]:
        with session_scope() as session:
            rows = session.execute(
                _versions_query()
                .where(TariffVersion.tariff_id == tariff_id)
                .order_by(TariffVersion.version.desc())
            ).all()
            return [_version_view(row, login) for row, login in rows]

    def get_version(self, tariff_id: str, version: int) -> TariffVersionView | None:
        with session_scope() as session:
            row = session.execute(
                _versions_query().where(
                    TariffVersion.tariff_id == tariff_id, TariffVersion.version == version
                )
            ).first()
            return None if row is None else _version_view(row[0], row[1])

    def get_version_by_id(self, version_id: int) -> TariffVersionView | None:
        with session_scope() as session:
            row = session.execute(_versions_query().where(TariffVersion.id == version_id)).first()
            return None if row is None else _version_view(row[0], row[1])

    def tariff_exists(self, tariff_id: str) -> bool:
        with session_scope() as session:
            return session.get(Tariff, tariff_id) is not None

    def add_version(
        self,
        tariff_id: str,
        name: str,
        valid_from: date,
        definition: dict[str, Any],
        *,
        note: str = "",
        created_by_id: int | None = None,
    ) -> TariffVersionView:
        """Dopisuje kolejna wersje (pierwsza zaklada taryfe). Istniejacych sie nie zmienia."""
        with session_scope() as session:
            tariff = session.get(Tariff, tariff_id)
            if tariff is None:
                session.add(Tariff(id=tariff_id, name=name))
            else:
                tariff.name = name
            latest = session.scalar(
                select(func.max(TariffVersion.version)).where(TariffVersion.tariff_id == tariff_id)
            )
            row = TariffVersion(
                tariff_id=tariff_id,
                version=(latest or 0) + 1,
                valid_from=valid_from,
                definition=definition,
                note=note,
                created_by_id=created_by_id,
            )
            session.add(row)
            session.flush()
            creator = session.get(User, created_by_id) if created_by_id is not None else None
            return _version_view(row, creator.login if creator is not None else None)


# ----------------------------------------------------------------------
# Przebiegi i porownania
# ----------------------------------------------------------------------
def _run_entry(row: Run, version: int | None, owner_login: str | None) -> RunEntry:
    return RunEntry(
        id=row.id,
        created_at=row.created_at,
        scenario_id=row.scenario_id,
        tariff_id=row.tariff_id,
        strategy=row.strategy,
        label=row.label,
        start=row.start,
        days=row.days,
        seed=row.seed,
        mode=row.mode,
        weather_source=row.weather_source,
        import_kwh=row.import_kwh,
        total_cost_pln=row.total_cost_pln,
        weighted_average_price_pln_per_kwh=row.weighted_average_price_pln_per_kwh,
        peak_grid_import_kw=row.peak_grid_import_kw,
        co2_kg=row.co2_kg,
        comfort_acceptable=row.comfort_acceptable,
        tariff_version=version,
        duration_ms=row.duration_ms,
        owner_id=row.owner_id,
        owner_login=owner_login,
    )


def _comparison_entry(
    row: Comparison, version: int | None, owner_login: str | None
) -> ComparisonEntry:
    return ComparisonEntry(
        id=row.id,
        created_at=row.created_at,
        scenario_id=row.scenario_id,
        tariff_id=row.tariff_id,
        start=row.start,
        days=row.days,
        seed=row.seed,
        baseline_run_id=row.baseline_run_id,
        optimized_run_id=row.optimized_run_id,
        baseline_strategy=row.baseline_strategy,
        optimized_strategy=row.optimized_strategy,
        cost_saving_pln=row.cost_saving_pln,
        cost_saving_percent=row.cost_saving_percent,
        price_reduction_pln_per_kwh=row.price_reduction_pln_per_kwh,
        annual_saving_pln=row.annual_saving_pln,
        comparable=row.comparable,
        tariff_version=version,
        owner_id=row.owner_id,
        owner_login=owner_login,
    )


@dataclass(frozen=True)
class RunInputs:
    """Dane wejsciowe przebiegu: migawka konfiguracji, parametry i uzyty cennik."""

    run_id: str
    configuration_snapshot: dict[str, Any] | None
    parameters: dict[str, Any]
    tariff_id: str
    tariff_version: int
    tariff_definition: dict[str, Any]


def _runs_query() -> Any:
    return (
        select(Run, TariffVersion.version, User.login)
        .join(TariffVersion, TariffVersion.id == Run.tariff_version_id)
        .outerjoin(User, User.id == Run.owner_id)
        .options(defer(Run.report), defer(Run.configuration_snapshot), defer(Run.parameters))
    )


def _comparisons_query() -> Any:
    return (
        select(Comparison, TariffVersion.version, User.login)
        .join(TariffVersion, TariffVersion.id == Comparison.tariff_version_id)
        .outerjoin(User, User.id == Comparison.owner_id)
        .options(defer(Comparison.report))
    )


class RunRepository:
    def save_run(self, payload: RunPayload, owner_id: int | None) -> RunEntry:
        report = payload.report
        with session_scope() as session:
            version_id = payload.tariff_version_id or self._latest_version_id(
                session, report.tariff_id
            )
            configuration_id = session.scalar(
                select(Configuration.id).where(Configuration.slug == report.scenario_id)
            )
            row = Run(
                id=report.run_id,
                owner_id=owner_id,
                configuration_id=configuration_id,
                scenario_id=report.scenario_id,
                configuration_snapshot=payload.snapshot,
                tariff_id=report.tariff_id,
                tariff_version_id=version_id,
                strategy=report.strategy,
                label=report.label,
                start=report.start,
                days=report.days,
                seed=report.seed,
                step_minutes=payload.step_minutes,
                mode=payload.mode,
                weather_source=report.weather_source,
                parameters=payload.parameters,
                import_kwh=report.energy.import_kwh,
                total_cost_pln=report.cost.total_pln,
                weighted_average_price_pln_per_kwh=report.weighted_average_price_pln_per_kwh,
                peak_grid_import_kw=report.peak_grid_import_kw,
                co2_kg=report.co2_kg,
                comfort_acceptable=report.comfort.is_acceptable,
                report=report.model_dump(mode="json"),
                duration_ms=payload.duration_ms,
            )
            stored = session.merge(row)
            session.merge(
                RunTimeseries(
                    run_id=report.run_id,
                    encoding=ENCODING,
                    sample_count=len(payload.samples),
                    data=encode_samples(payload.samples),
                )
            )
            session.flush()
            version = session.scalar(
                select(TariffVersion.version).where(TariffVersion.id == version_id)
            )
            return _run_entry(stored, version, None)

    def save_comparison(
        self,
        comparison: ComparisonReport,
        baseline_strategy: str,
        optimized_strategy: str,
        owner_id: int | None,
    ) -> ComparisonEntry:
        with session_scope() as session:
            version_id = session.scalar(
                select(Run.tariff_version_id).where(Run.id == comparison.baseline.run_id)
            ) or self._latest_version_id(session, comparison.tariff_id)
            entry = ComparisonEntry.from_report(
                comparison, baseline_strategy, optimized_strategy, owner_id=owner_id
            )
            session.merge(
                Comparison(
                    id=entry.id,
                    owner_id=owner_id,
                    baseline_run_id=entry.baseline_run_id,
                    optimized_run_id=entry.optimized_run_id,
                    scenario_id=entry.scenario_id,
                    tariff_id=entry.tariff_id,
                    tariff_version_id=version_id,
                    start=entry.start,
                    days=entry.days,
                    seed=entry.seed,
                    baseline_strategy=baseline_strategy,
                    optimized_strategy=optimized_strategy,
                    cost_saving_pln=entry.cost_saving_pln,
                    cost_saving_percent=entry.cost_saving_percent,
                    price_reduction_pln_per_kwh=entry.price_reduction_pln_per_kwh,
                    annual_saving_pln=entry.annual_saving_pln,
                    comparable=entry.comparable,
                    report=comparison.model_dump(mode="json"),
                )
            )
            return entry

    @staticmethod
    def _latest_version_id(session: Session, tariff_id: str) -> int:
        version_id = session.scalar(
            select(TariffVersion.id)
            .where(TariffVersion.tariff_id == tariff_id)
            .order_by(TariffVersion.version.desc())
            .limit(1)
        )
        if version_id is None:
            raise CatalogNotFoundError(f"Taryfa {tariff_id!r} nie ma zapisanego cennika")
        return int(version_id)

    # ------------------------------------------------------------------
    # Odczyt
    # ------------------------------------------------------------------
    def list_runs(self, scope: OwnerScope, limit: int = 50) -> list[RunEntry]:
        with session_scope() as session:
            rows = session.execute(
                _runs_query()
                .where(_owner_clause(Run.owner_id, scope))
                .order_by(Run.created_at.desc())
                .limit(limit)
            ).all()
            return [_run_entry(row, version, login) for row, version, login in rows]

    def get_run(self, run_id: str, scope: OwnerScope) -> RunEntry | None:
        with session_scope() as session:
            row = session.execute(
                _runs_query().where(Run.id == run_id, _owner_clause(Run.owner_id, scope))
            ).first()
            return None if row is None else _run_entry(row[0], row[1], row[2])

    def get_run_report(self, run_id: str, scope: OwnerScope) -> RunReport | None:
        with session_scope() as session:
            raw = session.scalar(
                select(Run.report).where(Run.id == run_id, _owner_clause(Run.owner_id, scope))
            )
            return None if raw is None else RunReport.model_validate(raw)

    def get_run_samples(self, run_id: str, scope: OwnerScope) -> list[dict[str, Any]] | None:
        with session_scope() as session:
            row = session.execute(
                select(RunTimeseries.data, RunTimeseries.encoding)
                .join(Run, Run.id == RunTimeseries.run_id)
                .where(Run.id == run_id, _owner_clause(Run.owner_id, scope))
            ).first()
            return None if row is None else decode_samples(row[0], row[1])

    def get_run_inputs(self, run_id: str, scope: OwnerScope) -> RunInputs | None:
        with session_scope() as session:
            row = session.execute(
                select(Run, TariffVersion)
                .join(TariffVersion, TariffVersion.id == Run.tariff_version_id)
                .where(Run.id == run_id, _owner_clause(Run.owner_id, scope))
            ).first()
            if row is None:
                return None
            run, version = row
            return RunInputs(
                run_id=run.id,
                configuration_snapshot=run.configuration_snapshot,
                parameters=run.parameters,
                tariff_id=run.tariff_id,
                tariff_version=version.version,
                tariff_definition=version.definition,
            )

    def delete_run(self, run_id: str, scope: OwnerScope) -> bool:
        """Usuwa przebieg wraz z szeregiem czasowym i porownaniami, w ktorych wystepuje."""
        with session_scope() as session:
            result = session.execute(
                delete(Run).where(Run.id == run_id, _owner_clause(Run.owner_id, scope))
            )
            return bool(getattr(result, "rowcount", 0))

    def list_comparisons(self, scope: OwnerScope, limit: int = 50) -> list[ComparisonEntry]:
        with session_scope() as session:
            rows = session.execute(
                _comparisons_query()
                .where(_owner_clause(Comparison.owner_id, scope))
                .order_by(Comparison.created_at.desc())
                .limit(limit)
            ).all()
            return [_comparison_entry(row, version, login) for row, version, login in rows]

    def get_comparison(self, comparison_id: str, scope: OwnerScope) -> ComparisonReport | None:
        with session_scope() as session:
            raw = session.scalar(
                select(Comparison.report).where(
                    Comparison.id == comparison_id, _owner_clause(Comparison.owner_id, scope)
                )
            )
            return None if raw is None else ComparisonReport.model_validate(raw)
