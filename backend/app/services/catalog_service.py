"""Katalog urzadzen i budynkow widziany przez konkretnego wywolujacego.

Katalog to urzadzenia globalne (zatwierdzone) i wlasne, a scenariusze to trzy
konfiguracje domyslne i konfiguracje wlasne. Oba zbiory sa skladane przy kazdym
zadaniu z danych przestrzeni roboczej (``Workspace``), wiec zmiana wprowadzona
przez jednego uzytkownika nie jest widoczna dla innych, a zatwierdzenie urzadzenia
przez administratora - od razu dla wszystkich.
"""

from __future__ import annotations

import logging
import re
import secrets
import unicodedata
from collections.abc import Callable, Iterable

from app.auth import policy
from app.auth.errors import AccessDeniedError
from app.catalog.catalog import DeviceCatalog
from app.catalog.composer import BuildingSpec, compose_scenario
from app.catalog.errors import (
    BuildingCompositionError,
    CatalogConflictError,
    CatalogNotFoundError,
)
from app.catalog.models import CatalogDevice
from app.services.records import ConfigurationEntry, DeviceEntry
from app.services.workspace import Workspace
from app.simulation.scenario import ScenarioConfig
from app.storage.models import DeviceStatus
from app.storage.repository import ConfigurationRepository, DeviceRepository

logger = logging.getLogger(__name__)

ID_MAX_LENGTH = 48
#: Losowy przyrostek identyfikatorow zasobow uzytkownikow (6 znakow szesnastkowych).
SUFFIX_BYTES = 3
# Rozklad NFKD nie rozbija litery l z kreska na l i znak diakrytyczny.
_UNDECOMPOSABLE = str.maketrans({"ł": "l", "Ł": "L"})


def slugify(name: str, max_length: int = ID_MAX_LENGTH - 4) -> str:
    normalized = unicodedata.normalize("NFKD", name.translate(_UNDECOMPOSABLE))
    ascii_name = normalized.encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:max_length]
    return base.strip("-") or "element"


def make_id(name: str, taken: Iterable[str]) -> str:
    """Id z nazwy (male litery ASCII, cyfry, myslniki), unikalne wzgledem ``taken``."""
    base = slugify(name)
    used = set(taken)
    candidate, suffix = base, 2
    while candidate in used:
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


def _new_id(
    name: str, explicit: str | None, workspace: Workspace, is_taken: Callable[[str], bool]
) -> str:
    """Identyfikator nowego zasobu.

    Wlasny identyfikator moze nadac tylko administrator. Uzytkownik i gosc dostaja
    nazwe z losowym przyrostkiem - zajetosc identyfikatora nie zdradza wtedy, ze
    inny uzytkownik ma zasob o podobnej nazwie.
    """
    principal = workspace.principal
    is_admin = principal is None or principal.is_admin
    if explicit:
        if not is_admin:
            raise AccessDeniedError("Wlasny identyfikator moze nadac tylko administrator")
        return explicit
    if is_admin:
        base, suffix = slugify(name), 2
        candidate = base
        while is_taken(candidate):
            candidate = f"{base}-{suffix}"
            suffix += 1
        return candidate
    base = slugify(name, ID_MAX_LENGTH - 2 * SUFFIX_BYTES - 1)
    while True:
        candidate = f"{base}-{secrets.token_hex(SUFFIX_BYTES)}"
        if not is_taken(candidate):
            return candidate


