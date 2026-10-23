"""Urzadzenia termiczne: pompa ciepla, zasobnik CWU, klimatyzacja i ogrzewanie miejskie.

Ta grupa jest drugim - obok ladowarek - zrodlem oszczednosci, ale dziala inaczej.
Zadnego z tych urzadzen nie da sie "przesunac w czasie" w sensie doslownym; mozna
natomiast wykorzystac bezwladnosc cieplna budynku i pojemnosc zasobnika jako
magazyn energii: podgrzac zapasowo w tanich godzinach i przetrwac drogie na
zgromadzonym cieple. Strategia realizuje to wylacznie przez zmiane nastawy
(``Actions.SET_SETPOINT``), zawsze wewnatrz pasma komfortu.

Uproszczenie modelu: zasobnik CWU rozliczany jest wlasna charakterystyka pompy
ciepla (dla wyzszej temperatury zasilania), a nie przez wspoldzielenie jednostki
z ogrzewaniem pomieszczen. Pozwala to zachowac niezaleznosc urzadzen kosztem
pominiecia rywalizacji o moc sprezarki.
"""

from __future__ import annotations

from typing import Any

from app.simulation.devices.base import (
    Actions,
    Command,
    Device,
    DeviceCategory,
    DeviceContext,
    DeviceState,
)
from app.simulation.scenario import (
    AirConditionerConfig,
    BuildingConfig,
    DHWTankConfig,
    DistrictHeatingConfig,
    HeatPumpConfig,
)
from app.simulation.thermal.dhw_tank import WaterTankModel
from app.simulation.thermal.heat_pump import HeatPumpPerformance
from app.simulation.thermal.rc_model import BuildingThermalModel

#: Zapas nastawy wzgledem granicy komfortu, pokrywajacy przeregulowanie w kroku calkowania.
SETPOINT_COMFORT_MARGIN_K = 0.2


