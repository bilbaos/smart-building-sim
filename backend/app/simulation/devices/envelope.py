"""Urzadzenia sprzezone ze srodowiskiem: rolety, oswietlenie i obciazenie bytowe.

Rolety nie sa atrapa - ich pozycja wprost skaluje zyski sloneczne trafiajace do
modelu termicznego budynku, wiec zima otwarcie przeszklen w sloneczne popoludnie
realnie obniza prace pompy ciepla, a latem ich zamkniecie ogranicza prace
klimatyzacji.

Uproszczenie: model pomija poprawe izolacyjnosci okna przy zamknietej rolecie w
nocy - liczy sie wylacznie skladowa sloneczna.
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
from app.simulation.environment.solar import surface_irradiance
from app.simulation.scenario import (
    BaseLoadConfig,
    BlindsConfig,
    BuildingConfig,
    LightingConfig,
)

WINDOW_TILT_DEG = 90.0
POSITION_EPSILON = 0.01


class BlindsDevice(Device):
    """Rolety zewnetrzne sterujace zyskami slonecznymi przez przeszklenia."""

    category = DeviceCategory.ENVIRONMENTAL

    def __init__(self, config: BlindsConfig, building: BuildingConfig) -> None:
        super().__init__(
            device_id="blinds",
            name=config.name,
            room=config.room,
            icon="blinds",
            enabled=config.enabled,
        )
        self.config = config
        self.building = building
        self.position = 1.0
        self.moves = 0
        self.last_solar_gain_kw = 0.0
        self._pending_move = False

    def reset(self) -> None:
        super().reset()
        self.position = 1.0
        self.moves = 0
        self.last_solar_gain_kw = 0.0
        self._pending_move = False

    def apply(self, command: Command) -> None:
        if command.action != Actions.SET_POSITION:
            return
        value = command.payload.get("position")
        if not isinstance(value, int | float):
            return
        target = max(0.0, min(1.0, float(value)))
        if abs(target - self.position) > POSITION_EPSILON:
            self.position = target
            self.moves += 1
            self._pending_move = True

    def solar_gain_kw(self, ctx: DeviceContext) -> float:
        """Moc cieplna wnoszona przez promieniowanie sloneczne przez okna."""
        poa_w_m2 = surface_irradiance(
            ctx.weather.components,
            ctx.weather.position,
            tilt_deg=WINDOW_TILT_DEG,
            surface_azimuth_deg=self.building.window_azimuth_deg,
        )
        return (
            poa_w_m2
            * self.building.window_area_m2
            * self.building.window_g_value
            * self.position
            / 1000.0
        )

    def compute_power_kw(self, ctx: DeviceContext) -> float:
        gain_kw = self.solar_gain_kw(ctx)
        ctx.bus.solar_gain_kw += gain_kw
        self.last_solar_gain_kw = gain_kw

        power = 0.0
        if self._pending_move:
            # Energia silnika rozlozona na jeden krok symulacji.
            power = self.config.motor_wh_per_move / 1000.0 / max(ctx.step_hours, 1e-9)
            self._pending_move = False

        self.state = DeviceState.RUNNING if self.position > 0.5 else DeviceState.IDLE
        return power

    def detail(self) -> dict[str, Any]:
        return {
            "position": round(self.position, 3),
            "open_percent": round(self.position * 100.0, 1),
            "solar_gain_kw": round(self.last_solar_gain_kw, 3),
            "moves": self.moves,
            "window_area_m2": self.building.window_area_m2,
            "window_azimuth_deg": self.building.window_azimuth_deg,
        }


class LightingDevice(Device):
    """Oswietlenie LED sterowane obecnoscia domownikow i poziomem swiatla dziennego."""

    category = DeviceCategory.ENVIRONMENTAL

    def __init__(self, config: LightingConfig) -> None:
        super().__init__(
            device_id="lighting",
            name=config.name,
            room=config.room,
            icon="lightbulb",
            enabled=config.enabled,
        )
        self.config = config

    def compute_power_kw(self, ctx: DeviceContext) -> float:
        occupancy = ctx.occupancy
        if not occupancy.anyone_home or not occupancy.awake:
            self.state = DeviceState.IDLE
            return self.config.standby_kw

        daylight = ctx.weather.ghi_w_m2
        if daylight >= self.config.daylight_threshold_w_m2:
            self.state = DeviceState.IDLE
            return self.config.standby_kw

        # Plynne sciemnianie: im ciemniej na zewnatrz, tym wieksza moc opraw.
        deficit = 1.0 - daylight / max(self.config.daylight_threshold_w_m2, 1e-6)
        power = self.config.rated_kw * max(0.0, min(1.0, deficit)) + self.config.standby_kw
        ctx.bus.internal_gain_kw += power
        self.state = DeviceState.RUNNING
        return power

    def detail(self) -> dict[str, Any]:
        return {
            "rated_kw": self.config.rated_kw,
            "daylight_threshold_w_m2": self.config.daylight_threshold_w_m2,
        }


class BaseLoadDevice(Device):
    """Obciazenie nieelastyczne: lodowka, elektronika, gotowanie.

    Tego obciazenia optymalizator nie przesuwa - stanowi tlo, dzieki ktoremu
    porownanie scenariuszy nie jest oderwane od realnego profilu gospodarstwa.
    """

    category = DeviceCategory.BASELOAD

    def __init__(self, config: BaseLoadConfig) -> None:
        super().__init__(
            device_id="base_load",
            name=config.name,
            room=config.room,
            icon="plug-multiple",
            enabled=config.enabled,
        )
        self.config = config

    def _fridge_kw(self, ctx: DeviceContext) -> float:
        """Sprezarka lodowki pracuje cyklicznie - faza wynika z pory doby."""
        period = max(1, self.config.fridge_period_minutes)
        minute_of_day = ctx.now.hour * 60 + ctx.now.minute
        phase = (minute_of_day % period) / period
        return self.config.fridge_kw if phase < self.config.fridge_duty_cycle else 0.0

    def compute_power_kw(self, ctx: DeviceContext) -> float:
        occupancy = ctx.occupancy
        power = self.config.always_on_kw + self._fridge_kw(ctx)

        if occupancy.anyone_home and occupancy.awake:
            power += self.config.awake_activity_kw
        if occupancy.cooking:
            power += self.config.cooking_kw

        ctx.bus.internal_gain_kw += power * self.config.internal_gain_ratio
        self.state = DeviceState.RUNNING
        return power

    def detail(self) -> dict[str, Any]:
        return {
            "always_on_kw": self.config.always_on_kw,
            "fridge_kw": self.config.fridge_kw,
            "cooking_kw": self.config.cooking_kw,
        }
