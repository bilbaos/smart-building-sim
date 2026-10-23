"""Kontrakt warstwy sterowania.

Strategia jest jedynym miejscem, w ktorym scenariusz bazowy rozni sie od
zoptymalizowanego. Otrzymuje pelny obraz swiata oraz krzywa cen na horyzoncie
planowania i zwraca liste komend do urzadzen. Taki podzial pozwala zmieniac
algorytm sterowania bez zmiany silnika symulacji.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from app.simulation.devices.base import Command
from app.simulation.environment.occupancy import OccupancySample
from app.simulation.environment.weather import WeatherSample
from app.simulation.world import WorldState
from app.tariff.models import PriceCurve
from app.tariff.provider import TariffProvider


@dataclass
class ControlContext:
    """Wejscie strategii w pojedynczym kroku symulacji."""

    now: datetime
    step_minutes: int
    world: WorldState
    tariff: TariffProvider
    #: Krzywa cen obejmujaca horyzont planowania, poczawszy od biezacej godziny.
    prices: PriceCurve
    #: Godzinowa prognoza pogody o tej samej dlugosci co ``prices``.
    forecast: list[WeatherSample]
    weather: WeatherSample
    occupancy: OccupancySample
    grid_limit_kw: float
    #: Srednia biezaca temperatura zewnetrzna - sygnal sezonu wspolny z urzadzeniami HVAC.
    outdoor_running_mean_c: float = 0.0

    @property
    def horizon_hours(self) -> int:
        return len(self.prices)

    @property
    def step_hours(self) -> float:
        return self.step_minutes / 60.0

    @property
    def minutes_into_hour(self) -> int:
        return self.now.minute

    @property
    def is_hour_boundary(self) -> bool:
        """Naturalny moment na przeliczenie planu w schemacie rolling horizon."""
        return self.now.minute == 0


class ControlStrategy(Protocol):
    """Interfejs strategii sterowania."""

    #: Identyfikator uzywany w API i w raportach porownawczych.
    name: str

    def reset(self, world: WorldState) -> None:
        """Przygotowuje strategie do nowego przebiegu."""
        ...

    def on_tick(self, ctx: ControlContext) -> list[Command]:
        """Zwraca komendy do wykonania w biezacym kroku symulacji."""
        ...