class HeatPumpDevice(Device):
    """Pompa ciepla powietrze-woda z histereza i modulacja mocy."""

    category = DeviceCategory.THERMAL

    def __init__(self, config: HeatPumpConfig, building: BuildingConfig) -> None:
        super().__init__(
            device_id="heat_pump",
            name=config.name,
            room=config.room,
            icon="heat-pump",
            enabled=config.enabled,
        )
        self.config = config
        self.building = building
        self.performance = HeatPumpPerformance(
            supply_temp_c=config.supply_temp_c,
            carnot_efficiency=config.carnot_efficiency,
            cop_min=config.cop_min,
            cop_max=config.cop_max,
        )
        self.setpoint_c = building.base_setpoint_c
        self.last_cop = 0.0
        self.last_thermal_kw = 0.0
        self.last_backup_kw = 0.0
        self.last_capacity_kw = 0.0
        self.running_minutes = 0.0
        self.backup_kwh = 0.0

    def reset(self) -> None:
        super().reset()
        self.setpoint_c = self.building.base_setpoint_c
        self.last_cop = 0.0
        self.last_thermal_kw = 0.0
        self.last_backup_kw = 0.0
        self.last_capacity_kw = 0.0
        self.running_minutes = 0.0
        self.backup_kwh = 0.0

    def apply(self, command: Command) -> None:
        if command.action != Actions.SET_SETPOINT:
            return
        value = command.payload.get("setpoint_c")
        if isinstance(value, int | float):
            self.setpoint_c = _clamp(float(value), self.min_setpoint_c, self.max_setpoint_c)

    @property
    def min_setpoint_c(self) -> float:
        """Najnizsza dopuszczalna nastawa uwzgledniajaca histereze regulatora.

        Regulator zalacza sie dopiero po spadku o histereze ponizej nastawy, wiec
        nastawa rowna dolnej granicy komfortu oznaczalaby stale przebywanie poza pasmem.
        Ograniczenie chroni kazda strategie sterowania.
        """
        return self.building.comfort_min_c + self.config.hysteresis_k + SETPOINT_COMFORT_MARGIN_K

    @property
    def max_setpoint_c(self) -> float:
        return self.building.comfort_max_c

    @property
    def ua_kw_per_k(self) -> float:
        return self.building.heat_loss_kw_per_k + self.building.ventilation_kw_per_k

    def _required_thermal_kw(self, indoor_temp_c: float, outdoor_temp_c: float) -> float:
        """Moc cieplna pokrywajaca straty i likwidujaca deficyt w zadanym czasie."""
        losses_kw = self.ua_kw_per_k * (indoor_temp_c - outdoor_temp_c)
        deficit_k = max(0.0, self.setpoint_c - indoor_temp_c)
        recovery_kw = (
            deficit_k
            * self.building.thermal_capacity_kwh_per_k
            / max(self.config.recovery_time_hours, 1e-6)
        )
        return max(0.0, losses_kw + recovery_kw)

    def compute_power_kw(self, ctx: DeviceContext) -> float:
        outdoor = ctx.weather.temperature_c
        indoor = ctx.indoor_temp_c

        # Granica grzania jest oceniana po sredniej biezacej, a nie po chwilowej
        # temperaturze zewnetrznej. Inaczej chlodna noc w sierpniu uruchomilaby
        # ogrzewanie budynku, ktory nastepnego dnia i tak trzeba chlodzic.
        capacity_kw = self.config.max_thermal_at(outdoor)
        self.last_capacity_kw = capacity_kw
        self.last_backup_kw = 0.0

        if ctx.outdoor_running_mean_c >= self.config.heating_limit_temp_c:
            self.state = DeviceState.IDLE
            self.last_thermal_kw = 0.0
            self.last_cop = 0.0
            return self.config.standby_kw

        was_running = self.state is DeviceState.HEATING
        if was_running:
            running = indoor < self.setpoint_c
        else:
            running = indoor <= self.setpoint_c - self.config.hysteresis_k

        if not running:
            self.state = DeviceState.IDLE
            self.last_thermal_kw = 0.0
            self.last_cop = 0.0
            return self.config.standby_kw

        required_kw = self._required_thermal_kw(indoor, outdoor)
        compressor_kw = _clamp(
            required_kw, min(self.config.min_thermal_kw, capacity_kw), capacity_kw
        )
        backup_kw = self._backup_thermal_kw(indoor, outdoor, required_kw, capacity_kw)
        cop = self.performance.cop(outdoor)
        electrical_kw = compressor_kw / cop + backup_kw + self.config.standby_kw

        thermal_kw = compressor_kw + backup_kw
        ctx.bus.hvac_thermal_kw += thermal_kw
        self.state = DeviceState.HEATING
        self.last_thermal_kw = thermal_kw
        self.last_backup_kw = backup_kw
        self.last_cop = cop
        self.backup_kwh += backup_kw * ctx.step_hours
        self.running_minutes += ctx.step_minutes
        return electrical_kw

    def _backup_thermal_kw(
        self, indoor_temp_c: float, outdoor_temp_c: float, required_kw: float, capacity_kw: float
    ) -> float:
        """Moc grzalki wspomagajacej dokladana do sprezarki.

        Grzalka pokrywa wylacznie straty, ktorych sprezarka nie nadaza pokryc, a pelna
        luke do zadanej mocy dopiero wtedy, gdy temperatura spadla ponizej pasma komfortu.
        Szybkie dogrzanie po podniesieniu nastawy grzalka byloby kosztowne (COP = 1),
        dlatego sterowniki pomp ciepla wstrzymuja wtedy grzalke.
        """
        if self.config.backup_heater_kw <= 0.0 or required_kw <= capacity_kw:
            return 0.0
        losses_kw = self.ua_kw_per_k * (indoor_temp_c - outdoor_temp_c)
        if indoor_temp_c < self.building.comfort_min_c:
            shortfall_kw = required_kw - capacity_kw
        else:
            shortfall_kw = losses_kw - capacity_kw
        return _clamp(shortfall_kw, 0.0, self.config.backup_heater_kw)

    def detail(self) -> dict[str, Any]:
        return {
            "setpoint_c": round(self.setpoint_c, 2),
            "thermal_kw": round(self.last_thermal_kw, 3),
            "capacity_kw": round(self.last_capacity_kw, 3),
            "backup_kw": round(self.last_backup_kw, 3),
            "backup_kwh": round(self.backup_kwh, 3),
            "cop": round(self.last_cop, 2),
            "running_minutes": round(self.running_minutes, 1),
            "comfort_min_c": self.building.comfort_min_c,
            "comfort_max_c": self.building.comfort_max_c,
        }


