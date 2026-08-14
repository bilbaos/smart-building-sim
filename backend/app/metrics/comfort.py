"""Metryki komfortu - warunek uczciwosci porownania scenariuszy.

Sam koszt nie wystarczy do oceny optymalizacji: algorytm moglby osiagnac dowolnie
niski rachunek, po prostu nie wykonujac zadan i nie ogrzewajac budynku. Dlatego
kazdy przebieg raportuje obok kosztu komplet naruszen komfortu, a wynik uznaje sie
za porownywalny tylko wtedy, gdy twarde ograniczenia sa spelnione.
"""

from __future__ import annotations

from pydantic import BaseModel, computed_field

from app.simulation.devices.base import DeviceState
from app.simulation.devices.charger import InterruptibleCharger
from app.simulation.devices.shiftable import ShiftableAppliance
from app.simulation.devices.thermal import DHWTankDevice
from app.simulation.scenario import BuildingConfig
from app.simulation.world import WorldState

#: Dopuszczalny udzial czasu poboru cieplej wody ponizej progu komfortu.
DHW_UNMET_DRAW_TOLERANCE = 0.02
#: Stany urzadzen AGD oznaczajace zadanie rozpoczete lub oczekujace na koniec horyzontu.
UNFINISHED_STATES = frozenset({DeviceState.PENDING, DeviceState.SCHEDULED, DeviceState.RUNNING})


class ComfortMetrics(BaseModel):
    """Zbiorcze naruszenia komfortu w calym przebiegu."""

    indoor_below_band_minutes: float = 0.0
    indoor_above_band_minutes: float = 0.0
    max_indoor_deviation_k: float = 0.0
    dhw_below_comfort_minutes: float = 0.0
    dhw_unmet_draw_minutes: float = 0.0
    dhw_draw_minutes: float = 0.0
    appliance_deadline_misses: int = 0
    appliance_late_minutes: float = 0.0
    charge_deadline_misses: int = 0
    unmet_charge_energy_kwh: float = 0.0
    completed_appliance_cycles: int = 0
    completed_charge_sessions: int = 0
    #: Zadania niezakonczone w chwili zamkniecia horyzontu symulacji (efekt brzegowy).
    unfinished_appliance_cycles: int = 0
    pending_charge_energy_kwh: float = 0.0

    @computed_field
    @property
    def total_discomfort_minutes(self) -> float:
        """Laczny czas poza pasmem komfortu (temperatura wewnetrzna i ciepla woda)."""
        return round(
            self.indoor_below_band_minutes
            + self.indoor_above_band_minutes
            + self.dhw_below_comfort_minutes,
            1,
        )

    @computed_field
    @property
    def hard_constraint_violations(self) -> int:
        """Liczba naruszen ograniczen twardych: niedotrzymanych terminow."""
        return self.appliance_deadline_misses + self.charge_deadline_misses

    @computed_field
    @property
    def dhw_unmet_draw_ratio(self) -> float:
        """Udzial czasu poboru cieplej wody, w ktorym wyplyw byl ponizej progu komfortu."""
        if self.dhw_draw_minutes <= 0.0:
            return 0.0
        return round(self.dhw_unmet_draw_minutes / self.dhw_draw_minutes, 4)

    @computed_field
    @property
    def is_acceptable(self) -> bool:
        """Czy przebieg dostarczyl uslugi na poziomie pozwalajacym porownywac koszty.

        Termin jest ograniczeniem twardym i nie ma tolerancji. Dla cieplej wody
        dopuszczalny jest niewielki udzial czasu poboru ponizej progu komfortu:
        w rozdzielczosci minutowej krotkie spadki na koncu dlugiego poboru sa wlasciwoscia
        modelu zasobnika, a nie skutkiem decyzji sterowania, i nie moga uniewazniac
        calego przebiegu.
        """
        return (
            self.hard_constraint_violations == 0
            and self.dhw_unmet_draw_ratio <= DHW_UNMET_DRAW_TOLERANCE
        )


