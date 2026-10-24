"""Wytwarzanie i magazynowanie energii: instalacja PV oraz magazyn energii.

Oba urzadzenia sa opcjonalne (domyslnie wylaczone w scenariuszu). Magazyn energii
jest jedynym urzadzeniem krokowanym w drugiej fazie kroku symulacji - potrzebuje
znac bilans mocy pozostalych odbiornikow, zeby zdecydowac, czy ladowac nadwyzka z
PV, czy pokrywac deficyt.
"""

from __future__ import annotations

from contextlib import suppress
from datetime import datetime
from enum import StrEnum
from math import sqrt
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
from app.simulation.scenario import BatteryConfig, PVConfig

STANDARD_TEST_IRRADIANCE_W_M2 = 1000.0


class PVSystemDevice(Device):
    """Instalacja fotowoltaiczna - moc liczona z promieniowania na plaszczyzne modulow."""

    category = DeviceCategory.GENERATION

    def __init__(self, config: PVConfig) -> None:
        super().__init__(
            device_id="pv",
            name=config.name,
            room=config.room,
            icon="solar-panel",
            enabled=config.enabled,
        )
        self.config = config
        self.produced_kwh = 0.0
        self.last_poa_w_m2 = 0.0

    def reset(self) -> None:
        super().reset()
        self.produced_kwh = 0.0
        self.last_poa_w_m2 = 0.0

    def compute_power_kw(self, ctx: DeviceContext) -> float:
        poa_w_m2 = surface_irradiance(
            ctx.weather.components,
            ctx.weather.position,
            tilt_deg=self.config.tilt_deg,
            surface_azimuth_deg=self.config.azimuth_deg,
        )
        self.last_poa_w_m2 = poa_w_m2

        generation_kw = (
            self.config.peak_kw
            * poa_w_m2
            / STANDARD_TEST_IRRADIANCE_W_M2
            * self.config.performance_ratio
        )
        if generation_kw <= 0.0:
            self.state = DeviceState.IDLE
            return 0.0

        self.produced_kwh += generation_kw * ctx.step_hours
        self.state = DeviceState.GENERATING
        # Konwencja: wartosc ujemna oznacza oddawanie energii do instalacji.
        return -generation_kw

    def detail(self) -> dict[str, Any]:
        return {
            "peak_kw": self.config.peak_kw,
            "poa_w_m2": round(self.last_poa_w_m2, 1),
            "produced_kwh": round(self.produced_kwh, 3),
            "tilt_deg": self.config.tilt_deg,
            "azimuth_deg": self.config.azimuth_deg,
        }


class BatteryMode(StrEnum):
    """Tryb pracy magazynu energii."""

    IDLE = "idle"
    #: Maksymalizacja autokonsumpcji - reakcja wylacznie na bilans domu.
    SELF_CONSUMPTION = "self_consumption"
    #: Praca wg planu strategii - ladowanie z sieci i rozladowanie tylko w wyznaczonych
    #: oknach; nadwyzka z PV jest przyjmowana zawsze.
    PRICE_ARBITRAGE = "price_arbitrage"


