"""Wspolne abstrakcje urzadzen.

Konwencja mocy: wartosc dodatnia oznacza pobor energii z instalacji, wartosc
ujemna - oddawanie (produkcja PV, rozladowanie magazynu). Urzadzenia komunikuja
sie z modelem termicznym przez ``ThermalBus``, dzieki czemu nie potrzebuja
referencji do calego swiata i pozostaja latwe do testowania w izolacji.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from random import Random
from typing import Any

from pydantic import BaseModel

from app.simulation.environment.occupancy import OccupancySample
from app.simulation.environment.weather import WeatherSample


class DeviceCategory(StrEnum):
    SHIFTABLE = "shiftable"
    CHARGER = "charger"
    THERMAL = "thermal"
    ENVIRONMENTAL = "environmental"
    BASELOAD = "baseload"
    GENERATION = "generation"
    STORAGE = "storage"


class DeviceState(StrEnum):
    OFF = "off"
    IDLE = "idle"
    PENDING = "pending"
    SCHEDULED = "scheduled"
    RUNNING = "running"
    CHARGING = "charging"
    DISCHARGING = "discharging"
    HEATING = "heating"
    COOLING = "cooling"
    GENERATING = "generating"
    DONE = "done"


class Actions:
    """Nazwy komend akceptowanych przez urzadzenia."""

    SCHEDULE = "schedule"
    START = "start"
    CANCEL = "cancel"
    SET_CHARGE_WINDOWS = "set_charge_windows"
    SET_SETPOINT = "set_setpoint"
    SET_POSITION = "set_position"
    SET_BATTERY_MODE = "set_battery_mode"


@dataclass
class Command:
    """Polecenie wydane urzadzeniu przez strategie sterowania albo przez mieszkanca."""

    device_id: str
    action: str
    payload: dict[str, Any] = field(default_factory=dict)
    #: Polecenie z panelu sterowania: ma pierwszenstwo przed decyzjami strategii.
    manual: bool = False


@dataclass
class ThermalBus:
    """Sumator strumieni cieplnych zbieranych w jednym kroku symulacji."""

    hvac_thermal_kw: float = 0.0
    solar_gain_kw: float = 0.0
    internal_gain_kw: float = 0.0

    def reset(self) -> None:
        self.hvac_thermal_kw = 0.0
        self.solar_gain_kw = 0.0
        self.internal_gain_kw = 0.0


@dataclass
class DeviceContext:
    """Wszystko, co urzadzenie musi wiedziec o biezacym kroku symulacji."""

    now: datetime
    step_minutes: int
    weather: WeatherSample
    occupancy: OccupancySample
    indoor_temp_c: float
    dhw_temp_c: float
    bus: ThermalBus
    rng: Random
    #: Srednia biezaca temperatura zewnetrzna (stala czasowa doby). Na jej podstawie
    #: urzadzenia HVAC rozpoznaja sezon - tak jak sterowniki z granica grzania.
    outdoor_running_mean_c: float = 0.0
    # Wypelniane dopiero w drugiej fazie kroku, dla urzadzen reagujacych na bilans.
    net_load_kw: float = 0.0
    #: Moc umowna przylacza - granica poboru z sieci dla urzadzen reagujacych na bilans.
    grid_limit_kw: float = math.inf

    @property
    def step_hours(self) -> float:
        return self.step_minutes / 60.0


class DeviceSnapshot(BaseModel):
    """Stan urzadzenia wysylany do interfejsu uzytkownika."""

    id: str
    name: str
    category: DeviceCategory
    room: str
    icon: str
    state: DeviceState
    power_kw: float
    energy_kwh: float
    detail: dict[str, Any] = {}
    scheduled_start: datetime | None = None
    deadline: datetime | None = None
    progress: float | None = None


class Device(ABC):
    """Bazowe urzadzenie symulacji."""

    category: DeviceCategory = DeviceCategory.BASELOAD
    #: Urzadzenia z ta flaga sa krokowane po ustaleniu bilansu mocy (magazyn energii).
    steps_last: bool = False
    #: Urzadzenia z ta flaga moze ograniczyc uklad zarzadzania moca przylacza.
    curtailable: bool = False

    def __init__(
        self,
        device_id: str,
        name: str,
        room: str = "dom",
        icon: str = "device",
        enabled: bool = True,
    ) -> None:
        self.id = device_id
        self.name = name
        self.room = room
        self.icon = icon
        self.enabled = enabled
        self.state: DeviceState = DeviceState.IDLE if enabled else DeviceState.OFF
        self.last_power_kw = 0.0
        self.energy_kwh = 0.0

    def reset(self) -> None:
        self.state = DeviceState.IDLE if self.enabled else DeviceState.OFF
        self.last_power_kw = 0.0
        self.energy_kwh = 0.0

    @abstractmethod
    def compute_power_kw(self, ctx: DeviceContext) -> float:
        """Zwraca moc urzadzenia w tym kroku i aktualizuje jego stan wewnetrzny."""

    def step(self, ctx: DeviceContext) -> float:
        if not self.enabled:
            self.last_power_kw = 0.0
            self.state = DeviceState.OFF
            return 0.0
        power = self.compute_power_kw(ctx)
        self.last_power_kw = power
        # Licznik energii zlicza przeplyw w obie strony (pobor i oddanie).
        self.energy_kwh += abs(power) * ctx.step_hours
        return power

    def apply(self, command: Command) -> None:
        """Domyslnie urzadzenie ignoruje nieznane komendy."""
        return

    def curtail(self, target_kw: float, ctx: DeviceContext) -> float:
        """Ogranicza moc pobrana w biezacym kroku i zwraca moc po ograniczeniu.

        Wywolywane przez uklad zarzadzania moca przylacza, gdy suma mocy odbiornikow
        przekroczy moc umowna. Urzadzenia nieprzerywalne ignoruja zadanie.
        """
        return self.last_power_kw

    def curtailment_rank(self) -> int:
        """Kolejnosc ograniczania - nizsza wartosc oznacza ograniczenie w pierwszej kolejnosci."""
        return 0

    def detail(self) -> dict[str, Any]:
        return {}

    def scheduled_start(self) -> datetime | None:
        return None

    def deadline(self) -> datetime | None:
        return None

    def progress(self) -> float | None:
        return None

    def snapshot(self) -> DeviceSnapshot:
        return DeviceSnapshot(
            id=self.id,
            name=self.name,
            category=self.category,
            room=self.room,
            icon=self.icon,
            state=self.state,
            power_kw=round(self.last_power_kw, 4),
            energy_kwh=round(self.energy_kwh, 5),
            detail=self.detail(),
            scheduled_start=self.scheduled_start(),
            deadline=self.deadline(),
            progress=self.progress(),
        )
