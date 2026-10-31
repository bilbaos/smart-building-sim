"""Przeliczenie danych z certyfikatow na konfiguracje urzadzen silnika symulacji.

Wielkosci, ktorych certyfikat nie podaje, sa tu stalymi modelu dla danej kategorii.
Kazda taka stala jest szacunkiem inzynierskim i w docs/modele.md ma oznaczenie [szac.].
"""

from __future__ import annotations

from dataclasses import dataclass

from app.catalog.models import (
    AirConditioner,
    Battery,
    DHWTank,
    Dishwasher,
    ElectricVehicle,
    HeatPump,
    LightSource,
    PVModule,
    Refrigerator,
    RobotVacuum,
    SmartPlugs,
    TumbleDryer,
    Wallbox,
    WashingMachine,
)
from app.simulation.scenario import (
    AirConditionerConfig,
    BatteryConfig,
    CapacityPoint,
    ChargerConfig,
    DHWTankConfig,
    HeatPumpConfig,
    LightingConfig,
    PhaseConfig,
    PVConfig,
    ShiftableApplianceConfig,
)
from app.simulation.thermal.heat_pump import KELVIN_OFFSET, MIN_TEMPERATURE_LIFT_K

HOURS_PER_YEAR = 8760.0
GRID_VOLTAGE_V = 230.0


@dataclass(frozen=True)
class Placement:
    """Pokoj, ikona i udzial ciepla oddawanego do pomieszczenia [szac.]."""

    room: str
    icon: str
    internal_gain_ratio: float


PLACEMENTS: dict[str, Placement] = {
    "washing_machine": Placement("lazienka", "washing-machine", 0.7),
    "dryer": Placement("lazienka", "tumble-dryer", 0.85),
    "dishwasher": Placement("kuchnia", "dishwasher", 0.75),
    "roomba": Placement("salon", "robot-vacuum", 0.9),
    "ev_charger": Placement("garaz", "ev-charger", 0.0),
    "smart_plugs": Placement("dom", "smart-plug", 0.1),
}

# Pompa ciepla [szac.]: temperatura zasilania ogrzewania podlogowego (punkty EN 14511
# sa podawane przy W35), granica sezonu grzewczego i granice COP obejmujace z zapasem
# wszystkie punkty kart.
HEAT_PUMP_SUPPLY_TEMP_C = 35.0
HEAT_PUMP_HEATING_LIMIT_C = 17.0
HEAT_PUMP_COP_MIN = 1.0
HEAT_PUMP_COP_MAX = 8.0

# Straty postojowe S z karty 812/2013 sa mierzone przy roznicy temperatur 45 K.
DHW_LOSS_REFERENCE_K = 45.0
DHW_MIN_COMFORT_C = 42.0
DHW_HEAT_PUMP_SUPPLY_C = 60.0


@dataclass(frozen=True)
class DHWSetpoints:
    """Nastawy zasobnika CWU [szac.] zalezne od zrodla ciepla."""

    setpoint_c: float
    max_c: float
    boost_c: float
    setback_c: float


# Przy 50 C wieczorny szczyt rozbioru obnizal wyplyw ponizej 42 C - stad 55 C dla pompy.
# Grzalka nie traci na sprawnosci przy wyzszej temperaturze, wiec trzyma 60 C.
DHW_SETPOINTS: dict[str, DHWSetpoints] = {
    "heat_pump": DHWSetpoints(setpoint_c=55.0, max_c=62.0, boost_c=60.0, setback_c=50.0),
    "electric": DHWSetpoints(setpoint_c=60.0, max_c=70.0, boost_c=65.0, setback_c=55.0),
}

# Granica sezonu chlodniczego liczona po sredniej biezacej temperaturze zewnetrznej [szac.].
AIR_CONDITIONER_COOLING_LIMIT_C = 15.0

PV_PERFORMANCE_RATIO = 0.80
BATTERY_INITIAL_SOC = 0.30

