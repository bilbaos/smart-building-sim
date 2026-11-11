"""Zasiewanie bazy danymi domyslnymi z plikow - idempotentne, uruchamiane przy starcie.

* taryfy z ``data/tariffs/*.json`` jako wersja 1 cennika,
* urzadzenia z ``data/catalog/devices.yaml`` jako globalne (zatwierdzone, systemowe),
* trzy budynki z ``data/buildings/*.yaml`` jako konfiguracje domyslne,
* pierwsze konto administratora ze zmiennych ``SBS_ADMIN_LOGIN`` i ``SBS_ADMIN_PASSWORD``.

Istniejace rekordy nie sa nadpisywane: zmiany cennikow wprowadzone przez
administratora i dane uzytkownikow przetrwaja kolejne uruchomienia.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.passwords import hash_password, login_problems, normalize_login, password_problems
from app.catalog.catalog import load_builtin_devices
from app.catalog.composer import load_building_specs
from app.core.config import Settings
from app.storage.models import (
    Configuration,
    ConfigurationDevice,
    Device,
    DeviceStatus,
    Tariff,
    TariffVersion,
    User,
    UserRole,
)
from app.tariff.models import TariffDefinition

logger = logging.getLogger(__name__)


class SeedError(RuntimeError):
    """Niepoprawna konfiguracja zasiewu (np. zbyt slabe haslo administratora)."""


@dataclass
class SeedReport:
    tariffs: list[str] = field(default_factory=list)
    devices: list[str] = field(default_factory=list)
    configurations: list[str] = field(default_factory=list)
    admin: str | None = None


def seed_defaults(session: Session, settings: Settings) -> SeedReport:
    report = SeedReport()
    _seed_tariffs(session, settings, report)
    _seed_devices(session, settings, report)
    _seed_configurations(session, settings, report)
    report.admin = ensure_admin(session, settings)
    session.flush()
    return report


def _seed_tariffs(session: Session, settings: Settings, report: SeedReport) -> None:
    directory = settings.tariffs_dir
    if not directory.is_dir():
        return
    for path in sorted(directory.glob("*.json")):
        definition = TariffDefinition.model_validate(json.loads(path.read_text(encoding="utf-8")))
        if session.get(Tariff, definition.id) is not None:
            continue
        session.add(Tariff(id=definition.id, name=definition.name))
        session.add(
            TariffVersion(
                tariff_id=definition.id,
                version=1,
                valid_from=definition.valid_from or date.today(),
                definition=definition.model_dump(mode="json", by_alias=True),
                note=f"Wersja poczatkowa z pliku {path.name}",
            )
        )
        report.tariffs.append(definition.id)
    session.flush()


def _seed_devices(session: Session, settings: Settings, report: SeedReport) -> None:
    if not settings.catalog_path.is_file():
        return
    existing = set(session.scalars(select(Device.slug)))
    for device in load_builtin_devices(settings.catalog_path):
        if device.id in existing:
            continue
        session.add(
            Device(
                slug=device.id,
                category=str(device.category),
                name=device.name,
                data=device.model_dump(mode="json", exclude={"built_in"}),
                owner_id=None,
                author_id=None,
                status=DeviceStatus.APPROVED.value,
                is_system=True,
                review_note="",
            )
        )
        report.devices.append(device.id)
    session.flush()


def _seed_configurations(session: Session, settings: Settings, report: SeedReport) -> None:
    existing = set(session.scalars(select(Configuration.slug)))
    device_ids = dict(session.execute(select(Device.slug, Device.id)).tuples().all())
    for spec in load_building_specs(settings.buildings_dir):
        if spec.id in existing:
            continue
        missing = sorted(set(spec.devices.values()) - set(device_ids))
        if missing:
            logger.warning("Pomijam budynek %s - brak urzadzen: %s", spec.id, ", ".join(missing))
            continue
        configuration = Configuration(
            slug=spec.id,
            name=spec.name,
            owner_id=None,
            is_default=True,
            spec=spec.model_dump(mode="json", exclude={"id", "devices"}),
        )
        configuration.devices = [
            ConfigurationDevice(category=str(category), device_id=device_ids[slug])
            for category, slug in sorted(spec.devices.items())
        ]
        session.add(configuration)
        report.configurations.append(spec.id)
    session.flush()


def ensure_admin(session: Session, settings: Settings) -> str | None:
    """Zaklada konto administratora, jesli podano dane w zmiennych srodowiskowych.

    Istniejace konto o tym loginie nie jest zmieniane - zmienne sluza tylko do
    utworzenia pierwszego administratora, a nie do resetu hasla.
    """
    if not settings.admin_login or settings.admin_password is None:
        return None
    login = normalize_login(settings.admin_login)
    password = settings.admin_password.get_secret_value()
    existing = session.scalar(select(User).where(User.login == login))
    if existing is not None:
        if existing.role != UserRole.ADMIN.value:
            logger.warning("Konto %s istnieje i nie jest administratorem - pomijam", login)
        return None
    problems = login_problems(login) + password_problems(password, login)
    if problems:
        raise SeedError("SBS_ADMIN_LOGIN / SBS_ADMIN_PASSWORD: " + "; ".join(problems))
    session.add(User(login=login, password_hash=hash_password(password), role=UserRole.ADMIN.value))
    session.flush()
    logger.info("Utworzono konto administratora %s", login)
    return login
