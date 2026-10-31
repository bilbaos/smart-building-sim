"""Kreator budynku: z opisu (typ, metraz, standard, domownicy, urzadzenia) do scenariusza.

Silnik symulacji dostaje zwykly ``ScenarioConfig``. Opis budynku zawiera tylko to, co
uzytkownik zna: wielkosci cieplne wynikaja z metrazu i standardu izolacji, obciazenie
bytowe i harmonogram zgloszen z liczby domownikow, a parametry urzadzen z katalogu.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, TypeVar

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.catalog import converters
from app.catalog.catalog import DeviceCatalog
from app.catalog.errors import BuildingCompositionError, CatalogNotFoundError
from app.catalog.models import (
    ID_PATTERN,
    AirConditioner,
    Battery,
    CatalogDevice,
    DeviceCategory,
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
    ApplianceRequestRule,
    BaseLoadConfig,
    BatteryConfig,
    BlindsConfig,
    BuildingConfig,
    ChargerConfig,
    ChargeRequestRule,
    DevicesConfig,
    DistrictHeatingConfig,
    GridConfig,
    HeatPumpConfig,
    HouseholdConfig,
    LightingConfig,
    PVConfig,
    RequestPlanConfig,
    ScenarioConfig,
    ShiftableApplianceConfig,
)


class BuildingKind(StrEnum):
    HOUSE = "house"
    APARTMENT = "apartment"


class InsulationStandard(StrEnum):
    OLD = "old"
    MEDIUM = "medium"
    NEW = "new"


class BuildingSettings(BaseModel):
    """Ustawienia urzadzen; brak wartosci oznacza domyslna dla typu budynku i domownikow."""

    model_config = ConfigDict(extra="forbid")

    washing_runs_per_week: float | None = Field(default=None, ge=0.0, le=21.0)
    dishwasher_runs_per_week: float | None = Field(default=None, ge=0.0, le=21.0)
    vacuum_runs_per_week: float | None = Field(default=None, ge=0.0, le=21.0)
    lighting_sources: int | None = Field(default=None, ge=1, le=200)
    pv_modules: int | None = Field(default=None, ge=1, le=100)
    pv_tilt_deg: float = Field(default=35.0, ge=0.0, le=90.0)
    pv_azimuth_deg: float = Field(default=180.0, ge=0.0, lt=360.0)
    # Sredni dzienny przebieg samochodu osobowego wg GUS.
    ev_daily_km: float = Field(default=37.0, ge=0.0, le=500.0)


class BuildingFields(BaseModel):
    """Opis budynku podawany w kreatorze; urzadzenia wskazuja id w katalogu."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    kind: BuildingKind
    floor_area_m2: float = Field(ge=20.0, le=1000.0)
    insulation: InsulationStandard = InsulationStandard.MEDIUM
    residents: int = Field(ge=1, le=10)
    grid_limit_kw: float | None = Field(default=None, gt=0.0, le=100.0)
    # Jedno urzadzenie kazdej kategorii.
    devices: dict[DeviceCategory, str] = Field(default_factory=dict)
    settings: BuildingSettings = Field(default_factory=BuildingSettings)


class BuildingSpec(BuildingFields):
    """Opis budynku z id - postac zapisywana w plikach i w bazie."""

    id: str = Field(pattern=ID_PATTERN)


@dataclass(frozen=True)
class ThermalCoefficients:
    """Wielkosci cieplne na m2 powierzchni dla standardu sredniego."""

    heat_loss_kw_per_m2k: float
    ventilation_kw_per_m2k: float
    capacity_kwh_per_m2k: float
    window_ratio: float

    @classmethod
    def from_reference(
        cls,
        area_m2: float,
        ua_kw: float,
        ventilation_kw: float,
        capacity_kwh: float,
        window_m2: float,
    ) -> ThermalCoefficients:
        return cls(
            ua_kw / area_m2, ventilation_kw / area_m2, capacity_kwh / area_m2, window_m2 / area_m2
        )


