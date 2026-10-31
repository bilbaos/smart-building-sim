"""Katalog urzadzen i budynkow: pliki wbudowane polaczone z danymi uzytkownika z bazy.

Wbudowane urzadzenia i budynki sa tylko do odczytu. Urzadzenia i budynki uzytkownika
trafiaja do SQLite. Po kazdej zmianie scenariusze sa skladane od nowa, wiec symulacja
i porownania widza budynki uzytkownika tak samo jak wbudowane.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Iterable

from pydantic import ValidationError

from app.catalog.catalog import DeviceCatalog, load_builtin_devices
from app.catalog.composer import BuildingSpec, compose_all, compose_scenario, load_building_specs
from app.catalog.errors import (
    BuildingCompositionError,
    CatalogConflictError,
    CatalogNotFoundError,
    CatalogReadOnlyError,
)
from app.catalog.models import CatalogDevice, parse_device
from app.core.config import Settings
from app.simulation.scenario import ScenarioConfig
from app.storage.repository import CatalogRepository

logger = logging.getLogger(__name__)

ID_MAX_LENGTH = 48
# Rozklad NFKD nie rozbija litery l z kreska na l i znak diakrytyczny.
_UNDECOMPOSABLE = str.maketrans({"ł": "l", "Ł": "L"})


def make_id(name: str, taken: Iterable[str]) -> str:
    """Id z nazwy (male litery ASCII, cyfry, myslniki), unikalne wzgledem ``taken``."""
    normalized = unicodedata.normalize("NFKD", name.translate(_UNDECOMPOSABLE))
    ascii_name = normalized.encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[: ID_MAX_LENGTH - 4]
    base = base.strip("-") or "element"
    used = set(taken)
    candidate, suffix = base, 2
    while candidate in used:
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


class CatalogService:
    """Sklada scenariusze z budynkow wbudowanych i zapisanych przez uzytkownika."""

    def __init__(self, settings: Settings, repository: CatalogRepository | None = None) -> None:
        self.repository = repository or CatalogRepository()
        path = settings.catalog_path
        self._builtin_devices = load_builtin_devices(path) if path.is_file() else []
        self._builtin_specs = load_building_specs(settings.buildings_dir)
        self.catalog = DeviceCatalog(self._builtin_devices)
        self._user_specs: dict[str, BuildingSpec] = {}
        self._scenarios: dict[str, ScenarioConfig] = {}
        self.reload()

    # ------------------------------------------------------------------
    # Odczyt
    # ------------------------------------------------------------------
    def reload(self) -> None:
        """Wczytuje dane uzytkownika z bazy; uszkodzone rekordy pomija z ostrzezeniem."""
        builtin_ids = {device.id for device in self._builtin_devices}
        user_devices: list[CatalogDevice] = []
        for device_record in self.repository.list_devices():
            try:
                device = parse_device(json.loads(device_record.data_json))
            except (ValueError, TypeError) as exc:
                logger.warning("Pomijam uszkodzone urzadzenie %s: %s", device_record.id, exc)
                continue
            if device.id in builtin_ids:
                logger.warning("Pomijam urzadzenie %s - id zajete przez wbudowane", device.id)
                continue
            user_devices.append(device.model_copy(update={"built_in": False}))
        self.catalog = DeviceCatalog([*self._builtin_devices, *user_devices])

        scenarios = compose_all(self._builtin_specs, self.catalog)
        user_specs: dict[str, BuildingSpec] = {}
        for building_record in self.repository.list_buildings():
            try:
                spec = BuildingSpec.model_validate_json(building_record.spec_json)
            except ValidationError as exc:
                logger.warning("Pomijam uszkodzony budynek %s: %s", building_record.id, exc)
                continue
            if spec.id in scenarios:
                logger.warning("Pomijam budynek %s - id zajete przez wbudowany", spec.id)
                continue
            user_specs[spec.id] = spec

        def skip(spec: BuildingSpec, error: BuildingCompositionError) -> None:
            logger.warning("Pomijam budynek %s: %s", spec.id, error)

        scenarios.update(compose_all(list(user_specs.values()), self.catalog, on_error=skip))
        self._user_specs = user_specs
        self._scenarios = scenarios

    def scenarios(self) -> dict[str, ScenarioConfig]:
        return self._scenarios

    def is_custom(self, scenario_id: str) -> bool:
        return scenario_id in self._user_specs

    def specs(self) -> list[tuple[BuildingSpec, bool]]:
        """Opisy budynkow z flaga ``custom``: najpierw wbudowane, potem uzytkownika."""
        builtin = [(spec, False) for spec in self._builtin_specs]
        return builtin + [(spec, True) for spec in self._user_specs.values()]

    def preview(self, spec: BuildingSpec) -> ScenarioConfig:
        return compose_scenario(spec, self.catalog)

    # ------------------------------------------------------------------
    # Zmiany
    # ------------------------------------------------------------------
    def new_device_id(self, name: str) -> str:
        return make_id(name, (device.id for device in self.catalog.devices()))

    def new_building_id(self, name: str) -> str:
        return make_id(name, self._all_building_ids())

    def add_device(self, device: CatalogDevice) -> CatalogDevice:
        if device.id in self.catalog:
            raise CatalogConflictError(f"Urzadzenie o id {device.id!r} juz istnieje")
        stored = device.model_copy(update={"built_in": False})
        self.repository.save_device(
            stored.id,
            stored.category,
            stored.name,
            stored.model_dump_json(exclude={"built_in"}),
        )
        self.reload()
        return self.catalog.get(stored.id)

    def delete_device(self, device_id: str) -> None:
        device = self.catalog.get(device_id)
        if device.built_in:
            raise CatalogReadOnlyError(f"Urzadzenie {device_id!r} jest wbudowane")
        users = sorted(
            spec.id for spec, _ in self.specs() if device_id in spec.devices.values()
        )
        if users:
            raise CatalogConflictError(
                f"Urzadzenie {device_id!r} jest uzywane w budynkach: {', '.join(users)}"
            )
        self.repository.delete_device(device_id)
        self.reload()

    def add_building(self, spec: BuildingSpec) -> ScenarioConfig:
        if spec.id in self._all_building_ids():
            raise CatalogConflictError(f"Budynek o id {spec.id!r} juz istnieje")
        scenario = compose_scenario(spec, self.catalog)
        self.repository.save_building(spec.id, spec.name, spec.model_dump_json())
        self.reload()
        return scenario

    def delete_building(self, building_id: str) -> None:
        if any(spec.id == building_id for spec in self._builtin_specs):
            raise CatalogReadOnlyError(f"Budynek {building_id!r} jest wbudowany")
        if not self.repository.delete_building(building_id):
            raise CatalogNotFoundError(f"Nie ma budynku {building_id!r}")
        self.reload()

    def _all_building_ids(self) -> set[str]:
        stored = {record.id for record in self.repository.list_buildings()}
        return stored | {spec.id for spec in self._builtin_specs}