EV_CHARGE_EFFICIENCY = 0.92
EV_INITIAL_SOC = 0.45
# Auto laduje sie w dni robocze z prawdopodobienstwem 0,85; generator zgloszen mnozy
# energie sesji przez U(0,75; 1,15), czyli srednio przez 0,95.
EV_SESSION_WEEKDAYS = (0, 1, 2, 3, 4)
EV_SESSION_PROBABILITY = 0.85
CHARGE_ENERGY_MEAN_FACTOR = 0.95

ROBOT_CHARGER_EFFICIENCY = 0.85
PLUGS_CHARGER_EFFICIENCY = 0.88
PLUGS_INITIAL_SOC = 0.3


def appliance_cycle_energy_kwh(device: WashingMachine | TumbleDryer | Dishwasher) -> float:
    return device.energy_per_100_cycles_kwh / 100.0


def to_shiftable_config(
    device: WashingMachine | TumbleDryer | Dishwasher,
    *,
    device_id: str,
    depends_on: str | None = None,
) -> ShiftableApplianceConfig:
    """AGD z etykiety: jedna faza o stalej mocy, energia i czas jak w programie eco."""
    placement = PLACEMENTS[device_id]
    minutes = device.program_duration_min
    power_kw = appliance_cycle_energy_kwh(device) / (minutes / 60.0)
    return ShiftableApplianceConfig(
        id=device_id,
        name=device.name,
        room=placement.room,
        icon=placement.icon,
        phases=[PhaseConfig(name="program eco", minutes=minutes, power_kw=power_kw)],
        depends_on=depends_on,
        internal_gain_ratio=placement.internal_gain_ratio,
        standby_kw=device.standby_w / 1000.0,
        delay_start_kw=device.delay_start_w / 1000.0,
    )


def to_robot_config(robot: RobotVacuum, *, cleaning_minutes: int) -> ShiftableApplianceConfig:
    """Robot sprzata na akumulatorze, a z sieci pobiera tylko stacja przy ladowaniu.

    Krotsze sprzatanie zuzywa proporcjonalnie mniej energii i skraca ladowanie.
    """
    placement = PLACEMENTS["roomba"]
    minutes = min(cleaning_minutes, robot.cleaning_min)
    share = minutes / robot.cleaning_min
    charging_minutes = max(1, round(robot.charging_min * share))
    charge_kwh = robot.battery_wh / 1000.0 * share / ROBOT_CHARGER_EFFICIENCY
    standby_kw = robot.standby_w / 1000.0
    return ShiftableApplianceConfig(
        id="roomba",
        name=robot.name,
        room=placement.room,
        icon=placement.icon,
        phases=[
            PhaseConfig(
                name="sprzatanie (zasilanie z akumulatora)", minutes=minutes, power_kw=standby_kw
            ),
            PhaseConfig(
                name="ladowanie akumulatora w stacji",
                minutes=charging_minutes,
                power_kw=charge_kwh / (charging_minutes / 60.0),
            ),
        ],
        prefer_absent=True,
        internal_gain_ratio=placement.internal_gain_ratio,
        standby_kw=standby_kw,
    )


def wallbox_min_power_kw(wallbox: Wallbox) -> float:
    """Najmniejsza moc ladowania przy pradzie minimalnym (IEC 61851-1)."""
    return wallbox.phases * GRID_VOLTAGE_V * wallbox.min_current_a / 1000.0


def to_ev_charger_config(wallbox: Wallbox, vehicle: ElectricVehicle) -> ChargerConfig:
    placement = PLACEMENTS["ev_charger"]
    max_power_kw = min(wallbox.max_power_kw, vehicle.max_ac_charge_kw)
    return ChargerConfig(
        id="ev_charger",
        name=f"{wallbox.name} ({vehicle.name})",
        room=placement.room,
        icon=placement.icon,
        capacity_kwh=vehicle.battery_net_kwh,
        max_power_kw=max_power_kw,
        min_power_kw=min(wallbox_min_power_kw(wallbox), max_power_kw),
        efficiency=EV_CHARGE_EFFICIENCY,
        initial_soc_ratio=EV_INITIAL_SOC,
        internal_gain_ratio=placement.internal_gain_ratio,
    )