class DHWTankDevice(Device):
    """Zasobnik cieplej wody uzytkowej - najprostszy magazyn energii w budynku."""

    category = DeviceCategory.THERMAL

    def __init__(self, config: DHWTankConfig, heat_pump: HeatPumpConfig) -> None:
        super().__init__(
            device_id="dhw_tank",
            name=config.name,
            room=config.room,
            icon="water-heater",
            enabled=config.enabled,
        )
        self.config = config
        self.performance = HeatPumpPerformance(
            supply_temp_c=config.heat_pump_supply_temp_c,
            carnot_efficiency=heat_pump.carnot_efficiency,
            cop_min=heat_pump.cop_min,
            cop_max=heat_pump.cop_max,
        )
        self.tank = self._new_tank()
        self.setpoint_c = config.setpoint_c
        self.last_cop = 1.0
        self.minutes_below_comfort = 0.0
        self.unmet_draw_minutes = 0.0
        self.draw_minutes = 0.0
        self.drawn_liters = 0.0

    def _new_tank(self) -> WaterTankModel:
        return WaterTankModel(
            volume_l=self.config.volume_l,
            temp_c=self.config.initial_temp_c,
            cold_inlet_temp_c=self.config.cold_inlet_temp_c,
            standing_loss_w_per_k=self.config.standing_loss_w_per_k,
            node_count=self.config.stratification_nodes,
        )

    def reset(self) -> None:
        super().reset()
        self.tank = self._new_tank()
        self.setpoint_c = self.config.setpoint_c
        self.last_cop = 1.0
        self.minutes_below_comfort = 0.0
        self.unmet_draw_minutes = 0.0
        self.draw_minutes = 0.0
        self.drawn_liters = 0.0

    def water_temperature_c(self) -> float:
        """Spelnia protokol ``WaterTemperatureSource`` odpytywany przez ``WorldState``.

        Zwraca temperature na wyplywie, bo to ja odczuwa uzytkownik i ona jest
        prezentowana w interfejsie.
        """
        return self.tank.tap_temp_c

    def apply(self, command: Command) -> None:
        if command.action != Actions.SET_SETPOINT:
            return
        value = command.payload.get("setpoint_c")
        if isinstance(value, int | float):
            self.setpoint_c = _clamp(
                float(value), self.config.min_comfort_temp_c, self.config.max_temp_c
            )

    def compute_power_kw(self, ctx: DeviceContext) -> float:
        # Komfort ocenia sie po temperaturze wyplywu, a sterowanie po czujniku
        # zasobnika, ktory mierzy wartosc srednia - tak jak w rzeczywistej instalacji.
        tap_temperature = self.tank.tap_temp_c
        temperature = self.tank.mean_temp_c
        draw_l_per_min = ctx.occupancy.hot_water_draw_l_per_min

        if draw_l_per_min > 0.0:
            self.draw_minutes += ctx.step_minutes
        if tap_temperature < self.config.min_comfort_temp_c:
            self.minutes_below_comfort += ctx.step_minutes
            if draw_l_per_min > 0.0:
                self.unmet_draw_minutes += ctx.step_minutes

        was_heating = self.state is DeviceState.HEATING
        below_comfort = tap_temperature < self.config.min_comfort_temp_c
        if was_heating:
            heating = temperature < self.setpoint_c
        else:
            heating = below_comfort or temperature <= self.setpoint_c - self.config.hysteresis_k
        heating = heating and temperature < self.config.max_temp_c

        heat_input_kw = self.config.heater_kw if heating else 0.0
        if self.config.heated_by_heat_pump:
            cop = self.performance.cop(ctx.weather.temperature_c)
        else:
            cop = 1.0
        electrical_kw = heat_input_kw / cop if heating else 0.0

        # Straty postojowe zasobnika ogrzewaja pomieszczenie, w ktorym stoi.
        ctx.bus.internal_gain_kw += self.tank.standing_loss_kw(ctx.indoor_temp_c)

        self.tank.step(
            heat_input_kw=heat_input_kw,
            draw_l_per_min=draw_l_per_min,
            ambient_temp_c=ctx.indoor_temp_c,
            hours=ctx.step_hours,
        )
        self.drawn_liters += draw_l_per_min * ctx.step_minutes
        self.last_cop = cop
        self.state = DeviceState.HEATING if heating else DeviceState.IDLE
        return electrical_kw

    def detail(self) -> dict[str, Any]:
        return {
            "temperature_c": round(self.tank.tap_temp_c, 2),
            "mean_temperature_c": round(self.tank.mean_temp_c, 2),
            "bottom_temperature_c": round(self.tank.bottom_temp_c, 2),
            "layer_temperatures_c": [round(value, 2) for value in self.tank.temps_c],
            "setpoint_c": round(self.setpoint_c, 2),
            "min_comfort_temp_c": self.config.min_comfort_temp_c,
            "max_temp_c": self.config.max_temp_c,
            "volume_l": self.config.volume_l,
            "cop": round(self.last_cop, 2),
            "stored_kwh": round(self.tank.stored_kwh, 3),
            "minutes_below_comfort": round(self.minutes_below_comfort, 1),
            "unmet_draw_minutes": round(self.unmet_draw_minutes, 1),
            "draw_minutes": round(self.draw_minutes, 1),
            "drawn_liters": round(self.drawn_liters, 1),
        }