class CatalogService:
    """Sklada katalog i scenariusze dla przestrzeni roboczej wywolujacego."""

    def __init__(
        self,
        devices: DeviceRepository | None = None,
        configurations: ConfigurationRepository | None = None,
    ) -> None:
        self.devices = devices or DeviceRepository()
        self.configurations = configurations or ConfigurationRepository()

    # ------------------------------------------------------------------
    # Odczyt
    # ------------------------------------------------------------------
    def device_entries(self, workspace: Workspace) -> list[DeviceEntry]:
        """Urzadzenia globalne i wlasne; wlasne o id zajetym przez globalne sa pomijane."""
        global_entries = self.devices.list_global()
        taken = {entry.slug for entry in global_entries}
        own = []
        for entry in workspace.own_devices():
            if entry.slug in taken:
                logger.warning("Pomijam urzadzenie %s - id zajete przez globalne", entry.slug)
                continue
            own.append(entry)
        return [*global_entries, *own]

    def catalog(self, workspace: Workspace) -> DeviceCatalog:
        return DeviceCatalog(entry.device for entry in self.device_entries(workspace))

    def ordered_entries(self, workspace: Workspace) -> list[DeviceEntry]:
        """Jak ``device_entries``, w kolejnosci katalogu (kategoria, globalne, nazwa)."""
        entries = {entry.slug: entry for entry in self.device_entries(workspace)}
        return [
            entries[device.id]
            for device in DeviceCatalog(entry.device for entry in entries.values()).devices()
        ]

    def configuration_entries(self, workspace: Workspace) -> list[ConfigurationEntry]:
        defaults = self.configurations.list_defaults()
        taken = {entry.slug for entry in defaults}
        return [
            *defaults,
            *(item for item in workspace.own_configurations() if item.slug not in taken),
        ]

    def scenarios(self, workspace: Workspace) -> dict[str, ScenarioConfig]:
        """Scenariusze wywolujacego; budynek, ktorego nie da sie zlozyc, jest pomijany."""
        catalog = self.catalog(workspace)
        scenarios: dict[str, ScenarioConfig] = {}
        for entry in self.configuration_entries(workspace):
            try:
                scenarios[entry.slug] = compose_scenario(entry.spec, catalog)
            except (BuildingCompositionError, CatalogNotFoundError) as exc:
                logger.warning("Pomijam budynek %s: %s", entry.slug, exc)
        return scenarios

    def scenario(self, workspace: Workspace, scenario_id: str) -> ScenarioConfig | None:
        entry = workspace.find_configuration(scenario_id)
        if entry is None or (
            workspace.principal is not None
            and not policy.can_read_configuration(workspace.principal, entry)
        ):
            return None
        return compose_scenario(entry.spec, self.catalog(workspace))

    def is_custom(self, workspace: Workspace, scenario_id: str) -> bool:
        entry = workspace.find_configuration(scenario_id)
        return entry is not None and not entry.is_default

    def preview(self, workspace: Workspace, spec: BuildingSpec) -> ScenarioConfig:
        return compose_scenario(spec, self.catalog(workspace))

    # ------------------------------------------------------------------
    # Urzadzenia
    # ------------------------------------------------------------------
    def new_device_id(self, workspace: Workspace, name: str, explicit: str | None = None) -> str:
        return _new_id(name, explicit, workspace, workspace.device_slug_taken)

    def find_device(self, workspace: Workspace, slug: str) -> DeviceEntry:
        entry = workspace.find_device(slug)
        if entry is None or (
            workspace.principal is not None
            and not policy.can_read_device(workspace.principal, entry)
        ):
            raise policy.not_found("urzadzenie", slug)
        return entry

    def add_device(self, workspace: Workspace, device: CatalogDevice) -> DeviceEntry:
        if workspace.device_slug_taken(device.id):
            raise CatalogConflictError(f"Urzadzenie o id {device.id!r} juz istnieje")
        status = (
            policy.status_for_new_device(workspace.principal)
            if workspace.principal is not None
            else DeviceStatus.APPROVED
        )
        return workspace.add_device(device.model_copy(update={"built_in": False}), status)

    def update_device(self, workspace: Workspace, slug: str, device: CatalogDevice) -> DeviceEntry:
        """Zmiana parametrow; zmieniona wersja wymaga ponownego zgloszenia."""
        entry = self.find_device(workspace, slug)
        self._check_edit(workspace, entry)
        if device.category != entry.device.category:
            raise CatalogConflictError("Nie mozna zmienic kategorii urzadzenia")
        status = DeviceStatus.APPROVED if entry.is_global else DeviceStatus.PRIVATE
        return workspace.update_device(slug, device.model_copy(update={"id": slug}), status)

    def delete_device(self, workspace: Workspace, slug: str) -> None:
        entry = self.find_device(workspace, slug)
        self._check_edit(workspace, entry)
        users = workspace.device_usage(slug)
        if users:
            raise CatalogConflictError(
                f"Urzadzenie {slug!r} jest uzywane w budynkach: "
                + ", ".join(sorted(self._visible_usage(workspace, users)))
            )
        if not workspace.delete_device(slug):
            raise policy.not_found("urzadzenie", slug)

    def submit_device(self, workspace: Workspace, slug: str) -> DeviceEntry:
        entry = self.find_device(workspace, slug)
        if workspace.principal is not None:
            policy.check_submit(workspace.principal, entry)
        return workspace.set_device_status(slug, DeviceStatus.PENDING)

    def withdraw_device(self, workspace: Workspace, slug: str) -> DeviceEntry:
        entry = self.find_device(workspace, slug)
        if workspace.principal is not None:
            policy.check_withdraw(workspace.principal, entry)
        return workspace.set_device_status(slug, DeviceStatus.PRIVATE)

    @staticmethod
    def _check_edit(workspace: Workspace, entry: DeviceEntry) -> None:
        if workspace.principal is not None:
            policy.check_device_edit(workspace.principal, entry)

    @staticmethod
    def _visible_usage(workspace: Workspace, users: list[tuple[str, str | None]]) -> list[str]:
        """Nazwy cudzych konfiguracji widzi tylko administrator; pozostali - liczbe."""
        principal = workspace.principal
        if principal is None or principal.is_admin:
            return [slug for slug, _ in users]
        own = [slug for slug, owner in users if owner == workspace.owner_key or owner is None]
        foreign = len(users) - len(own)
        return [*own, *([f"{foreign} konfiguracji innych uzytkownikow"] if foreign else [])]

    # ------------------------------------------------------------------
    # Konfiguracje (budynki)
    # ------------------------------------------------------------------
    def new_building_id(self, workspace: Workspace, name: str, explicit: str | None = None) -> str:
        return _new_id(name, explicit, workspace, workspace.configuration_slug_taken)

    def find_configuration(self, workspace: Workspace, slug: str) -> ConfigurationEntry:
        entry = workspace.find_configuration(slug)
        if entry is None or (
            workspace.principal is not None
            and not policy.can_read_configuration(workspace.principal, entry)
        ):
            raise policy.not_found("budynek", slug)
        return entry

    def add_building(self, workspace: Workspace, spec: BuildingSpec) -> ScenarioConfig:
        if workspace.configuration_slug_taken(spec.id):
            raise CatalogConflictError(f"Budynek o id {spec.id!r} juz istnieje")
        scenario = compose_scenario(spec, self.catalog(workspace))
        workspace.add_configuration(spec)
        return scenario

    def update_building(self, workspace: Workspace, spec: BuildingSpec) -> ScenarioConfig:
        entry = self.find_configuration(workspace, spec.id)
        if workspace.principal is not None:
            policy.check_configuration_edit(workspace.principal, entry)
        scenario = compose_scenario(spec, self.catalog(workspace))
        workspace.update_configuration(spec)
        return scenario

    def delete_building(self, workspace: Workspace, slug: str) -> None:
        entry = self.find_configuration(workspace, slug)
        if workspace.principal is not None:
            policy.check_configuration_edit(workspace.principal, entry)
        if not workspace.delete_configuration(slug):
            raise policy.not_found("budynek", slug)