@dataclass(frozen=True)
class KindProfile:
    """Stale typu budynku [szac.]: nastawy, rytm dnia domownikow i okna zgloszen."""

    thermal: ThermalCoefficients
    building: dict[str, float]
    household: dict[str, float]
    grid_limit_kw: float
    lighting_sources: int
    vacuum_runs_per_week: float
    washing_window: tuple[float, float, float]
    dishwasher_window: tuple[float, float, float]
    vacuum_window: tuple[float, float, float]
    plugs_plug_in_hour: float
    plugs_deadline_hour: float
    blinds_name: str


# Standard sredni odtwarza budynki referencyjne: dom 140 m2 (UA 0,22 kW/K, wentylacja
# 0,05 kW/K, pojemnosc 12 kWh/K, okna 22 m2) i mieszkanie 62 m2 (0,09 / 0,03 / 6,5 / 9).
# Okna zgloszen: (najwczesniejsza godzina, najpozniejsza godzina, termin w godzinach).
PROFILES: dict[BuildingKind, KindProfile] = {
    BuildingKind.HOUSE: KindProfile(
        thermal=ThermalCoefficients.from_reference(140.0, 0.22, 0.05, 12.0, 22.0),
        building={
            "window_azimuth_deg": 180.0,
            "window_g_value": 0.6,
            "initial_indoor_temp_c": 21.0,
            "comfort_min_c": 20.0,
            "comfort_max_c": 24.0,
            "base_setpoint_c": 21.5,
            "preheat_setpoint_c": 23.0,
            "setback_setpoint_c": 20.8,
            "cooling_setpoint_c": 25.0,
            "precool_setpoint_c": 23.0,
        },
        household={
            "wake_hour": 6.5,
            "sleep_hour": 22.5,
            "workday_leave_hour": 7.5,
            "workday_return_hour": 16.5,
            "weekend_outing_probability": 0.5,
        },
        grid_limit_kw=11.0,
        lighting_sources=25,
        vacuum_runs_per_week=3.0,
        washing_window=(17.0, 21.0, 13.0),
        dishwasher_window=(19.0, 22.0, 11.0),
        vacuum_window=(7.0, 9.0, 12.0),
        plugs_plug_in_hour=20.0,
        plugs_deadline_hour=7.0,
        blinds_name="Rolety zewnetrzne",
    ),
    BuildingKind.APARTMENT: KindProfile(
        thermal=ThermalCoefficients.from_reference(62.0, 0.09, 0.03, 6.5, 9.0),
        building={
            "window_azimuth_deg": 200.0,
            "window_g_value": 0.62,
            "initial_indoor_temp_c": 21.5,
            "comfort_min_c": 20.0,
            "comfort_max_c": 24.5,
            "base_setpoint_c": 21.5,
            "preheat_setpoint_c": 23.0,
            "setback_setpoint_c": 20.5,
            "cooling_setpoint_c": 25.5,
            "precool_setpoint_c": 23.5,
        },
        household={
            "wake_hour": 7.0,
            "sleep_hour": 23.0,
            "workday_leave_hour": 8.0,
            "workday_return_hour": 17.0,
            "weekend_outing_probability": 0.65,
        },
        grid_limit_kw=7.0,
        lighting_sources=15,
        vacuum_runs_per_week=2.0,
        washing_window=(18.0, 21.5, 12.0),
        dishwasher_window=(19.5, 22.5, 10.0),
        vacuum_window=(8.0, 10.0, 10.0),
        plugs_plug_in_hour=21.0,
        plugs_deadline_hour=7.5,
        blinds_name="Rolety",
    ),
}

# Mnozniki UA i wentylacji wzgledem standardu sredniego [szac.]: stary budynek bez
# docieplenia i z nieszczelna stolarka, nowy z lepsza izolacja i szczelna powloka.
INSULATION_FACTORS: dict[InsulationStandard, tuple[float, float]] = {
    InsulationStandard.OLD: (1.35, 1.25),
    InsulationStandard.MEDIUM: (1.0, 1.0),
    InsulationStandard.NEW: (0.72, 0.85),
}