def ev_session_energy_kwh(vehicle: ElectricVehicle, daily_km: float) -> float:
    """Nominalna energia sesji: tygodniowe zuzycie rozlozone na oczekiwana liczbe sesji."""
    weekly_kwh = daily_km * 7.0 * vehicle.consumption_kwh_per_100km / 100.0
    sessions = len(EV_SESSION_WEEKDAYS) * EV_SESSION_PROBABILITY
    energy = weekly_kwh / sessions / CHARGE_ENERGY_MEAN_FACTOR
    return min(energy, vehicle.battery_net_kwh * (1.0 - EV_INITIAL_SOC))


def to_plugs_config(plugs: SmartPlugs) -> ChargerConfig:
    placement = PLACEMENTS["smart_plugs"]
    return ChargerConfig(
        id="smart_plugs",
        name=plugs.name,
        room=placement.room,
        icon=placement.icon,
        capacity_kwh=plugs.battery_wh / 1000.0,
        max_power_kw=plugs.charger_power_w / 1000.0,
        efficiency=PLUGS_CHARGER_EFFICIENCY,
        initial_soc_ratio=PLUGS_INITIAL_SOC,
        internal_gain_ratio=placement.internal_gain_ratio,
    )


def heat_pump_capacity_points(heat_pump: HeatPump) -> list[tuple[float, float]]:
    """Punkty (temperatura zewnetrzna, moc) od najcieplejszego.

    Brak mocy w punkcie oznacza moc z najblizszego cieplejszego punktu.
    """
    a7 = heat_pump.heating_kw_a7
    a2 = heat_pump.heating_kw_a2 or a7
    am7 = heat_pump.heating_kw_am7 or a2
    points = [(7.0, a7), (2.0, a2), (-7.0, am7)]
    if heat_pump.heating_kw_am15 is not None:
        points.append((-15.0, heat_pump.heating_kw_am15))
    return points


def heat_pump_cop_points(heat_pump: HeatPump) -> list[tuple[float, float]]:
    points = [(7.0, heat_pump.cop_a7), (2.0, heat_pump.cop_a2), (-7.0, heat_pump.cop_am7)]
    if heat_pump.cop_am15 is not None:
        points.append((-15.0, heat_pump.cop_am15))
    return points


def carnot_cop(outdoor_temp_c: float, supply_temp_c: float) -> float:
    """COP obiegu Carnota liczony tak samo jak w modelu pompy w silniku."""
    lift = max(supply_temp_c - outdoor_temp_c, MIN_TEMPERATURE_LIFT_K)
    return (supply_temp_c + KELVIN_OFFSET) / lift


def fit_carnot_efficiency(
    cop_points: list[tuple[float, float]], supply_temp_c: float = HEAT_PUMP_SUPPLY_TEMP_C
) -> float:
    """Najmniejsze kwadraty dla COP = eta * COP_C: eta = sum(COP * COP_C) / sum(COP_C^2)."""
    ideal = [carnot_cop(outdoor, supply_temp_c) for outdoor, _ in cop_points]
    numerator = sum(cop * cop_c for (_, cop), cop_c in zip(cop_points, ideal, strict=True))
    denominator = sum(cop_c * cop_c for cop_c in ideal)
    return numerator / denominator