class AirConditionerDevice(Device):
    """Klimatyzacja z modulacja mocy - latem pozwala na wychladzanie z wyprzedzeniem."""

    category = DeviceCategory.THERMAL

    def __init__(self, config: AirConditionerConfig, building: BuildingConfig) -> None:
        super().__init__(
            device_id="air_conditioner",
            name=config.name,
            room=config.room,
            icon="air-conditioner",
            enabled=config.enabled,
        )
        self.config = config
        self.building = building
        self.setpoint_c = building.cooling_setpoint_c
        self.last_cooling_kw = 0.0
        self.running_minutes = 0.0

    def reset(self) -> None:
        super().reset()
        self.setpoint_c = self.building.cooling_setpoint_c
        self.last_cooling_kw = 0.0
        self.running_minutes = 0.0

    def apply(self, command: Command) -> None:
        if command.action != Actions.SET_SETPOINT:
            return
        value = command.payload.get("cooling_setpoint_c")
        if isinstance(value, int | float):
            self.setpoint_c = _clamp(
                float(value), self.building.precool_setpoint_c, self.building.cooling_setpoint_c
            )

    @property
    def ua_kw_per_k(self) -> float:
        return self.building.heat_loss_kw_per_k + self.building.ventilation_kw_per_k

    def _required_cooling_kw(
        self, indoor_temp_c: float, outdoor_temp_c: float, target_temp_c: float
    ) -> float:
        gains_kw = max(0.0, self.ua_kw_per_k * (outdoor_temp_c - indoor_temp_c))
        excess_k = max(0.0, indoor_temp_c - target_temp_c)
        recovery_kw = (
            excess_k
            * self.building.thermal_capacity_kwh_per_k
            / max(self.config.recovery_time_hours, 1e-6)
        )
        return max(0.0, gains_kw + recovery_kw)

    def compute_power_kw(self, ctx: DeviceContext) -> float:
        outdoor = ctx.weather.temperature_c
        indoor = ctx.indoor_temp_c

        # Sezon chlodniczy rozpoznawany jest po sredniej biezacej temperatury zewnetrznej.
        if ctx.outdoor_running_mean_c <= self.config.cooling_limit_temp_c:
            self.state = DeviceState.IDLE
            self.last_cooling_kw = 0.0
            return self.config.standby_kw

        # Nastawa nie moze siegac gornej granicy pasma komfortu: chlodzenie zalacza sie
        # dopiero po przekroczeniu nastawy o histereze, wiec potrzebny jest zapas.
        comfort_max = self.building.comfort_max_at(ctx.outdoor_running_mean_c)
        headroom = comfort_max - self.config.hysteresis_k - SETPOINT_COMFORT_MARGIN_K
        target = min(self.setpoint_c, headroom)
        was_running = self.state is DeviceState.COOLING
        if was_running:
            running = indoor > target
        else:
            running = indoor >= target + self.config.hysteresis_k

        if not running:
            self.state = DeviceState.IDLE
            self.last_cooling_kw = 0.0
            return self.config.standby_kw

        cooling_kw = min(
            self._required_cooling_kw(indoor, outdoor, target), self.config.max_cooling_kw
        )
        electrical_kw = cooling_kw / max(self.config.eer, 1e-6) + self.config.standby_kw

        # Chlodzenie to ujemny strumien ciepla dla modelu budynku.
        ctx.bus.hvac_thermal_kw -= cooling_kw
        self.state = DeviceState.COOLING
        self.last_cooling_kw = cooling_kw
        self.running_minutes += ctx.step_minutes
        return electrical_kw

    def detail(self) -> dict[str, Any]:
        return {
            "setpoint_c": round(self.setpoint_c, 2),
            "cooling_kw": round(self.last_cooling_kw, 3),
            "eer": self.config.eer,
            "running_minutes": round(self.running_minutes, 1),
        }