HOT_WATER_L_PER_PERSON = 53.0
# Obciazenie bytowe [szac.]: tlo (router, RTV w czuwaniu), aktywnosc domownikow i
# gotowanie rosna z liczba osob. Wzory odtwarzaja dom (3 osoby) i mieszkanie (2 osoby).
ALWAYS_ON_BASE_KW = 0.0525
ALWAYS_ON_PER_PERSON_KW = 0.015
AWAKE_BASE_KW = 0.10
AWAKE_PER_PERSON_KW = 0.04
COOKING_BASE_KW = 1.0
COOKING_PER_PERSON_KW = 0.2

# Czas sprzatania rosnie z metrazem az do czasu pracy na akumulatorze [szac.].
VACUUM_MINUTES_PER_M2 = 45.0 / 62.0
DRYER_DEADLINE_HOURS = 15.0
# Gniazdka doladowuja wieczorem polowe pojemnosci akumulatorow [szac.].
PLUGS_SESSION_SHARE = 0.5
PLUGS_JITTER_MINUTES = 60
PLUGS_PROBABILITY = 0.9
EV_PLUG_IN_HOUR = 17.5
EV_DEADLINE_HOUR = 7.0
EV_JITTER_MINUTES = 45

# Moc grzejnikow mieszkania: obciazenie projektowe przy -18 C (Wroclaw, PN-EN 12831)
# z zapasem [szac.].
DESIGN_OUTDOOR_TEMP_C = -18.0
RADIATOR_MARGIN = 1.7

REQUIRED_CATEGORIES: dict[BuildingKind, tuple[DeviceCategory, ...]] = {
    BuildingKind.HOUSE: (DeviceCategory.HEAT_PUMP, DeviceCategory.DHW_TANK),
    BuildingKind.APARTMENT: (DeviceCategory.DHW_TANK,),
}
FORBIDDEN_CATEGORIES: dict[BuildingKind, tuple[DeviceCategory, ...]] = {
    BuildingKind.HOUSE: (),
    BuildingKind.APARTMENT: (
        DeviceCategory.HEAT_PUMP,
        DeviceCategory.PV_MODULE,
        DeviceCategory.BATTERY,
    ),
}

KIND_LABELS = {BuildingKind.HOUSE: "dom", BuildingKind.APARTMENT: "mieszkanie"}

DeviceT = TypeVar("DeviceT")


class _Selection:
    """Urzadzenia wybrane w opisie budynku, sprawdzone wzgledem katalogu."""

    def __init__(self, spec: BuildingSpec, catalog: DeviceCatalog) -> None:
        self._devices: dict[DeviceCategory, CatalogDevice] = {}
        for category, device_id in spec.devices.items():
            try:
                device = catalog.get(device_id)
            except CatalogNotFoundError as exc:
                raise BuildingCompositionError(str(exc)) from None
            if device.category != category:
                raise BuildingCompositionError(
                    f"Urzadzenie {device_id!r} nalezy do kategorii {device.category!r}, "
                    f"a nie {category.value!r}"
                )
            self._devices[category] = device

    def has(self, category: DeviceCategory) -> bool:
        return category in self._devices

    def get(self, category: DeviceCategory, kind: type[DeviceT]) -> DeviceT | None:
        device = self._devices.get(category)
        return device if isinstance(device, kind) else None

    def require(self, category: DeviceCategory, kind: type[DeviceT]) -> DeviceT:
        device = self.get(category, kind)
        if device is None:
            raise BuildingCompositionError(f"Brak wymaganego urzadzenia: {category.value}")
        return device