def to_heat_pump_config(heat_pump: HeatPump) -> HeatPumpConfig:
    return HeatPumpConfig(
        enabled=True,
        name=heat_pump.name,
        max_thermal_kw=heat_pump.heating_kw_a7,
        capacity_curve=[
            CapacityPoint(outdoor_temp_c=outdoor, max_thermal_kw=kw)
            for outdoor, kw in heat_pump_capacity_points(heat_pump)
        ],
        min_thermal_kw=heat_pump.min_heating_kw,
        supply_temp_c=HEAT_PUMP_SUPPLY_TEMP_C,
        carnot_efficiency=fit_carnot_efficiency(heat_pump_cop_points(heat_pump)),
        cop_min=HEAT_PUMP_COP_MIN,
        cop_max=HEAT_PUMP_COP_MAX,
        standby_kw=heat_pump.standby_w / 1000.0,
        backup_heater_kw=heat_pump.backup_heater_kw,
        heating_limit_temp_c=HEAT_PUMP_HEATING_LIMIT_C,
    )


def dhw_loss_w_per_k(standing_loss_w: float) -> float:
    return standing_loss_w / DHW_LOSS_REFERENCE_K


def to_dhw_config(tank: DHWTank) -> DHWTankConfig:
    setpoints = DHW_SETPOINTS[tank.heating]
    return DHWTankConfig(
        enabled=True,
        name=tank.name,
        volume_l=tank.volume_l,
        initial_temp_c=setpoints.setpoint_c,
        setpoint_c=setpoints.setpoint_c,
        min_comfort_temp_c=DHW_MIN_COMFORT_C,
        max_temp_c=setpoints.max_c,
        boost_temp_c=setpoints.boost_c,
        setback_temp_c=setpoints.setback_c,
        heater_kw=tank.heater_kw,
        heated_by_heat_pump=tank.heating == "heat_pump",
        heat_pump_supply_temp_c=DHW_HEAT_PUMP_SUPPLY_C,
        standing_loss_w_per_k=dhw_loss_w_per_k(tank.standing_loss_w),
    )


def to_air_conditioner_config(unit: AirConditioner) -> AirConditionerConfig:
    """EPREL nie podaje EER w punkcie znamionowym, wiec sprawnoscia jest SEER."""
    return AirConditionerConfig(
        enabled=True,
        name=unit.name,
        max_cooling_kw=unit.pdesign_c_kw,
        eer=unit.seer,
        standby_kw=unit.standby_w / 1000.0,
        cooling_limit_temp_c=AIR_CONDITIONER_COOLING_LIMIT_C,
    )


def to_lighting_config(source: LightSource, count: int) -> LightingConfig:
    return LightingConfig(
        enabled=True,
        name=f"Oswietlenie: {count} x {source.name}",
        rated_kw=count * source.power_w / 1000.0,
        standby_kw=count * source.standby_w / 1000.0,
    )


def fridge_average_kw(fridge: Refrigerator) -> float:
    """Stala srednia moc z rocznego zuzycia - etykieta nie opisuje cyklu sprezarki."""
    return fridge.annual_energy_kwh / HOURS_PER_YEAR


def to_pv_config(module: PVModule, count: int, tilt_deg: float, azimuth_deg: float) -> PVConfig:
    return PVConfig(
        enabled=True,
        name=f"Instalacja PV: {count} x {module.name}",
        peak_kw=count * module.power_wp / 1000.0,
        tilt_deg=tilt_deg,
        azimuth_deg=azimuth_deg,
        performance_ratio=PV_PERFORMANCE_RATIO,
    )


def to_battery_config(battery: Battery) -> BatteryConfig:
    return BatteryConfig(
        enabled=True,
        name=battery.name,
        capacity_kwh=battery.usable_capacity_kwh,
        max_charge_kw=battery.max_charge_kw,
        max_discharge_kw=battery.max_discharge_kw,
        round_trip_efficiency=battery.round_trip_efficiency_pct / 100.0,
        min_soc_ratio=battery.min_soc_pct / 100.0,
        initial_soc_ratio=BATTERY_INITIAL_SOC,
    )