class DistrictHeatingDevice(Device):
    """Ogrzewanie miejskie - idealny regulator utrzymujacy stala temperature zima.

    W mieszkaniu z wezlem cieplnym prad nie ma wplywu na ogrzewanie, dlatego model
    nie odwzorowuje dynamiki grzejnikow. W sezonie grzewczym w kazdym kroku dostarcza
    tyle ciepla, ile potrzeba, by temperatura na koniec kroku byla rowna nastawie
    bazowej. Zyski od slonca i urzadzen zmniejszaja dostawe, ale nie moga jej
    odwrocic - grzejnik nie chlodzi. Urzadzenie musi byc krokowane po wszystkich
    zrodlach zyskow cieplnych, bo bilansuje to, co juz trafilo na magistrale.
    """

    category = DeviceCategory.THERMAL

    def __init__(self, config: DistrictHeatingConfig, building: BuildingConfig) -> None:
        super().__init__(
            device_id="district_heating",
            name=config.name,
            room=config.room,
            icon="radiator",
            enabled=config.enabled,
        )
        self.config = config
        self.building = building
        self.model = BuildingThermalModel(
            thermal_capacity_kwh_per_k=building.thermal_capacity_kwh_per_k,
            heat_loss_kw_per_k=building.heat_loss_kw_per_k,
            ventilation_kw_per_k=building.ventilation_kw_per_k,
        )
        self.last_thermal_kw = 0.0
        self.heat_kwh = 0.0

    def reset(self) -> None:
        super().reset()
        self.last_thermal_kw = 0.0
        self.heat_kwh = 0.0

    def compute_power_kw(self, ctx: DeviceContext) -> float:
        self.last_thermal_kw = 0.0
        if ctx.outdoor_running_mean_c >= self.config.heating_limit_temp_c:
            self.state = DeviceState.IDLE
            return 0.0

        free_temp_c = self.model.predict(
            indoor_temp_c=ctx.indoor_temp_c,
            outdoor_temp_c=ctx.weather.temperature_c,
            hvac_thermal_kw=ctx.bus.hvac_thermal_kw,
            solar_gain_kw=ctx.bus.solar_gain_kw,
            internal_gain_kw=ctx.bus.internal_gain_kw,
            hours=ctx.step_hours,
        )
        deficit_k = self.building.base_setpoint_c - free_temp_c
        thermal_kw = _clamp(
            deficit_k * self.building.thermal_capacity_kwh_per_k / max(ctx.step_hours, 1e-6),
            0.0,
            self.config.max_thermal_kw,
        )
        ctx.bus.hvac_thermal_kw += thermal_kw
        self.last_thermal_kw = thermal_kw
        self.heat_kwh += thermal_kw * ctx.step_hours
        self.state = DeviceState.HEATING if thermal_kw > 0.0 else DeviceState.IDLE
        return 0.0

    def detail(self) -> dict[str, Any]:
        return {
            "setpoint_c": self.building.base_setpoint_c,
            "thermal_kw": round(self.last_thermal_kw, 3),
            "heat_kwh": round(self.heat_kwh, 3),
            "heating_limit_temp_c": self.config.heating_limit_temp_c,
        }


def _clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))