def _validate_selection(spec: BuildingSpec, selection: _Selection) -> None:
    kind_label = KIND_LABELS[spec.kind]
    for category in REQUIRED_CATEGORIES[spec.kind]:
        if not selection.has(category):
            raise BuildingCompositionError(
                f"Budynek typu {kind_label} wymaga urzadzenia kategorii {category.value!r}"
            )
    for category in FORBIDDEN_CATEGORIES[spec.kind]:
        if selection.has(category):
            raise BuildingCompositionError(
                f"Budynek typu {kind_label} nie moze miec urzadzenia kategorii {category.value!r}"
            )

    tank = selection.get(DeviceCategory.DHW_TANK, DHWTank)
    expected_heating = "heat_pump" if spec.kind is BuildingKind.HOUSE else "electric"
    if tank is not None and tank.heating != expected_heating:
        raise BuildingCompositionError(
            "Dom wymaga zasobnika CWU grzanego pompa ciepla"
            if spec.kind is BuildingKind.HOUSE
            else "Mieszkanie wymaga elektrycznego podgrzewacza CWU"
        )
    if selection.has(DeviceCategory.BATTERY) and not selection.has(DeviceCategory.PV_MODULE):
        raise BuildingCompositionError("Magazyn energii wymaga instalacji PV")
    if selection.has(DeviceCategory.PV_MODULE) and spec.settings.pv_modules is None:
        raise BuildingCompositionError("Instalacja PV wymaga podania liczby modulow")
    if selection.has(DeviceCategory.WALLBOX) != selection.has(DeviceCategory.ELECTRIC_VEHICLE):
        raise BuildingCompositionError("Wallbox i samochod elektryczny wybiera sie razem")
    if selection.has(DeviceCategory.TUMBLE_DRYER) and not selection.has(
        DeviceCategory.WASHING_MACHINE
    ):
        raise BuildingCompositionError("Suszarka pracuje po pralce - wybierz tez pralke")


def _building_config(spec: BuildingSpec, profile: KindProfile) -> BuildingConfig:
    ua_factor, ventilation_factor = INSULATION_FACTORS[spec.insulation]
    area = spec.floor_area_m2
    thermal = profile.thermal
    return BuildingConfig(
        floor_area_m2=area,
        thermal_capacity_kwh_per_k=thermal.capacity_kwh_per_m2k * area,
        heat_loss_kw_per_k=thermal.heat_loss_kw_per_m2k * area * ua_factor,
        ventilation_kw_per_k=thermal.ventilation_kw_per_m2k * area * ventilation_factor,
        window_area_m2=thermal.window_ratio * area,
        **profile.building,
    )


def _household_config(spec: BuildingSpec, profile: KindProfile) -> HouseholdConfig:
    return HouseholdConfig(
        residents=spec.residents,
        daily_hot_water_l=HOT_WATER_L_PER_PERSON * spec.residents,
        **profile.household,
    )


def _base_load_config(
    spec: BuildingSpec, fridge: Refrigerator | None, wallbox: Wallbox | None
) -> BaseLoadConfig:
    residents = spec.residents
    wallbox_standby_kw = wallbox.standby_w / 1000.0 if wallbox else 0.0
    return BaseLoadConfig(
        always_on_kw=ALWAYS_ON_BASE_KW + ALWAYS_ON_PER_PERSON_KW * residents + wallbox_standby_kw,
        fridge_kw=converters.fridge_average_kw(fridge) if fridge else 0.0,
        fridge_duty_cycle=1.0,
        fridge_period_minutes=60,
        awake_activity_kw=AWAKE_BASE_KW + AWAKE_PER_PERSON_KW * residents,
        cooking_kw=COOKING_BASE_KW + COOKING_PER_PERSON_KW * residents,
    )


def _district_heating_config(building: BuildingConfig) -> DistrictHeatingConfig:
    loss_kw_per_k = building.heat_loss_kw_per_k + building.ventilation_kw_per_k
    design_load_kw = loss_kw_per_k * (building.base_setpoint_c - DESIGN_OUTDOOR_TEMP_C)
    return DistrictHeatingConfig(
        enabled=True,
        name="Ogrzewanie miejskie (wezel cieplny)",
        max_thermal_kw=round(design_load_kw * RADIATOR_MARGIN, 1),
    )


def _appliance_rule(
    device_id: str, runs_per_week: float, window: tuple[float, float, float]
) -> ApplianceRequestRule:
    earliest, latest, deadline = window
    return ApplianceRequestRule(
        device_id=device_id,
        runs_per_week=runs_per_week,
        request_hour_min=earliest,
        request_hour_max=latest,
        deadline_hours=deadline,
    )