class ComfortAccumulator:
    """Zlicza naruszenia komfortu w trakcie przebiegu.

    Temperatura wewnetrzna jest probkowana w kazdym kroku symulacji (a nie w
    rozdzielczosci zapisywanego szeregu czasowego), wiec metryka jest dokladna.

    Gorna granica pasma komfortu jest ruchoma: przy wysokiej sredniej biezacej
    temperaturze zewnetrznej rozszerza sie do wartosci letniej (model komfortu
    adaptacyjnego). Bez tego kazda godzina pracy klimatyzacji z nastawa 25 C byla
    liczona jako dyskomfort, co zawyzalo metryke w obu scenariuszach.
    """

    def __init__(self, building: BuildingConfig) -> None:
        self.building = building
        self.below_minutes = 0.0
        self.above_minutes = 0.0
        self.max_deviation_k = 0.0
        self.minutes_counted = 0.0
        self._running_mean_outdoor_c: float | None = None

    @property
    def comfort_min_c(self) -> float:
        return self.building.comfort_min_c

    @property
    def comfort_max_c(self) -> float:
        """Biezaca gorna granica pasma komfortu."""
        if self._running_mean_outdoor_c is None:
            return self.building.comfort_max_c
        return self.building.comfort_max_at(self._running_mean_outdoor_c)

    def reset(self) -> None:
        self.below_minutes = 0.0
        self.above_minutes = 0.0
        self.max_deviation_k = 0.0
        self.minutes_counted = 0.0
        self._running_mean_outdoor_c = None

    def update(self, indoor_temp_c: float, outdoor_running_mean_c: float, minutes: float) -> None:
        """Ocenia jeden krok symulacji wzgledem biezacego pasma komfortu.

        Srednia biezaca temperatury zewnetrznej jest wyznaczana przez silnik, wiec
        urzadzenia HVAC i metryka komfortu korzystaja z tego samego sygnalu sezonu.
        """
        self._running_mean_outdoor_c = outdoor_running_mean_c
        self.minutes_counted += minutes
        upper = self.comfort_max_c

        if indoor_temp_c < self.comfort_min_c:
            self.below_minutes += minutes
            self.max_deviation_k = max(self.max_deviation_k, self.comfort_min_c - indoor_temp_c)
        elif indoor_temp_c > upper:
            self.above_minutes += minutes
            self.max_deviation_k = max(self.max_deviation_k, indoor_temp_c - upper)

    def finalize(self, world: WorldState) -> ComfortMetrics:
        """Laczy pomiar temperatury z licznikami prowadzonymi przez same urzadzenia."""
        metrics = ComfortMetrics(
            indoor_below_band_minutes=round(self.below_minutes, 1),
            indoor_above_band_minutes=round(self.above_minutes, 1),
            max_indoor_deviation_k=round(self.max_deviation_k, 3),
        )

        for device in world.all_devices():
            if isinstance(device, ShiftableAppliance):
                metrics.appliance_deadline_misses += device.deadline_misses
                metrics.appliance_late_minutes += device.total_late_minutes
                metrics.completed_appliance_cycles += device.completed_cycles
                if device.state in UNFINISHED_STATES:
                    metrics.unfinished_appliance_cycles += 1
            elif isinstance(device, InterruptibleCharger):
                metrics.charge_deadline_misses += device.deadline_misses
                metrics.unmet_charge_energy_kwh += device.unmet_energy_kwh
                metrics.completed_charge_sessions += device.completed_sessions
                if device.connected:
                    metrics.pending_charge_energy_kwh += device.remaining_kwh
            elif isinstance(device, DHWTankDevice):
                metrics.dhw_below_comfort_minutes += device.minutes_below_comfort
                metrics.dhw_unmet_draw_minutes += device.unmet_draw_minutes
                metrics.dhw_draw_minutes += device.draw_minutes

        metrics.appliance_late_minutes = round(metrics.appliance_late_minutes, 1)
        metrics.unmet_charge_energy_kwh = round(metrics.unmet_charge_energy_kwh, 4)
        metrics.pending_charge_energy_kwh = round(metrics.pending_charge_energy_kwh, 4)
        metrics.dhw_below_comfort_minutes = round(metrics.dhw_below_comfort_minutes, 1)
        metrics.dhw_unmet_draw_minutes = round(metrics.dhw_unmet_draw_minutes, 1)
        metrics.dhw_draw_minutes = round(metrics.dhw_draw_minutes, 1)
        return metrics
