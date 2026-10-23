"""Budowa swiata symulacji na podstawie deklaratywnego scenariusza.

Kolejnosc dodawania urzadzen odpowiada kolejnosci ich krokowania w pierwszej
fazie kroku symulacji. Magazyn energii ma ustawiona flage ``steps_last`` i zawsze
wykonuje sie na koncu, gdy znany jest juz bilans mocy pozostalych odbiornikow.
"""

from __future__ import annotations

from app.simulation.devices.base import Device
from app.simulation.devices.charger import InterruptibleCharger
from app.simulation.devices.envelope import BaseLoadDevice, BlindsDevice, LightingDevice
from app.simulation.devices.generation import BatteryDevice, PVSystemDevice
from app.simulation.devices.shiftable import ShiftableAppliance
from app.simulation.devices.thermal import (
    AirConditionerDevice,
    DHWTankDevice,
    DistrictHeatingDevice,
    HeatPumpDevice,
)
from app.simulation.scenario import ScenarioConfig
from app.simulation.world import WorldState


def build_shiftables(scenario: ScenarioConfig) -> list[ShiftableAppliance]:
    """Tworzy urzadzenia przesuwalne i wiaze zaleznosci miedzy nimi."""
    appliances: dict[str, ShiftableAppliance] = {}
    for config in scenario.devices.shiftables:
        if config.enabled:
            appliances[config.id] = ShiftableAppliance(config)

    for config in scenario.devices.shiftables:
        parent_id = config.depends_on
        if parent_id and config.id in appliances and parent_id in appliances:
            appliances[config.id].set_parent(appliances[parent_id])

    return list(appliances.values())


def build_devices(scenario: ScenarioConfig) -> list[Device]:
    """Zwraca komplet wlaczonych urzadzen opisanych scenariuszem."""
    devices: list[Device] = []
    config = scenario.devices

    if config.base_load.enabled:
        devices.append(BaseLoadDevice(config.base_load))
    if config.lighting.enabled:
        devices.append(LightingDevice(config.lighting))
    if config.blinds.enabled:
        devices.append(BlindsDevice(config.blinds, scenario.building))

    devices.extend(build_shiftables(scenario))
    devices.extend(InterruptibleCharger(charger) for charger in config.chargers if charger.enabled)

    if config.heat_pump.enabled:
        devices.append(HeatPumpDevice(config.heat_pump, scenario.building))
    if config.dhw.enabled:
        devices.append(DHWTankDevice(config.dhw, config.heat_pump))
    if config.air_conditioner.enabled:
        devices.append(AirConditionerDevice(config.air_conditioner, scenario.building))
    # Bilansuje zyski cieplne zebrane od wszystkich wczesniejszych urzadzen.
    if config.district_heating.enabled:
        devices.append(DistrictHeatingDevice(config.district_heating, scenario.building))

    if config.pv.enabled:
        devices.append(PVSystemDevice(config.pv))
    if config.battery.enabled:
        devices.append(BatteryDevice(config.battery))

    return devices


def build_world(scenario: ScenarioConfig) -> WorldState:
    """Tworzy niezalezna instancje swiata - kazdy przebieg musi miec wlasna."""
    return WorldState(scenario, build_devices(scenario))
