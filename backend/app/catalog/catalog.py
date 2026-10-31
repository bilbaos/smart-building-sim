"""Katalog urzadzen: wbudowane modele z pliku YAML i urzadzenia dodane przez uzytkownika."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

from app.catalog.errors import CatalogNotFoundError
from app.catalog.models import CatalogDevice, DeviceCategory, parse_device


class DeviceCatalog:
    """Niezmienny zbior urzadzen indeksowany po id."""

    def __init__(self, devices: Iterable[CatalogDevice]) -> None:
        self._devices: dict[str, CatalogDevice] = {}
        for device in devices:
            if device.id in self._devices:
                raise ValueError(f"Powtorzone id urzadzenia w katalogu: {device.id!r}")
            self._devices[device.id] = device

    def __contains__(self, device_id: object) -> bool:
        return device_id in self._devices

    def get(self, device_id: str) -> CatalogDevice:
        try:
            return self._devices[device_id]
        except KeyError:
            raise CatalogNotFoundError(f"Nie ma urzadzenia {device_id!r} w katalogu") from None

    def devices(self) -> list[CatalogDevice]:
        """Urzadzenia w kolejnosci kategorii, a w kategorii wbudowane przed wlasnymi."""
        order = {category: index for index, category in enumerate(DeviceCategory)}
        return sorted(
            self._devices.values(),
            key=lambda device: (
                order[DeviceCategory(device.category)],
                not device.built_in,
                device.name,
            ),
        )


def load_builtin_devices(path: Path | str) -> list[CatalogDevice]:
    raw: Any = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    devices: list[CatalogDevice] = []
    for entry in raw.get("devices", []):
        device = parse_device(entry)
        devices.append(device.model_copy(update={"built_in": True}))
    return devices
