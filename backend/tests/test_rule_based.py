"""Testy planera regulowego na kontrolowanych danych wejsciowych.

Krzywa cen jest budowana w tescie (ceny maleja z kazda godzina), wiec najtanszy start
lezy zawsze na koncu dozwolonego okna. To najtrudniejszy przypadek dla terminow:
planer kusi sie na najpozniejszy start i kazdy blad w wyznaczeniu granicy od razu
konczy sie przekroczeniem terminu.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.control.rule_based import PriceAwareRuleStrategy
from app.control.strategy import ControlContext
from app.simulation.devices.base import Actions, Command, Device
from app.simulation.devices.charger import InterruptibleCharger
from app.simulation.devices.shiftable import ShiftableAppliance
from app.simulation.environment.events import ApplianceRequest, ChargeRequest
from app.simulation.environment.occupancy import OccupancySample
from app.simulation.environment.weather import WeatherSample
from app.simulation.scenario import (
    ChargerConfig,
    GridConfig,
    PhaseConfig,
    ScenarioConfig,
    ShiftableApplianceConfig,
)
from app.simulation.world import WorldState
from app.tariff.models import PriceCurve
from app.tariff.provider import TariffProvider

NOW = datetime(2026, 1, 12, 20, 0)
HORIZON_HOURS = 24
GRID_LIMIT_KW = 11.0


def falling_prices(tariff: TariffProvider) -> PriceCurve:
    curve = tariff.curve(NOW, HORIZON_HOURS)
    points = [
        point.model_copy(update={"energy": 1.0 - 0.02 * index, "distribution": 0.0})
        for index, point in enumerate(curve.points)
    ]
    return PriceCurve(points=points)


def appliance(
    device_id: str, minutes: int, power_kw: float, depends_on: str | None = None
) -> ShiftableAppliance:
    return ShiftableAppliance(
        ShiftableApplianceConfig(
            id=device_id,
            name=device_id,
            phases=[PhaseConfig(name="cykl", minutes=minutes, power_kw=power_kw)],
            depends_on=depends_on,
        )
    )


def world_with(devices: list[Device]) -> WorldState:
    scenario = ScenarioConfig(
        id="test", name="test", grid=GridConfig(connection_limit_kw=GRID_LIMIT_KW)
    )
    return WorldState(scenario, devices)


def control_context(world: WorldState, tariff: TariffProvider) -> ControlContext:
    weather = WeatherSample(
        timestamp=NOW,
        temperature_c=0.0,
        cloud_cover=0.5,
        ghi_w_m2=0.0,
        dni_w_m2=0.0,
        dhi_w_m2=0.0,
        sun_elevation_deg=-20.0,
        sun_azimuth_deg=300.0,
    )
    occupancy = OccupancySample(
        timestamp=NOW,
        residents=3,
        occupants_home=3,
        awake=True,
        cooking=False,
        hot_water_draw_l_per_min=0.0,
    )
    return ControlContext(
        now=NOW,
        step_minutes=1,
        world=world,
        tariff=tariff,
        prices=falling_prices(tariff),
        forecast=[],
        weather=weather,
        occupancy=occupancy,
        grid_limit_kw=GRID_LIMIT_KW,
    )


def plan(world: WorldState, tariff: TariffProvider) -> list[Command]:
    strategy = PriceAwareRuleStrategy()
    strategy.reset(world)
    return strategy.on_tick(control_context(world, tariff))


def scheduled_start(commands: list[Command], device_id: str) -> datetime:
    for command in commands:
        if command.device_id == device_id and command.action == Actions.SCHEDULE:
            start = command.payload["start"]
            assert isinstance(start, datetime)
            return start
    raise AssertionError(f"Brak planu startu dla {device_id}")


def charge_windows(commands: list[Command], device_id: str) -> list[tuple[datetime, datetime]]:
    for command in commands:
        if command.device_id == device_id and command.action == Actions.SET_CHARGE_WINDOWS:
            windows = command.payload["windows"]
            assert isinstance(windows, list)
            return windows
    raise AssertionError(f"Brak okien ladowania dla {device_id}")


class TestDependentAppliances:
    def test_parent_leaves_time_for_the_dependent_cycle(self, tariff: TariffProvider) -> None:
        """Pralka nie moze skonczyc tuz przed swoim terminem, jesli suszarka nie zdazy."""
        washer = appliance("washing_machine", minutes=120, power_kw=2.0)
        dryer = appliance("dryer", minutes=180, power_kw=0.5, depends_on="washing_machine")
        dryer.set_parent(washer)
        washer_deadline = NOW + timedelta(hours=10)
        dryer_deadline = NOW + timedelta(hours=10, minutes=30)
        washer.request_cycle(ApplianceRequest(washer.id, NOW, washer_deadline, "pranie"))
        dryer.request_cycle(ApplianceRequest(dryer.id, NOW, dryer_deadline, "suszenie"))

        commands = plan(world_with([washer, dryer]), tariff)
        washer_finish = scheduled_start(commands, washer.id) + timedelta(minutes=120)
        dryer_start = scheduled_start(commands, dryer.id)

        assert washer_finish <= washer_deadline
        assert dryer_start >= washer_finish
        assert dryer_start + timedelta(minutes=180) <= dryer_deadline


class TestChargeWindows:
    def test_partially_occupied_connection_gets_more_charging_time(
        self, tariff: TariffProvider
    ) -> None:
        """Gdy przylacze jest czesciowo zajete, planer dobiera dluzsze okna ladowania.

        Wallbox 11 kW na przylaczu 11 kW nigdy nie dostanie pelnej mocy, jesli pracuje
        jakikolwiek inny odbiornik. Zapotrzebowanie trzeba pokryc moca pozostala.
        """
        hours = 10
        deadline = NOW + timedelta(hours=hours)
        background = appliance("background", minutes=hours * 60, power_kw=3.0)
        background.request_cycle(ApplianceRequest(background.id, NOW, deadline, "tlo"))
        wallbox = InterruptibleCharger(
            ChargerConfig(
                id="ev_charger",
                name="wallbox",
                capacity_kwh=60.0,
                max_power_kw=11.0,
                min_power_kw=4.14,
                efficiency=1.0,
                initial_soc_ratio=0.0,
            )
        )
        energy_kwh = 22.0
        wallbox.request_charge(
            ChargeRequest(
                device_id=wallbox.id,
                plugged_in_at=NOW,
                deadline=deadline,
                energy_kwh=energy_kwh,
                label="ladowanie",
            )
        )

        commands = plan(world_with([background, wallbox]), tariff)
        windows = charge_windows(commands, wallbox.id)
        available_kw = GRID_LIMIT_KW - 3.0
        deliverable_kwh = sum(
            (end - start).total_seconds() / 3600.0 * available_kw for start, end in windows
        )

        assert all(end <= deadline for _, end in windows)
        assert deliverable_kwh >= energy_kwh
