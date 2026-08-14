"""Stan swiata symulacji: budynek, magistrala cieplna i zbior urzadzen."""

from __future__ import annotations

from collections.abc import Iterable

from app.simulation.devices.base import (
    Device,
    DeviceCategory,
    DeviceSnapshot,
    ThermalBus,
)
from app.simulation.protocols import WaterTemperatureSource
from app.simulation.scenario import ScenarioConfig
from app.simulation.thermal.rc_model import BuildingThermalModel


class WorldState:
    """Agreguje wszystkie elementy stanu jednego przebiegu symulacji.

    Urzadzenia sa przechowywane w kolejnosci dodania. Te oznaczone flaga
    ``steps_last`` (magazyn energii) sa krokowane dopiero po ustaleniu bilansu
    mocy pozostalych odbiornikow.
    """

    def __init__(self, scenario: ScenarioConfig, devices: Iterable[Device]) -> None:
        self.scenario = scenario
        self.bus = ThermalBus()
        self.building = BuildingThermalModel(
            thermal_capacity_kwh_per_k=scenario.building.thermal_capacity_kwh_per_k,
            heat_loss_kw_per_k=scenario.building.heat_loss_kw_per_k,
            ventilation_kw_per_k=scenario.building.ventilation_kw_per_k,
            indoor_temp_c=scenario.building.initial_indoor_temp_c,
        )
        self._devices: dict[str, Device] = {}
        for device in devices:
            self.add(device)
        self._water_source: WaterTemperatureSource | None = None

    def add(self, device: Device) -> None:
        if device.id in self._devices:
            raise ValueError(f"Urzadzenie o identyfikatorze {device.id!r} juz istnieje")
        self._devices[device.id] = device
        self._water_source = None

    def device(self, device_id: str) -> Device:
        try:
            return self._devices[device_id]
        except KeyError as exc:
            raise KeyError(f"Nie znaleziono urzadzenia {device_id!r}") from exc

    def has(self, device_id: str) -> bool:
        return device_id in self._devices

    def all_devices(self) -> list[Device]:
        return list(self._devices.values())

    def enabled_devices(self) -> list[Device]:
        return [device for device in self._devices.values() if device.enabled]

    def primary_devices(self) -> list[Device]:
        """Urzadzenia krokowane w pierwszej fazie (wszystkie poza magazynem energii)."""
        return [device for device in self._devices.values() if not device.steps_last]

    def deferred_devices(self) -> list[Device]:
        """Urzadzenia reagujace na bilans mocy, krokowane w drugiej fazie."""
        return [device for device in self._devices.values() if device.steps_last]

    def curtailable_devices(self) -> list[Device]:
        """Odbiorniki, ktore uklad zarzadzania moca moze ograniczyc w biezacym kroku."""
        return [device for device in self._devices.values() if device.curtailable]

    def by_category(self, category: DeviceCategory) -> list[Device]:
        return [device for device in self._devices.values() if device.category is category]

    @property
    def indoor_temp_c(self) -> float:
        return self.building.indoor_temp_c

    @property
    def dhw_temp_c(self) -> float:
        """Temperatura CWU odczytana z zasobnika; bez zasobnika zwraca nastawe ze scenariusza."""
        if self._water_source is None:
            for device in self._devices.values():
                if isinstance(device, WaterTemperatureSource):
                    self._water_source = device
                    break
        if self._water_source is None:
            return self.scenario.devices.dhw.setpoint_c
        return self._water_source.water_temperature_c()

    @property
    def grid_limit_kw(self) -> float:
        return self.scenario.grid.connection_limit_kw

    def snapshots(self) -> list[DeviceSnapshot]:
        return [device.snapshot() for device in self._devices.values()]

    def device_energy_kwh(self) -> dict[str, float]:
        return {device.id: round(device.energy_kwh, 5) for device in self._devices.values()}

    def reset(self) -> None:
        self.bus.reset()
        self.building.indoor_temp_c = self.scenario.building.initial_indoor_temp_c
        for device in self._devices.values():
            device.reset()

    def __len__(self) -> int:
        return len(self._devices)
