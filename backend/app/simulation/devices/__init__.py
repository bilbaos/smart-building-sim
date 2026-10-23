"""Modele urzadzen symulowanego budynku.

Pakiet grupuje urzadzenia wedlug roli, jaka pelnia w optymalizacji:

* ``shiftable`` - nieprzerywalne cykle AGD, ktore mozna przesunac w czasie,
* ``charger``  - odbiorniki przerywalne (wallbox, gniazdka), najbardziej elastyczne,
* ``thermal``  - pompa ciepla, zasobnik CWU i klimatyzacja pelniace role magazynow ciepla
  oraz ogrzewanie miejskie (cieplo spoza bilansu elektrycznego),
* ``envelope`` - rolety, oswietlenie i obciazenie bytowe zwiazane ze srodowiskiem,
* ``generation`` - instalacja PV i magazyn energii.
"""

from app.simulation.devices.base import (
    Actions,
    Command,
    Device,
    DeviceCategory,
    DeviceContext,
    DeviceSnapshot,
    DeviceState,
    ThermalBus,
)
from app.simulation.devices.charger import InterruptibleCharger
from app.simulation.devices.envelope import BaseLoadDevice, BlindsDevice, LightingDevice
from app.simulation.devices.generation import BatteryDevice, BatteryMode, PVSystemDevice
from app.simulation.devices.shiftable import ShiftableAppliance
from app.simulation.devices.thermal import (
    AirConditionerDevice,
    DHWTankDevice,
    DistrictHeatingDevice,
    HeatPumpDevice,
)

__all__ = [
    "Actions",
    "AirConditionerDevice",
    "BaseLoadDevice",
    "BatteryDevice",
    "BatteryMode",
    "BlindsDevice",
    "Command",
    "DHWTankDevice",
    "Device",
    "DeviceCategory",
    "DeviceContext",
    "DeviceSnapshot",
    "DeviceState",
    "DistrictHeatingDevice",
    "HeatPumpDevice",
    "InterruptibleCharger",
    "LightingDevice",
    "PVSystemDevice",
    "ShiftableAppliance",
    "ThermalBus",
]