class BatteryDevice(Device):
    """Magazyn energii reagujacy na bilans mocy budynku i na ceny."""

    category = DeviceCategory.STORAGE
    steps_last = True

    def __init__(self, config: BatteryConfig) -> None:
        super().__init__(
            device_id="battery",
            name=config.name,
            room=config.room,
            icon="battery",
            enabled=config.enabled,
        )
        self.config = config
        self.efficiency_one_way = sqrt(config.round_trip_efficiency)
        self.soc_kwh = config.capacity_kwh * config.initial_soc_ratio
        self.mode = BatteryMode.SELF_CONSUMPTION
        self.charge_windows: list[tuple[datetime, datetime]] = []
        self.discharge_windows: list[tuple[datetime, datetime]] = []
        #: Stan naladowania planowany na koniec biezacej godziny: ladowanie z sieci
        #: konczy sie na nim, a rozladowanie nie schodzi ponizej niego.
        self.target_soc_kwh: float | None = None
        self.target_until: datetime | None = None
        self.charged_kwh = 0.0
        self.discharged_kwh = 0.0

    def reset(self) -> None:
        super().reset()
        self.soc_kwh = self.config.capacity_kwh * self.config.initial_soc_ratio
        self.mode = BatteryMode.SELF_CONSUMPTION
        self.charge_windows = []
        self.discharge_windows = []
        self.target_soc_kwh = None
        self.target_until = None
        self.charged_kwh = 0.0
        self.discharged_kwh = 0.0

    def apply(self, command: Command) -> None:
        if command.action != Actions.SET_BATTERY_MODE:
            return
        mode = command.payload.get("mode")
        if isinstance(mode, str):
            # Nieznany tryb jest ignorowany - urzadzenie zostaje przy dotychczasowym.
            with suppress(ValueError):
                self.mode = BatteryMode(mode)
        self.charge_windows = _as_windows(command.payload.get("charge_windows"))
        self.discharge_windows = _as_windows(command.payload.get("discharge_windows"))
        target = command.payload.get("target_soc_kwh")
        until = command.payload.get("target_until")
        if isinstance(target, int | float) and isinstance(until, datetime):
            self.target_soc_kwh = float(target)
            self.target_until = until
        else:
            self.target_soc_kwh = None
            self.target_until = None

    def _active_target(self, now: datetime) -> float | None:
        if self.target_soc_kwh is None or self.target_until is None or now >= self.target_until:
            return None
        return self.target_soc_kwh

    # ------------------------------------------------------------------
    # Ograniczenia mocy wynikajace ze stanu naladowania
    # ------------------------------------------------------------------
    @property
    def min_soc_kwh(self) -> float:
        return self.config.capacity_kwh * self.config.min_soc_ratio

    @property
    def soc_ratio(self) -> float:
        return self.soc_kwh / max(self.config.capacity_kwh, 1e-9)

    def _max_charge_kw(self, step_hours: float) -> float:
        headroom_kwh = max(0.0, self.config.capacity_kwh - self.soc_kwh)
        by_energy = headroom_kwh / max(self.efficiency_one_way * step_hours, 1e-9)
        return min(self.config.max_charge_kw, by_energy)

    def _max_discharge_kw(self, step_hours: float) -> float:
        available_kwh = max(0.0, self.soc_kwh - self.min_soc_kwh)
        by_energy = available_kwh * self.efficiency_one_way / max(step_hours, 1e-9)
        return min(self.config.max_discharge_kw, by_energy)

    def _charge_to_kw(self, target_kwh: float, step_hours: float) -> float:
        headroom_kwh = max(0.0, min(target_kwh, self.config.capacity_kwh) - self.soc_kwh)
        return headroom_kwh / max(self.efficiency_one_way * step_hours, 1e-9)

    def _discharge_to_kw(self, floor_kwh: float, step_hours: float) -> float:
        available_kwh = max(0.0, self.soc_kwh - max(floor_kwh, self.min_soc_kwh))
        return available_kwh * self.efficiency_one_way / max(step_hours, 1e-9)

    def _in_window(self, windows: list[tuple[datetime, datetime]], now: datetime) -> bool:
        return any(start <= now < end for start, end in windows)

    # ------------------------------------------------------------------
    # Krok symulacji
    # ------------------------------------------------------------------
    def compute_power_kw(self, ctx: DeviceContext) -> float:
        if self.mode is BatteryMode.IDLE:
            self.state = DeviceState.IDLE
            return 0.0

        surplus_kw = max(0.0, -ctx.net_load_kw)
        deficit_kw = max(0.0, ctx.net_load_kw)

        charge_kw = 0.0
        discharge_kw = 0.0
        arbitrage = self.mode is BatteryMode.PRICE_ARBITRAGE
        target = self._active_target(ctx.now) if arbitrage else None

        if arbitrage and self._in_window(self.charge_windows, ctx.now):
            # Falownik mierzy pobor na przylaczu i laduje z sieci tylko pozostala moca.
            headroom_kw = max(0.0, ctx.grid_limit_kw - ctx.net_load_kw)
            charge_kw = min(self._max_charge_kw(ctx.step_hours), headroom_kw)
            if target is not None:
                charge_kw = min(charge_kw, self._charge_to_kw(target, ctx.step_hours))
            # Nadwyzka z PV jest zawsze przyjmowana, nawet po osiagnieciu celu.
            charge_kw = max(charge_kw, min(surplus_kw, self._max_charge_kw(ctx.step_hours)))
        elif surplus_kw > 0.0:
            charge_kw = min(surplus_kw, self._max_charge_kw(ctx.step_hours))
        elif deficit_kw > 0.0:
            discharge_allowed = not arbitrage or self._in_window(self.discharge_windows, ctx.now)
            if discharge_allowed:
                discharge_kw = min(deficit_kw, self._max_discharge_kw(ctx.step_hours))
                if target is not None:
                    discharge_kw = min(discharge_kw, self._discharge_to_kw(target, ctx.step_hours))

        if charge_kw > 0.0:
            self.soc_kwh = min(
                self.config.capacity_kwh,
                self.soc_kwh + charge_kw * self.efficiency_one_way * ctx.step_hours,
            )
            self.charged_kwh += charge_kw * ctx.step_hours
            self.state = DeviceState.CHARGING
            return charge_kw

        if discharge_kw > 0.0:
            self.soc_kwh = max(
                self.min_soc_kwh,
                self.soc_kwh - discharge_kw / self.efficiency_one_way * ctx.step_hours,
            )
            self.discharged_kwh += discharge_kw * ctx.step_hours
            self.state = DeviceState.DISCHARGING
            return -discharge_kw

        self.state = DeviceState.IDLE
        return 0.0

    def progress(self) -> float | None:
        return round(self.soc_ratio, 4)

    def detail(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "soc_kwh": round(self.soc_kwh, 3),
            "soc_ratio": round(self.soc_ratio, 4),
            "capacity_kwh": self.config.capacity_kwh,
            "charged_kwh": round(self.charged_kwh, 3),
            "discharged_kwh": round(self.discharged_kwh, 3),
            "charge_windows": [{"start": s, "end": e} for s, e in self.charge_windows],
            "discharge_windows": [{"start": s, "end": e} for s, e in self.discharge_windows],
            "target_soc_kwh": (
                round(self.target_soc_kwh, 3) if self.target_soc_kwh is not None else None
            ),
        }


def _as_windows(raw: Any) -> list[tuple[datetime, datetime]]:
    if not raw:
        return []
    windows: list[tuple[datetime, datetime]] = []
    for item in raw:
        try:
            start, end = item
        except (TypeError, ValueError):
            continue
        if isinstance(start, datetime) and isinstance(end, datetime):
            windows.append((start, end))
    return windows