def compose_scenario(spec: BuildingSpec, catalog: DeviceCatalog) -> ScenarioConfig:
    """Sklada scenariusz z opisu budynku; bledy doboru zglasza jako BuildingCompositionError."""
    selection = _Selection(spec, catalog)
    _validate_selection(spec, selection)
    try:
        return _compose(spec, selection)
    except BuildingCompositionError:
        raise
    except (KeyError, ValueError) as exc:
        raise BuildingCompositionError(f"Nie mozna zlozyc budynku: {exc}") from exc


def _compose(spec: BuildingSpec, selection: _Selection) -> ScenarioConfig:
    profile = PROFILES[spec.kind]
    settings = spec.settings
    residents = spec.residents
    building = _building_config(spec, profile)

    shiftables: list[ShiftableApplianceConfig] = []
    chargers: list[ChargerConfig] = []
    appliance_rules: list[ApplianceRequestRule] = []
    charge_rules: list[ChargeRequestRule] = []

    washer = selection.get(DeviceCategory.WASHING_MACHINE, WashingMachine)
    if washer is not None:
        shiftables.append(converters.to_shiftable_config(washer, device_id="washing_machine"))
        runs = settings.washing_runs_per_week
        appliance_rules.append(
            _appliance_rule(
                "washing_machine",
                1.0 + residents if runs is None else runs,
                profile.washing_window,
            )
        )
    dryer = selection.get(DeviceCategory.TUMBLE_DRYER, TumbleDryer)
    if dryer is not None:
        shiftables.append(
            converters.to_shiftable_config(dryer, device_id="dryer", depends_on="washing_machine")
        )
        appliance_rules.append(
            ApplianceRequestRule(
                device_id="dryer",
                linked_to="washing_machine",
                deadline_hours=DRYER_DEADLINE_HOURS,
            )
        )
    dishwasher = selection.get(DeviceCategory.DISHWASHER, Dishwasher)
    if dishwasher is not None:
        shiftables.append(converters.to_shiftable_config(dishwasher, device_id="dishwasher"))
        runs = settings.dishwasher_runs_per_week
        appliance_rules.append(
            _appliance_rule(
                "dishwasher",
                2.0 + residents if runs is None else runs,
                profile.dishwasher_window,
            )
        )
    robot = selection.get(DeviceCategory.ROBOT_VACUUM, RobotVacuum)
    if robot is not None:
        cleaning_minutes = max(5, round(spec.floor_area_m2 * VACUUM_MINUTES_PER_M2))
        shiftables.append(converters.to_robot_config(robot, cleaning_minutes=cleaning_minutes))
        runs = settings.vacuum_runs_per_week
        appliance_rules.append(
            _appliance_rule(
                "roomba",
                profile.vacuum_runs_per_week if runs is None else runs,
                profile.vacuum_window,
            )
        )

    wallbox = selection.get(DeviceCategory.WALLBOX, Wallbox)
    vehicle = selection.get(DeviceCategory.ELECTRIC_VEHICLE, ElectricVehicle)
    if wallbox is not None and vehicle is not None:
        chargers.append(converters.to_ev_charger_config(wallbox, vehicle))
        charge_rules.append(
            ChargeRequestRule(
                device_id="ev_charger",
                plug_in_hour=EV_PLUG_IN_HOUR,
                deadline_hour=EV_DEADLINE_HOUR,
                deadline_next_day=True,
                energy_kwh=converters.ev_session_energy_kwh(vehicle, settings.ev_daily_km),
                jitter_minutes=EV_JITTER_MINUTES,
                weekdays=list(converters.EV_SESSION_WEEKDAYS),
                probability=converters.EV_SESSION_PROBABILITY,
            )
        )
    plugs = selection.get(DeviceCategory.SMART_PLUGS, SmartPlugs)
    if plugs is not None:
        plugs_config = converters.to_plugs_config(plugs)
        chargers.append(plugs_config)
        charge_rules.append(
            ChargeRequestRule(
                device_id="smart_plugs",
                plug_in_hour=profile.plugs_plug_in_hour,
                deadline_hour=profile.plugs_deadline_hour,
                deadline_next_day=True,
                energy_kwh=plugs_config.capacity_kwh * PLUGS_SESSION_SHARE,
                jitter_minutes=PLUGS_JITTER_MINUTES,
                probability=PLUGS_PROBABILITY,
            )
        )

    heat_pump = selection.get(DeviceCategory.HEAT_PUMP, HeatPump)
    air_conditioner = selection.get(DeviceCategory.AIR_CONDITIONER, AirConditioner)
    lighting = selection.get(DeviceCategory.LIGHTING, LightSource)
    module = selection.get(DeviceCategory.PV_MODULE, PVModule)
    battery = selection.get(DeviceCategory.BATTERY, Battery)

    devices = DevicesConfig(
        shiftables=shiftables,
        chargers=chargers,
        heat_pump=(
            converters.to_heat_pump_config(heat_pump)
            if heat_pump is not None
            else HeatPumpConfig(enabled=False)
        ),
        dhw=converters.to_dhw_config(selection.require(DeviceCategory.DHW_TANK, DHWTank)),
        air_conditioner=(
            converters.to_air_conditioner_config(air_conditioner)
            if air_conditioner is not None
            else AirConditionerConfig(enabled=False)
        ),
        district_heating=(
            _district_heating_config(building)
            if spec.kind is BuildingKind.APARTMENT
            else DistrictHeatingConfig(enabled=False)
        ),
        blinds=BlindsConfig(name=profile.blinds_name),
        lighting=(
            converters.to_lighting_config(
                lighting, settings.lighting_sources or profile.lighting_sources
            )
            if lighting is not None
            else LightingConfig(enabled=False)
        ),
        base_load=_base_load_config(
            spec, selection.get(DeviceCategory.REFRIGERATOR, Refrigerator), wallbox
        ),
        pv=(
            converters.to_pv_config(
                module, settings.pv_modules or 0, settings.pv_tilt_deg, settings.pv_azimuth_deg
            )
            if module is not None
            else PVConfig(enabled=False)
        ),
        battery=(
            converters.to_battery_config(battery)
            if battery is not None
            else BatteryConfig(enabled=False)
        ),
    )
    return ScenarioConfig(
        id=spec.id,
        name=spec.name,
        description=spec.description,
        building=building,
        household=_household_config(spec, profile),
        grid=GridConfig(
            connection_limit_kw=spec.grid_limit_kw or profile.grid_limit_kw,
            allow_export=spec.kind is BuildingKind.HOUSE,
        ),
        devices=devices,
        requests=RequestPlanConfig(appliances=appliance_rules, chargers=charge_rules),
    )


