"""Testy maszyn stanow urzadzen.

Kazde urzadzenie jest sprawdzane w izolacji, na konfiguracji zdefiniowanej w tescie,
a nie na scenariuszu z pliku - inaczej zmiana parametrow budynku odniesienia zmienialaby
wynik testu jednostkowego. Weryfikowane sa te wlasciwosci, na ktorych opiera sie
optymalizator: nieprzerywalnosc cyklu AGD, zaleznosc suszarki od pralki, gwarancja
dotrzymania terminu ladowania oraz reakcja urzadzen termicznych na sezon i histereze.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from random import Random

import pytest

from app.simulation.devices.base import (
    Actions,
    Command,
    Device,
    DeviceContext,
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
from app.simulation.environment.events import ApplianceRequest, ChargeRequest
from app.simulation.environment.occupancy import OccupancySample
from app.simulation.environment.weather import WeatherSample
from app.simulation.scenario import (
    AirConditionerConfig,
    BaseLoadConfig,
    BatteryConfig,
    BlindsConfig,
    BuildingConfig,
    ChargerConfig,
    DHWTankConfig,
    DistrictHeatingConfig,
    HeatPumpConfig,
    LightingConfig,
    PhaseConfig,
    PVConfig,
    ScenarioConfig,
    ShiftableApplianceConfig,
)
from app.simulation.thermal.rc_model import BuildingThermalModel

START = datetime(2026, 1, 12, 18, 0)


# ----------------------------------------------------------------------
# Pomocnicze konstruktory kontekstu
# ----------------------------------------------------------------------
def weather_sample(
    moment: datetime = START,
    temperature_c: float = 0.0,
    ghi_w_m2: float = 0.0,
    elevation_deg: float = 0.0,
    azimuth_deg: float = 180.0,
) -> WeatherSample:
    return WeatherSample(
        timestamp=moment,
        temperature_c=temperature_c,
        cloud_cover=0.5,
        ghi_w_m2=ghi_w_m2,
        dni_w_m2=ghi_w_m2 * 0.6,
        dhi_w_m2=ghi_w_m2 * 0.4,
        sun_elevation_deg=elevation_deg,
        sun_azimuth_deg=azimuth_deg,
    )


def occupancy_sample(
    moment: datetime = START,
    occupants_home: int = 3,
    awake: bool = True,
    cooking: bool = False,
    draw_l_per_min: float = 0.0,
) -> OccupancySample:
    return OccupancySample(
        timestamp=moment,
        residents=3,
        occupants_home=occupants_home,
        awake=awake,
        cooking=cooking,
        hot_water_draw_l_per_min=draw_l_per_min,
    )


def context(
    moment: datetime = START,
    *,
    step_minutes: int = 1,
    indoor_temp_c: float = 21.0,
    dhw_temp_c: float = 50.0,
    outdoor_temp_c: float = 0.0,
    outdoor_running_mean_c: float | None = None,
    ghi_w_m2: float = 0.0,
    elevation_deg: float = 0.0,
    draw_l_per_min: float = 0.0,
    occupants_home: int = 3,
    awake: bool = True,
    cooking: bool = False,
    bus: ThermalBus | None = None,
    net_load_kw: float = 0.0,
    grid_limit_kw: float = float("inf"),
) -> DeviceContext:
    return DeviceContext(
        now=moment,
        step_minutes=step_minutes,
        weather=weather_sample(
            moment,
            temperature_c=outdoor_temp_c,
            ghi_w_m2=ghi_w_m2,
            elevation_deg=elevation_deg,
        ),
        occupancy=occupancy_sample(
            moment,
            occupants_home=occupants_home,
            awake=awake,
            cooking=cooking,
            draw_l_per_min=draw_l_per_min,
        ),
        indoor_temp_c=indoor_temp_c,
        dhw_temp_c=dhw_temp_c,
        bus=bus if bus is not None else ThermalBus(),
        rng=Random(0),
        outdoor_running_mean_c=(
            outdoor_temp_c if outdoor_running_mean_c is None else outdoor_running_mean_c
        ),
        net_load_kw=net_load_kw,
        grid_limit_kw=grid_limit_kw,
    )


def run_minutes(device: Device, minutes: int, **kwargs: object) -> list[float]:
    """Krokuje urzadzenie minuta po minucie i zwraca kolejne wartosci mocy."""
    return [
        device.step(context(START + timedelta(minutes=offset), **kwargs))  # type: ignore[arg-type]
        for offset in range(minutes)
    ]


def appliance_request(device_id: str, hours: float = 8.0) -> ApplianceRequest:
    return ApplianceRequest(
        device_id=device_id,
        requested_at=START,
        deadline=START + timedelta(hours=hours),
        label="zgloszenie testowe",
    )


def charge_request(device_id: str, energy_kwh: float, hours: float = 12.0) -> ChargeRequest:
    return ChargeRequest(
        device_id=device_id,
        plugged_in_at=START,
        deadline=START + timedelta(hours=hours),
        energy_kwh=energy_kwh,
        label="ladowanie testowe",
    )


# ----------------------------------------------------------------------
# Urzadzenia przesuwalne
# ----------------------------------------------------------------------
def washer_config(
    device_id: str = "washing_machine", **overrides: object
) -> ShiftableApplianceConfig:
    payload: dict[str, object] = {
        "id": device_id,
        "name": "Pralka",
        "room": "lazienka",
        "phases": [
            PhaseConfig(name="grzanie", minutes=20, power_kw=1.8),
            PhaseConfig(name="pranie", minutes=30, power_kw=0.3),
            PhaseConfig(name="wirowanie", minutes=10, power_kw=0.6),
        ],
    }
    payload.update(overrides)
    return ShiftableApplianceConfig.model_validate(payload)


class TestShiftableAppliance:
    def test_ignores_start_without_request(self) -> None:
        device = ShiftableAppliance(washer_config())

        device.apply(Command(device.id, Actions.START))
        powers = run_minutes(device, 5)

        assert device.state is DeviceState.IDLE
        assert powers == [0.0] * 5

    def test_request_waits_for_schedule(self) -> None:
        device = ShiftableAppliance(washer_config())
        device.request_cycle(appliance_request(device.id))

        powers = run_minutes(device, 30)

        assert device.state is DeviceState.PENDING
        assert sum(powers) == 0.0

    def test_starts_at_planned_moment(self) -> None:
        device = ShiftableAppliance(washer_config())
        device.request_cycle(appliance_request(device.id))
        planned = START + timedelta(minutes=10)
        device.apply(Command(device.id, Actions.SCHEDULE, {"start": planned}))

        powers = run_minutes(device, 12)

        assert powers[:10] == [0.0] * 10
        assert powers[10] == pytest.approx(1.8)
        assert device.state is DeviceState.RUNNING

    def test_cycle_energy_matches_phase_profile(self) -> None:
        config = washer_config()
        device = ShiftableAppliance(config)
        device.request_cycle(appliance_request(device.id))
        device.apply(Command(device.id, Actions.START))

        powers = run_minutes(device, config.duration_minutes)

        assert sum(powers) / 60.0 == pytest.approx(config.cycle_energy_kwh, rel=1e-9)
        assert device.completed_cycles == 1
        assert device.state is DeviceState.IDLE

    def test_cycle_cannot_be_interrupted(self) -> None:
        device = ShiftableAppliance(washer_config())
        device.request_cycle(appliance_request(device.id))
        device.apply(Command(device.id, Actions.START))
        run_minutes(device, 5)

        device.apply(Command(device.id, Actions.CANCEL))
        powers = run_minutes(device, 5)

        assert device.state is DeviceState.RUNNING
        assert all(power > 0.0 for power in powers)

    def test_manual_stop_pauses_cycle_and_blocks_strategy(self) -> None:
        config = washer_config()
        device = ShiftableAppliance(config)
        device.request_cycle(appliance_request(device.id))
        device.apply(Command(device.id, Actions.START))
        run_minutes(device, 5)

        device.apply(Command(device.id, Actions.CANCEL, manual=True))
        device.apply(Command(device.id, Actions.START))
        powers = run_minutes(device, 10)

        assert device.state is DeviceState.OFF
        assert powers == [0.0] * 10
        assert device.remaining_minutes == pytest.approx(config.duration_minutes - 5)

    def test_manual_start_resumes_paused_cycle(self) -> None:
        config = washer_config()
        device = ShiftableAppliance(config)
        device.request_cycle(appliance_request(device.id))
        device.apply(Command(device.id, Actions.START))
        run_minutes(device, 5)
        device.apply(Command(device.id, Actions.CANCEL, manual=True))
        run_minutes(device, 3)

        device.apply(Command(device.id, Actions.START, manual=True))
        powers = run_minutes(device, config.duration_minutes - 5)

        assert sum(powers) > 0.0
        assert device.completed_cycles == 1
        assert device.state is DeviceState.IDLE

    def test_manual_start_without_request_runs_cycle(self) -> None:
        config = washer_config()
        device = ShiftableAppliance(config)

        device.apply(Command(device.id, Actions.START, manual=True))
        powers = run_minutes(device, config.duration_minutes)

        assert powers[0] == pytest.approx(1.8)
        assert device.completed_cycles == 1
        assert device.deadline_misses == 0

    def test_late_finish_counts_as_deadline_miss(self) -> None:
        config = washer_config()
        device = ShiftableAppliance(config)
        deadline = START + timedelta(minutes=30)
        device.request_cycle(ApplianceRequest(device.id, START, deadline, "zgloszenie testowe"))
        device.apply(Command(device.id, Actions.START))

        run_minutes(device, config.duration_minutes)

        assert device.deadline_misses == 1
        # Cykl konczy sie po ``duration_minutes`` od startu, wiec opoznienie jest
        # roznica miedzy dlugoscia cyklu a zapasem czasu do terminu.
        assert device.total_late_minutes == pytest.approx(config.duration_minutes - 30)

    def test_dryer_waits_for_parent_cycle(self) -> None:
        washer = ShiftableAppliance(washer_config())
        dryer = ShiftableAppliance(
            washer_config(
                "tumble_dryer",
                name="Suszarka",
                depends_on="washing_machine",
                phases=[PhaseConfig(name="suszenie", minutes=10, power_kw=2.0)],
            )
        )
        dryer.set_parent(washer)

        for device in (washer, dryer):
            device.request_cycle(appliance_request(device.id))
            device.apply(Command(device.id, Actions.START))

        for offset in range(70):
            ctx = context(START + timedelta(minutes=offset))
            washer.step(ctx)
            dryer.step(ctx)
            if washer.state is DeviceState.RUNNING:
                assert dryer.last_power_kw == 0.0

        assert dryer.state in (DeviceState.RUNNING, DeviceState.IDLE)
        assert washer.completed_cycles == 1

    def test_second_request_is_queued(self) -> None:
        config = washer_config()
        device = ShiftableAppliance(config)
        device.request_cycle(appliance_request(device.id))
        device.apply(Command(device.id, Actions.START))
        device.request_cycle(appliance_request(device.id, hours=20))

        run_minutes(device, config.duration_minutes)

        assert device.completed_cycles == 1
        assert device.state is DeviceState.PENDING
        assert device.detail()["queued_requests"] == 0

    def test_internal_gain_is_shared_with_building(self) -> None:
        config = washer_config(internal_gain_ratio=0.5)
        device = ShiftableAppliance(config)
        device.request_cycle(appliance_request(device.id))
        device.apply(Command(device.id, Actions.START))

        bus = ThermalBus()
        power = device.step(context(START, bus=bus))

        assert bus.internal_gain_kw == pytest.approx(power * 0.5)

    def test_delay_start_draw_while_waiting_for_planned_start(self) -> None:
        device = ShiftableAppliance(washer_config(standby_kw=0.002, delay_start_kw=0.004))
        device.request_cycle(appliance_request(device.id))
        pending = run_minutes(device, 3)
        planned = START + timedelta(minutes=13)
        device.apply(Command(device.id, Actions.SCHEDULE, {"start": planned}))

        powers = [
            device.step(context(START + timedelta(minutes=offset))) for offset in range(3, 14)
        ]

        assert pending == [pytest.approx(0.002)] * 3
        assert powers[:10] == [pytest.approx(0.004)] * 10
        assert powers[10] == pytest.approx(1.8)

    def test_returns_to_network_standby_after_cycle(self) -> None:
        config = washer_config(standby_kw=0.002, delay_start_kw=0.004)
        device = ShiftableAppliance(config)
        device.request_cycle(appliance_request(device.id))
        device.apply(Command(device.id, Actions.START))

        powers = run_minutes(device, config.duration_minutes + 5)

        assert sum(powers[: config.duration_minutes]) / 60.0 == pytest.approx(
            config.cycle_energy_kwh, rel=1e-9
        )
        assert powers[config.duration_minutes :] == [pytest.approx(0.002)] * 5


# ----------------------------------------------------------------------
# Odbiorniki przerywalne
# ----------------------------------------------------------------------
def charger_config(**overrides: object) -> ChargerConfig:
    payload: dict[str, object] = {
        "id": "ev_charger",
        "name": "Wallbox",
        "capacity_kwh": 60.0,
        "max_power_kw": 7.4,
        "efficiency": 1.0,
        "initial_soc_ratio": 0.5,
    }
    payload.update(overrides)
    return ChargerConfig.model_validate(payload)


class TestInterruptibleCharger:
    def test_waits_outside_assigned_windows(self) -> None:
        device = InterruptibleCharger(charger_config())
        device.request_charge(charge_request(device.id, 10.0))
        window_start = START + timedelta(hours=4)
        device.apply(
            Command(
                device.id,
                Actions.SET_CHARGE_WINDOWS,
                {"windows": [(window_start, window_start + timedelta(hours=2))]},
            )
        )

        powers = run_minutes(device, 60)

        assert sum(powers) == 0.0
        assert device.state is DeviceState.SCHEDULED

    def test_charges_inside_window(self) -> None:
        device = InterruptibleCharger(charger_config())
        device.request_charge(charge_request(device.id, 10.0))
        device.apply(
            Command(
                device.id,
                Actions.SET_CHARGE_WINDOWS,
                {"windows": [(START, START + timedelta(hours=2))]},
            )
        )

        powers = run_minutes(device, 30)

        assert powers[0] == pytest.approx(7.4)
        assert device.state is DeviceState.CHARGING
        assert device.soc_kwh == pytest.approx(30.0 + 7.4 * 0.5, rel=1e-6)

    def test_stops_after_delivering_requested_energy(self) -> None:
        device = InterruptibleCharger(charger_config())
        device.request_charge(charge_request(device.id, 2.0))
        device.apply(Command(device.id, Actions.START))

        powers = run_minutes(device, 40)

        assert sum(powers) / 60.0 == pytest.approx(2.0, rel=1e-6)
        assert device.completed_sessions == 1
        assert device.state is DeviceState.IDLE

    def test_forced_charging_protects_deadline(self) -> None:
        """Bez okien ladowania urzadzenie samo rusza, gdy czasu wystarcza juz tylko na doladowanie."""
        device = InterruptibleCharger(charger_config())
        device.request_charge(charge_request(device.id, 7.4, hours=2.0))

        powers = [
            device.step(context(START + timedelta(minutes=offset))) for offset in range(0, 120, 5)
        ]

        assert powers[0] == 0.0
        assert device.forced_minutes > 0.0
        assert device.deadline_misses == 0

    def test_manual_stop_overrides_strategy_and_forced_charging(self) -> None:
        device = InterruptibleCharger(charger_config())
        device.request_charge(charge_request(device.id, 7.4, hours=2.0))
        device.apply(Command(device.id, Actions.CANCEL, manual=True))
        device.apply(Command(device.id, Actions.START))

        powers = [
            device.step(context(START + timedelta(minutes=offset))) for offset in range(0, 120, 5)
        ]

        assert powers == [0.0] * len(powers)
        assert device.state is DeviceState.OFF

    def test_manual_start_charges_without_request(self) -> None:
        device = InterruptibleCharger(charger_config())

        device.apply(Command(device.id, Actions.START, manual=True))
        powers = run_minutes(device, 5)

        assert powers[0] == pytest.approx(7.4)
        assert device.state is DeviceState.CHARGING

    def test_missed_deadline_is_counted_once(self) -> None:
        device = InterruptibleCharger(charger_config(max_power_kw=1.0))
        device.request_charge(charge_request(device.id, 20.0, hours=0.5))
        device.apply(Command(device.id, Actions.CANCEL))

        for offset in range(60):
            device.step(context(START + timedelta(minutes=offset)))

        assert device.deadline_misses == 1
        assert device.unmet_energy_kwh > 0.0

    def test_curtailment_returns_energy_to_the_grid_limit(self) -> None:
        device = InterruptibleCharger(charger_config())
        device.request_charge(charge_request(device.id, 10.0))
        device.apply(Command(device.id, Actions.START))

        ctx = context(START)
        before = device.step(ctx)
        soc_after_step = device.soc_kwh
        after = device.curtail(3.0, ctx)

        assert before == pytest.approx(7.4)
        assert after == pytest.approx(3.0)
        assert device.curtailed_kwh == pytest.approx((7.4 - 3.0) / 60.0)
        assert device.soc_kwh == pytest.approx(soc_after_step - (7.4 - 3.0) / 60.0)

    def test_forced_charging_is_curtailed_last(self) -> None:
        device = InterruptibleCharger(charger_config())
        device.request_charge(charge_request(device.id, 3.0, hours=0.5))

        device.step(context(START))

        assert device.curtailment_rank() == 1

    def test_curtailment_below_minimum_current_pauses_charging(self) -> None:
        """Samochod nie laduje sie ponizej 6 A - zbyt male ograniczenie wstrzymuje sesje."""
        device = InterruptibleCharger(charger_config(min_power_kw=1.4))
        device.request_charge(charge_request(device.id, 10.0))
        device.apply(Command(device.id, Actions.START))

        ctx = context(START)
        device.step(ctx)
        soc_before_step = device.soc_kwh - 7.4 / 60.0
        after = device.curtail(1.0, ctx)

        assert after == 0.0
        assert device.state is DeviceState.SCHEDULED
        assert device.soc_kwh == pytest.approx(soc_before_step)

    def test_curtailment_above_minimum_current_keeps_charging(self) -> None:
        device = InterruptibleCharger(charger_config(min_power_kw=1.4))
        device.request_charge(charge_request(device.id, 10.0))
        device.apply(Command(device.id, Actions.START))

        ctx = context(START)
        device.step(ctx)

        assert device.curtail(2.0, ctx) == pytest.approx(2.0)

    def test_minimum_power_cannot_exceed_maximum(self) -> None:
        with pytest.raises(ValueError):
            charger_config(min_power_kw=8.0)


# ----------------------------------------------------------------------
# Urzadzenia termiczne
# ----------------------------------------------------------------------
class TestHeatPumpDevice:
    def test_idle_above_heating_limit(self) -> None:
        building = BuildingConfig()
        device = HeatPumpDevice(HeatPumpConfig(), building)

        power = device.step(context(outdoor_temp_c=18.0, indoor_temp_c=19.0))

        assert device.state is DeviceState.IDLE
        assert power == pytest.approx(HeatPumpConfig().standby_kw)

    def test_starts_only_after_hysteresis_drop(self) -> None:
        config = HeatPumpConfig(hysteresis_k=0.4)
        device = HeatPumpDevice(config, BuildingConfig())
        device.apply(Command(device.id, Actions.SET_SETPOINT, {"setpoint_c": 21.5}))

        just_below = device.step(context(outdoor_temp_c=0.0, indoor_temp_c=21.3))
        well_below = device.step(context(outdoor_temp_c=0.0, indoor_temp_c=21.0))

        assert just_below == pytest.approx(config.standby_kw)
        assert well_below > config.standby_kw
        assert device.state is DeviceState.HEATING

    def test_setpoint_cannot_violate_comfort_band(self) -> None:
        building = BuildingConfig(comfort_min_c=20.0)
        config = HeatPumpConfig(hysteresis_k=0.4)
        device = HeatPumpDevice(config, building)

        device.apply(Command(device.id, Actions.SET_SETPOINT, {"setpoint_c": 18.0}))

        assert device.setpoint_c == pytest.approx(20.0 + 0.4 + 0.2)
        assert device.setpoint_c - config.hysteresis_k > building.comfort_min_c

    def test_thermal_output_feeds_building_bus(self) -> None:
        device = HeatPumpDevice(HeatPumpConfig(), BuildingConfig())
        bus = ThermalBus()

        electrical = device.step(context(outdoor_temp_c=-5.0, indoor_temp_c=19.0, bus=bus))

        assert bus.hvac_thermal_kw > 0.0
        assert device.last_cop > 1.0
        assert electrical == pytest.approx(
            bus.hvac_thermal_kw / device.last_cop + HeatPumpConfig().standby_kw
        )

    def test_power_is_capped_by_device_rating(self) -> None:
        config = HeatPumpConfig(max_thermal_kw=4.0)
        device = HeatPumpDevice(config, BuildingConfig())
        bus = ThermalBus()

        device.step(context(outdoor_temp_c=-20.0, indoor_temp_c=15.0, bus=bus))

        assert bus.hvac_thermal_kw == pytest.approx(4.0)

    def test_capacity_curve_is_interpolated_and_clamped(self) -> None:
        config = HeatPumpConfig(
            capacity_curve=[
                {"outdoor_temp_c": 7.0, "max_thermal_kw": 9.0},
                {"outdoor_temp_c": -7.0, "max_thermal_kw": 7.0},
            ]
        )

        assert config.max_thermal_at(0.0) == pytest.approx(8.0)
        assert config.max_thermal_at(-20.0) == pytest.approx(7.0)
        assert config.max_thermal_at(15.0) == pytest.approx(9.0)

    def test_compressor_follows_capacity_curve(self) -> None:
        config = HeatPumpConfig(
            capacity_curve=[
                {"outdoor_temp_c": -7.0, "max_thermal_kw": 5.0},
                {"outdoor_temp_c": 7.0, "max_thermal_kw": 9.0},
            ]
        )
        device = HeatPumpDevice(config, BuildingConfig())
        bus = ThermalBus()

        device.step(context(outdoor_temp_c=-10.0, indoor_temp_c=21.0, bus=bus))

        assert bus.hvac_thermal_kw == pytest.approx(5.0)
        assert device.last_backup_kw == 0.0

    def test_backup_heater_covers_losses_beyond_capacity(self) -> None:
        building = BuildingConfig()
        config = HeatPumpConfig(max_thermal_kw=6.0, backup_heater_kw=3.0)
        device = HeatPumpDevice(config, building)
        bus = ThermalBus()
        outdoor, indoor = -15.0, 21.0

        electrical = device.step(context(outdoor_temp_c=outdoor, indoor_temp_c=indoor, bus=bus))

        losses = device.ua_kw_per_k * (indoor - outdoor)
        assert device.last_backup_kw == pytest.approx(min(3.0, losses - 6.0))
        assert bus.hvac_thermal_kw == pytest.approx(6.0 + device.last_backup_kw)
        assert electrical == pytest.approx(
            6.0 / device.last_cop + device.last_backup_kw + config.standby_kw
        )

    def test_backup_heater_is_not_used_for_fast_preheating(self) -> None:
        """Podniesienie nastawy przy zapasie mocy sprezarki nie wlacza grzalki (COP = 1)."""
        config = HeatPumpConfig(max_thermal_kw=6.0, backup_heater_kw=3.0)
        device = HeatPumpDevice(config, BuildingConfig())
        device.apply(Command(device.id, Actions.SET_SETPOINT, {"setpoint_c": 23.0}))

        device.step(context(outdoor_temp_c=5.0, indoor_temp_c=21.5))

        assert device.state is DeviceState.HEATING
        assert device.last_backup_kw == 0.0

    def test_backup_heater_recovers_comfort_violation(self) -> None:
        building = BuildingConfig(comfort_min_c=20.0)
        config = HeatPumpConfig(max_thermal_kw=6.0, backup_heater_kw=3.0)
        device = HeatPumpDevice(config, building)

        device.step(context(outdoor_temp_c=5.0, indoor_temp_c=19.0))

        assert device.last_backup_kw == pytest.approx(3.0)


class TestAirConditionerDevice:
    def test_idle_below_cooling_limit(self) -> None:
        config = AirConditionerConfig(cooling_limit_temp_c=15.0)
        device = AirConditionerDevice(config, BuildingConfig())

        power = device.step(context(outdoor_temp_c=10.0, indoor_temp_c=27.0))

        assert device.state is DeviceState.IDLE
        assert power == pytest.approx(config.standby_kw)

    def test_cools_in_cooling_season(self) -> None:
        config = AirConditionerConfig(cooling_limit_temp_c=15.0)
        device = AirConditionerDevice(config, BuildingConfig())
        bus = ThermalBus()

        power = device.step(
            context(outdoor_temp_c=30.0, outdoor_running_mean_c=22.0, indoor_temp_c=27.0, bus=bus)
        )

        assert device.state is DeviceState.COOLING
        assert bus.hvac_thermal_kw < 0.0
        assert power == pytest.approx(-bus.hvac_thermal_kw / config.eer + config.standby_kw)

    def test_setpoint_respects_adaptive_comfort_band(self) -> None:
        """Nastawa nie moze siegac gornej granicy pasma - inaczej histereza wypchnelaby ja poza nie."""
        building = BuildingConfig()
        config = AirConditionerConfig(cooling_limit_temp_c=15.0, hysteresis_k=0.5)
        device = AirConditionerDevice(config, building)

        # Sezon przejsciowy: pasmo komfortu jest jeszcze bliskie wartosci zimowej.
        running_mean = 16.0
        comfort_max = building.comfort_max_at(running_mean)
        indoor = comfort_max - 0.1
        device.step(
            context(outdoor_temp_c=26.0, outdoor_running_mean_c=running_mean, indoor_temp_c=indoor)
        )

        assert device.state is DeviceState.COOLING


class TestDistrictHeatingDevice:
    @staticmethod
    def building() -> BuildingConfig:
        return BuildingConfig(
            thermal_capacity_kwh_per_k=6.5,
            heat_loss_kw_per_k=0.09,
            ventilation_kw_per_k=0.03,
            base_setpoint_c=21.5,
        )

    def test_holds_setpoint_without_electricity(self) -> None:
        building = self.building()
        device = DistrictHeatingDevice(DistrictHeatingConfig(enabled=True), building)
        bus = ThermalBus(internal_gain_kw=0.3)
        ctx = context(indoor_temp_c=21.49, outdoor_temp_c=-5.0, bus=bus)

        power = device.step(ctx)

        model = BuildingThermalModel(
            thermal_capacity_kwh_per_k=building.thermal_capacity_kwh_per_k,
            heat_loss_kw_per_k=building.heat_loss_kw_per_k,
            ventilation_kw_per_k=building.ventilation_kw_per_k,
        )
        after = model.predict(
            indoor_temp_c=21.49,
            outdoor_temp_c=-5.0,
            hvac_thermal_kw=bus.hvac_thermal_kw,
            solar_gain_kw=bus.solar_gain_kw,
            internal_gain_kw=bus.internal_gain_kw,
            hours=ctx.step_hours,
        )
        assert power == 0.0
        assert device.state is DeviceState.HEATING
        assert after == pytest.approx(building.base_setpoint_c)

    def test_gains_above_demand_do_not_cool(self) -> None:
        """Grzejnik moze tylko dogrzewac - nadwyzka zyskow slonecznych podnosi temperature."""
        device = DistrictHeatingDevice(DistrictHeatingConfig(enabled=True), self.building())
        bus = ThermalBus(solar_gain_kw=10.0)

        device.step(context(indoor_temp_c=21.5, outdoor_temp_c=10.0, bus=bus))

        assert bus.hvac_thermal_kw == 0.0
        assert device.state is DeviceState.IDLE

    def test_idle_outside_heating_season(self) -> None:
        device = DistrictHeatingDevice(
            DistrictHeatingConfig(enabled=True, heating_limit_temp_c=15.0), self.building()
        )
        bus = ThermalBus()

        device.step(
            context(indoor_temp_c=18.0, outdoor_temp_c=12.0, outdoor_running_mean_c=18.0, bus=bus)
        )

        assert bus.hvac_thermal_kw == 0.0
        assert device.detail()["heat_kwh"] == 0.0

    def test_heat_output_is_limited(self) -> None:
        config = DistrictHeatingConfig(enabled=True, max_thermal_kw=2.0)
        device = DistrictHeatingDevice(config, self.building())
        bus = ThermalBus()

        device.step(context(indoor_temp_c=15.0, outdoor_temp_c=-15.0, bus=bus))

        assert bus.hvac_thermal_kw == pytest.approx(2.0)

    def test_cannot_coexist_with_heat_pump(self) -> None:
        with pytest.raises(ValueError, match="ogrzewania miejskiego"):
            ScenarioConfig.model_validate(
                {
                    "id": "test",
                    "name": "test",
                    "devices": {
                        "heat_pump": {"enabled": True},
                        "district_heating": {"enabled": True},
                    },
                }
            )


class TestDHWTankDevice:
    def test_heats_after_hysteresis_drop(self) -> None:
        config = DHWTankConfig(setpoint_c=50.0, hysteresis_k=3.0, initial_temp_c=45.0)
        device = DHWTankDevice(config, HeatPumpConfig())

        power = device.step(context(outdoor_temp_c=0.0))

        assert device.state is DeviceState.HEATING
        assert power > 0.0

    def test_heat_pump_supply_gives_cop_above_one(self) -> None:
        device = DHWTankDevice(
            DHWTankConfig(initial_temp_c=45.0, heated_by_heat_pump=True), HeatPumpConfig()
        )

        electrical = device.step(context(outdoor_temp_c=5.0))

        assert device.last_cop > 1.0
        assert electrical == pytest.approx(device.config.heater_kw / device.last_cop)

    def test_resistive_heater_has_unit_efficiency(self) -> None:
        config = DHWTankConfig(initial_temp_c=45.0, heated_by_heat_pump=False)
        device = DHWTankDevice(config, HeatPumpConfig())

        electrical = device.step(context(outdoor_temp_c=5.0))

        assert device.last_cop == pytest.approx(1.0)
        assert electrical == pytest.approx(config.heater_kw)

    def test_draw_time_is_measured_for_comfort_ratio(self) -> None:
        device = DHWTankDevice(DHWTankConfig(), HeatPumpConfig())

        for offset in range(10):
            draw = 8.0 if offset < 6 else 0.0
            device.step(context(START + timedelta(minutes=offset), draw_l_per_min=draw))

        assert device.draw_minutes == pytest.approx(6.0)
        assert device.drawn_liters == pytest.approx(48.0)

    def test_cold_tank_marks_unmet_draw(self) -> None:
        config = DHWTankConfig(initial_temp_c=30.0, min_comfort_temp_c=42.0, heater_kw=0.0)
        device = DHWTankDevice(config, HeatPumpConfig())

        for offset in range(5):
            device.step(context(START + timedelta(minutes=offset), draw_l_per_min=8.0))

        assert device.unmet_draw_minutes == pytest.approx(5.0)
        assert device.minutes_below_comfort == pytest.approx(5.0)

    def test_standing_loss_warms_the_room(self) -> None:
        device = DHWTankDevice(DHWTankConfig(initial_temp_c=55.0), HeatPumpConfig())
        bus = ThermalBus()

        device.step(context(indoor_temp_c=20.0, bus=bus))

        assert bus.internal_gain_kw > 0.0


# ----------------------------------------------------------------------
# Rolety, oswietlenie, obciazenie bytowe
# ----------------------------------------------------------------------
class TestEnvelopeDevices:
    def test_blinds_scale_solar_gain(self) -> None:
        building = BuildingConfig(window_area_m2=20.0, window_azimuth_deg=180.0)
        device = BlindsDevice(BlindsConfig(), building)
        ctx_open = context(ghi_w_m2=600.0, elevation_deg=35.0, bus=ThermalBus())
        open_gain = device.solar_gain_kw(ctx_open)

        device.apply(Command(device.id, Actions.SET_POSITION, {"position": 0.25}))
        closed_gain = device.solar_gain_kw(ctx_open)

        assert open_gain > 0.0
        assert closed_gain == pytest.approx(open_gain * 0.25)

    def test_blinds_report_motor_energy_once_per_move(self) -> None:
        config = BlindsConfig(motor_wh_per_move=6.0)
        device = BlindsDevice(config, BuildingConfig())

        device.apply(Command(device.id, Actions.SET_POSITION, {"position": 0.0}))
        moving = device.step(context())
        idle = device.step(context(START + timedelta(minutes=1)))

        assert moving == pytest.approx(6.0 / 1000.0 * 60.0)
        assert idle == 0.0
        assert device.moves == 1

    def test_blinds_ignore_negligible_move(self) -> None:
        device = BlindsDevice(BlindsConfig(), BuildingConfig())

        device.apply(Command(device.id, Actions.SET_POSITION, {"position": 1.0}))

        assert device.moves == 0

    def test_lighting_follows_occupancy_and_daylight(self) -> None:
        config = LightingConfig(rated_kw=0.3, daylight_threshold_w_m2=140.0, standby_kw=0.01)
        device = LightingDevice(config)

        dark_evening = device.step(context(ghi_w_m2=0.0))
        bright_noon = device.step(context(ghi_w_m2=500.0))
        empty_house = device.step(context(ghi_w_m2=0.0, occupants_home=0))
        night = device.step(context(ghi_w_m2=0.0, awake=False))

        assert dark_evening == pytest.approx(0.31)
        assert bright_noon == pytest.approx(0.01)
        assert empty_house == pytest.approx(0.01)
        assert night == pytest.approx(0.01)

    def test_base_load_adds_cooking_power(self) -> None:
        config = BaseLoadConfig(
            always_on_kw=0.1,
            fridge_kw=0.0,
            awake_activity_kw=0.2,
            cooking_kw=1.5,
            internal_gain_ratio=1.0,
        )
        device = BaseLoadDevice(config)
        bus = ThermalBus()

        idle = device.step(context(bus=bus))
        cooking = device.step(context(cooking=True, bus=ThermalBus()))

        assert idle == pytest.approx(0.3)
        assert cooking == pytest.approx(1.8)
        assert bus.internal_gain_kw == pytest.approx(0.3)


# ----------------------------------------------------------------------
# Wytwarzanie i magazynowanie
# ----------------------------------------------------------------------
class TestGenerationDevices:
    def test_pv_reports_negative_power(self) -> None:
        device = PVSystemDevice(PVConfig(enabled=True, peak_kw=6.0, performance_ratio=0.8))

        power = device.step(context(ghi_w_m2=800.0, elevation_deg=45.0))

        assert power < 0.0
        assert device.state is DeviceState.GENERATING
        assert device.produced_kwh > 0.0

    def test_pv_is_idle_at_night(self) -> None:
        device = PVSystemDevice(PVConfig(enabled=True))

        power = device.step(context(ghi_w_m2=0.0, elevation_deg=-10.0))

        assert power == 0.0
        assert device.state is DeviceState.IDLE

    def test_battery_absorbs_surplus_in_self_consumption(self) -> None:
        device = BatteryDevice(BatteryConfig(enabled=True, initial_soc_ratio=0.5))

        power = device.step(context(net_load_kw=-2.0))

        assert power == pytest.approx(2.0)
        assert device.state is DeviceState.CHARGING

    def test_battery_covers_deficit_in_self_consumption(self) -> None:
        device = BatteryDevice(BatteryConfig(enabled=True, initial_soc_ratio=0.8))

        power = device.step(context(net_load_kw=2.0))

        assert power == pytest.approx(-2.0)
        assert device.state is DeviceState.DISCHARGING

    def test_arbitrage_charges_only_in_assigned_window(self) -> None:
        device = BatteryDevice(BatteryConfig(enabled=True, initial_soc_ratio=0.3))
        window = (START, START + timedelta(hours=2))
        device.apply(
            Command(
                device.id,
                Actions.SET_BATTERY_MODE,
                {"mode": BatteryMode.PRICE_ARBITRAGE.value, "charge_windows": [window]},
            )
        )

        inside = device.step(context(START, net_load_kw=1.0))
        outside = device.step(context(START + timedelta(hours=3), net_load_kw=1.0))

        assert inside > 0.0
        assert outside == 0.0

    def test_arbitrage_charging_respects_the_grid_limit(self) -> None:
        config = BatteryConfig(enabled=True, initial_soc_ratio=0.3, max_charge_kw=6.0)
        device = BatteryDevice(config)
        window = (START, START + timedelta(hours=2))
        device.apply(
            Command(
                device.id,
                Actions.SET_BATTERY_MODE,
                {"mode": BatteryMode.PRICE_ARBITRAGE.value, "charge_windows": [window]},
            )
        )

        partial = device.step(context(START, net_load_kw=8.0, grid_limit_kw=11.0))
        blocked = device.step(context(START, net_load_kw=11.5, grid_limit_kw=11.0))

        assert partial == pytest.approx(3.0)
        assert blocked == 0.0

    def test_grid_charging_stops_at_planned_target(self) -> None:
        config = BatteryConfig(enabled=True, capacity_kwh=10.0, initial_soc_ratio=0.5)
        device = BatteryDevice(config)
        window = (START, START + timedelta(hours=1))
        device.apply(
            Command(
                device.id,
                Actions.SET_BATTERY_MODE,
                {
                    "mode": BatteryMode.PRICE_ARBITRAGE.value,
                    "charge_windows": [window],
                    "target_soc_kwh": 5.0,
                    "target_until": window[1],
                },
            )
        )

        power = device.step(context(START, net_load_kw=1.0))

        assert power == pytest.approx(0.0)
        assert device.soc_kwh == pytest.approx(5.0)

    def test_discharge_stops_at_planned_floor(self) -> None:
        config = BatteryConfig(enabled=True, capacity_kwh=10.0, initial_soc_ratio=0.5)
        device = BatteryDevice(config)
        window = (START, START + timedelta(hours=2))
        device.apply(
            Command(
                device.id,
                Actions.SET_BATTERY_MODE,
                {
                    "mode": BatteryMode.PRICE_ARBITRAGE.value,
                    "discharge_windows": [window],
                    "target_soc_kwh": 5.0,
                    "target_until": START + timedelta(hours=1),
                },
            )
        )

        held = device.step(context(START, net_load_kw=2.0))
        released = device.step(context(START + timedelta(hours=1), net_load_kw=2.0))

        assert held == pytest.approx(0.0)
        assert released == pytest.approx(-2.0)
        assert device.soc_kwh < 5.0

    def test_surplus_is_absorbed_even_when_holding(self) -> None:
        device = BatteryDevice(BatteryConfig(enabled=True, initial_soc_ratio=0.5))
        device.apply(
            Command(
                device.id,
                Actions.SET_BATTERY_MODE,
                {"mode": BatteryMode.PRICE_ARBITRAGE.value, "discharge_windows": []},
            )
        )

        power = device.step(context(START, net_load_kw=-2.0))

        assert power == pytest.approx(2.0)

    def test_discharge_respects_minimum_state_of_charge(self) -> None:
        config = BatteryConfig(enabled=True, capacity_kwh=10.0, initial_soc_ratio=0.1)
        device = BatteryDevice(config)

        power = device.step(context(net_load_kw=3.0))

        assert power == pytest.approx(0.0)
        assert device.soc_kwh == pytest.approx(device.min_soc_kwh)

    def test_unknown_mode_is_ignored(self) -> None:
        device = BatteryDevice(BatteryConfig(enabled=True))

        device.apply(Command(device.id, Actions.SET_BATTERY_MODE, {"mode": "nieznany"}))

        assert device.mode is BatteryMode.SELF_CONSUMPTION


# ----------------------------------------------------------------------
# Wlasciwosci wspolne
# ----------------------------------------------------------------------
class TestDeviceContract:
    def test_disabled_device_draws_nothing(self) -> None:
        device = ShiftableAppliance(washer_config(enabled=False))
        device.request_cycle(appliance_request(device.id))
        device.apply(Command(device.id, Actions.START))

        powers = run_minutes(device, 10)

        assert powers == [0.0] * 10
        assert device.state is DeviceState.OFF

    def test_reset_restores_initial_state(self) -> None:
        config = washer_config()
        device = ShiftableAppliance(config)
        device.request_cycle(appliance_request(device.id))
        device.apply(Command(device.id, Actions.START))
        run_minutes(device, config.duration_minutes)

        device.reset()

        assert device.completed_cycles == 0
        assert device.energy_kwh == 0.0
        assert device.state is DeviceState.IDLE

    def test_snapshot_exposes_presentation_fields(self) -> None:
        device = ShiftableAppliance(washer_config())
        device.request_cycle(appliance_request(device.id))
        device.apply(Command(device.id, Actions.START))
        device.step(context())

        snapshot = device.snapshot()

        assert snapshot.id == "washing_machine"
        assert snapshot.state is DeviceState.RUNNING
        assert snapshot.progress is not None
        assert snapshot.deadline == START + timedelta(hours=8)
        assert snapshot.detail["phase"] == "grzanie"

    def test_non_curtailable_device_ignores_load_management(self) -> None:
        device = ShiftableAppliance(washer_config())
        device.request_cycle(appliance_request(device.id))
        device.apply(Command(device.id, Actions.START))
        ctx = context()
        power = device.step(ctx)

        assert device.curtailable is False
        assert device.curtail(0.0, ctx) == pytest.approx(power)