class PreviewParameter(BaseModel):
    group: str
    label: str
    value: float | str
    unit: str = ""


def describe_scenario(scenario: ScenarioConfig) -> list[PreviewParameter]:
    """Wyliczone parametry scenariusza w postaci listy do pokazania w kreatorze."""
    parameters: list[PreviewParameter] = []

    def add(group: str, label: str, value: float | str, unit: str = "", digits: int = 2) -> None:
        shown = round(value, digits) if isinstance(value, float) else value
        parameters.append(PreviewParameter(group=group, label=label, value=shown, unit=unit))

    building = scenario.building
    add("Budynek", "Powierzchnia", building.floor_area_m2, "m2", 1)
    add("Budynek", "Wspolczynnik strat UA", building.heat_loss_kw_per_k, "kW/K", 3)
    add("Budynek", "Straty wentylacyjne", building.ventilation_kw_per_k, "kW/K", 3)
    add("Budynek", "Pojemnosc cieplna", building.thermal_capacity_kwh_per_k, "kWh/K", 1)
    add("Budynek", "Powierzchnia okien", building.window_area_m2, "m2", 1)
    add("Budynek", "Moc przylacza", scenario.grid.connection_limit_kw, "kW", 1)

    household = scenario.household
    base_load = scenario.devices.base_load
    add("Domownicy", "Liczba osob", str(household.residents))
    add("Domownicy", "Ciepla woda", household.daily_hot_water_l, "l/dobe", 0)
    add("Domownicy", "Tlo (czuwanie)", base_load.always_on_kw * 1000.0, "W", 1)
    add("Domownicy", "Aktywnosc domownikow", base_load.awake_activity_kw, "kW")
    add("Domownicy", "Gotowanie", base_load.cooking_kw, "kW")
    if base_load.fridge_kw > 0:
        add("Domownicy", "Lodowka (moc srednia)", base_load.fridge_kw * 1000.0, "W", 1)

    devices = scenario.devices
    if devices.heat_pump.enabled:
        heat_pump = devices.heat_pump
        add("Ogrzewanie", heat_pump.name, "pompa ciepla")
        add("Ogrzewanie", "Moc grzewcza A7/W35", heat_pump.max_thermal_at(7.0), "kW", 1)
        add("Ogrzewanie", "Moc minimalna", heat_pump.min_thermal_kw, "kW", 1)
        add("Ogrzewanie", "Sprawnosc wzgledem Carnota", heat_pump.carnot_efficiency, "", 3)
        add("Ogrzewanie", "Grzalka dodatkowa", heat_pump.backup_heater_kw, "kW", 1)
    if devices.district_heating.enabled:
        add("Ogrzewanie", devices.district_heating.name, "siec cieplownicza")
        add("Ogrzewanie", "Moc grzejnikow", devices.district_heating.max_thermal_kw, "kW", 1)
    dhw = devices.dhw
    add("Ciepla woda", dhw.name, "pompa ciepla" if dhw.heated_by_heat_pump else "grzalka")
    add("Ciepla woda", "Pojemnosc", dhw.volume_l, "l", 0)
    add("Ciepla woda", "Straty postojowe", dhw.standing_loss_w_per_k, "W/K", 2)
    add("Ciepla woda", "Nastawa", dhw.setpoint_c, "C", 0)
    if devices.air_conditioner.enabled:
        unit = devices.air_conditioner
        add("Chlodzenie", unit.name, unit.max_cooling_kw, "kW", 1)

    runs = {
        rule.device_id: rule.runs_per_week
        for rule in scenario.requests.appliances
        if rule.linked_to is None
    }
    for appliance in devices.shiftables:
        add("Urzadzenia", f"{appliance.name} - energia cyklu", appliance.cycle_energy_kwh, "kWh", 3)
        add("Urzadzenia", f"{appliance.name} - czas cyklu", str(appliance.duration_minutes), "min")
        if appliance.id in runs:
            add("Urzadzenia", f"{appliance.name} - cykle w tygodniu", runs[appliance.id], "", 1)
    for charge_rule in scenario.requests.chargers:
        charger = scenario.charger(charge_rule.device_id)
        add("Urzadzenia", f"{charger.name} - moc ladowania", charger.max_power_kw, "kW")
        add("Urzadzenia", f"{charger.name} - energia sesji", charge_rule.energy_kwh, "kWh")
    if devices.lighting.enabled:
        add("Urzadzenia", devices.lighting.name, devices.lighting.rated_kw * 1000.0, "W", 0)

    if devices.pv.enabled:
        add("OZE i magazyn", "Moc instalacji PV", devices.pv.peak_kw, "kWp")
    if devices.battery.enabled:
        add("OZE i magazyn", "Pojemnosc magazynu", devices.battery.capacity_kwh, "kWh")
    return parameters


def load_building_spec(path: Path | str) -> BuildingSpec:
    raw: Any = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return BuildingSpec.model_validate(raw)


def load_building_specs(directory: Path | str) -> list[BuildingSpec]:
    folder = Path(directory)
    if not folder.is_dir():
        return []
    return [load_building_spec(path) for path in sorted(folder.glob("*.yaml"))]


def compose_all(
    specs: list[BuildingSpec],
    catalog: DeviceCatalog,
    on_error: Callable[[BuildingSpec, BuildingCompositionError], None] | None = None,
) -> dict[str, ScenarioConfig]:
    """Sklada wiele budynkow; bez ``on_error`` pierwszy blad przerywa skladanie."""
    scenarios: dict[str, ScenarioConfig] = {}
    for spec in specs:
        try:
            scenarios[spec.id] = compose_scenario(spec, catalog)
        except BuildingCompositionError as exc:
            if on_error is None:
                raise
            on_error(spec, exc)
    return scenarios
