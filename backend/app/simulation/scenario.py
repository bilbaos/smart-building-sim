"""Opis scenariusza: budynek, gospodarstwo domowe, urzadzenia i reguly zdarzen.

Scenariusz jest w pelni deklaratywny i wczytywany z pliku YAML, dzieki czemu
te same dane wejsciowe mozna podac obu przebiegom (bazowemu i zoptymalizowanemu).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator


class Location(BaseModel):
    name: str = "Wroclaw"
    latitude: float = 51.1079
    longitude: float = 17.0385
    # Strefa IANA - przesuniecie wzgledem UTC zmienia sie wraz z czasem letnim.
    timezone: str = "Europe/Warsaw"


class BuildingConfig(BaseModel):
    """Parametry modelu termicznego RC budynku."""

    floor_area_m2: float = 140.0
    # Pojemnosc cieplna calego budynku (kWh/K). 10-15 kWh/K to typowy dom murowany.
    thermal_capacity_kwh_per_k: float = 12.0
    # Wspolczynnik strat UA (kW/K). 0,22 kW/K odpowiada domowi o umiarkowanej izolacji.
    heat_loss_kw_per_k: float = 0.22
    # Powierzchnia przeszklen i ich azymut (0 = polnoc, 180 = poludnie).
    window_area_m2: float = 22.0
    window_azimuth_deg: float = 180.0
    window_g_value: float = 0.6
    ventilation_kw_per_k: float = 0.05

    initial_indoor_temp_c: float = 21.0
    comfort_min_c: float = 20.0
    comfort_max_c: float = 24.0
    # Gorna granica komfortu w sezonie chlodniczym. Pasmo komfortu rozszerza sie przy
    # wysokiej sredniej biezacej temperaturze zewnetrznej, zgodnie z modelem komfortu
    # adaptacyjnego (PN-EN 16798-1): przy upale akceptowana jest wyzsza temperatura
    # wewnetrzna, a wymuszanie 24 C przez klimatyzacje byloby nierealistyczne.
    comfort_max_summer_c: float = 26.0
    # Granice sredniej biezacej temperatury zewnetrznej, miedzy ktorymi pasmo komfortu
    # przechodzi liniowo z wartosci zimowej na letnia.
    adaptive_band_low_c: float = 15.0
    adaptive_band_high_c: float = 20.0
    base_setpoint_c: float = 21.5
    # Granice, w ktorych optymalizator moze przesuwac nastawe (zawsze wewnatrz pasa komfortu).
    preheat_setpoint_c: float = 23.0
    setback_setpoint_c: float = 20.3
    cooling_setpoint_c: float = 25.0
    precool_setpoint_c: float = 23.0

    @model_validator(mode="after")
    def _validate_comfort_band(self) -> BuildingConfig:
        if self.comfort_min_c >= self.comfort_max_c:
            raise ValueError("comfort_min_c musi byc mniejsze od comfort_max_c")
        if self.comfort_max_summer_c < self.comfort_max_c:
            raise ValueError("comfort_max_summer_c nie moze byc mniejsze od comfort_max_c")
        if self.adaptive_band_low_c >= self.adaptive_band_high_c:
            raise ValueError("adaptive_band_low_c musi byc mniejsze od adaptive_band_high_c")
        for name in ("base_setpoint_c", "preheat_setpoint_c", "setback_setpoint_c"):
            value = getattr(self, name)
            if not self.comfort_min_c <= value <= self.comfort_max_c:
                raise ValueError(f"{name}={value} wykracza poza pasmo komfortu")
        # Nastawy chlodzenia moga siegac gornej granicy pasma letniego, ale nie wyzej -
        # inaczej klimatyzacja utrzymywalaby temperature poza pasmem komfortu.
        for name in ("cooling_setpoint_c", "precool_setpoint_c"):
            value = getattr(self, name)
            if not self.comfort_min_c <= value <= self.comfort_max_summer_c:
                raise ValueError(f"{name}={value} wykracza poza letnie pasmo komfortu")
        if self.precool_setpoint_c > self.cooling_setpoint_c:
            raise ValueError("precool_setpoint_c nie moze byc wyzsze od cooling_setpoint_c")
        return self

    def with_comfort_band(self, comfort_min_c: float, comfort_max_c: float) -> BuildingConfig:
        """Budynek z innym pasmem komfortu i nastawami przeniesionymi do tego pasma.

        Nastawy grzania zachowuja polozenie wzgledem granic pasma (skalowanie liniowe),
        a nastawy chlodzenia i letnia granica przesuwaja sie razem z gorna granica -
        dzieki temu strategia ma w nowym pasmie te same proporcje swobody co w budynku
        referencyjnym.
        """
        scale = (comfort_max_c - comfort_min_c) / (self.comfort_max_c - self.comfort_min_c)
        shift = comfort_max_c - self.comfort_max_c

        def winter(value: float) -> float:
            mapped = comfort_min_c + (value - self.comfort_min_c) * scale
            return round(min(comfort_max_c, max(comfort_min_c, mapped)), 2)

        summer_max = self.comfort_max_summer_c + shift
        cooling = min(summer_max, max(comfort_min_c, self.cooling_setpoint_c + shift))
        precool = min(cooling, max(comfort_min_c, self.precool_setpoint_c + shift))
        return BuildingConfig.model_validate(
            {
                **self.model_dump(),
                "comfort_min_c": comfort_min_c,
                "comfort_max_c": comfort_max_c,
                "comfort_max_summer_c": summer_max,
                "initial_indoor_temp_c": winter(self.initial_indoor_temp_c),
                "base_setpoint_c": winter(self.base_setpoint_c),
                "preheat_setpoint_c": winter(self.preheat_setpoint_c),
                "setback_setpoint_c": winter(self.setback_setpoint_c),
                "cooling_setpoint_c": round(cooling, 2),
                "precool_setpoint_c": round(precool, 2),
            }
        )

    def comfort_max_at(self, running_mean_outdoor_c: float) -> float:
        """Gorna granica pasma komfortu przy danej sredniej biezacej temperaturze zewnetrznej."""
        span = self.adaptive_band_high_c - self.adaptive_band_low_c
        ratio = (running_mean_outdoor_c - self.adaptive_band_low_c) / span
        ratio = min(1.0, max(0.0, ratio))
        return self.comfort_max_c + ratio * (self.comfort_max_summer_c - self.comfort_max_c)


class HouseholdConfig(BaseModel):
    """Profil domownikow sterujacy obciazeniem bytowym i rozbiorem cieplej wody."""

    residents: int = Field(default=3, ge=1, le=10)
    wake_hour: float = 6.5
    sleep_hour: float = 22.5
    workday_leave_hour: float = 7.5
    workday_return_hour: float = 16.5
    weekend_outing_probability: float = 0.5
    weekend_leave_hour: float = 11.0
    weekend_return_hour: float = 15.0
    # Sredni dobowy rozbior cieplej wody uzytkowej na cale gospodarstwo.
    daily_hot_water_l: float = 160.0
    shower_liters_per_minute: float = 8.0
    shower_minutes: int = 7
    # Cieplo bytowe wydzielane przez jedna osobe (kW).
    metabolic_gain_kw: float = 0.09


class PhaseConfig(BaseModel):
    """Faza cyklu urzadzenia przesuwalnego."""

    name: str
    minutes: int = Field(ge=1)
    power_kw: float = Field(ge=0.0)


class ShiftableApplianceConfig(BaseModel):
    """Urzadzenie o nieprzerywalnym cyklu, ktore mozna przesunac w czasie."""

    id: str
    name: str
    room: str = "dom"
    icon: str = "appliance"
    enabled: bool = True
    phases: list[PhaseConfig]
    # Urzadzenie nie moze wystartowac przed zakonczeniem cyklu urzadzenia nadrzednego.
    depends_on: str | None = None
    # Preferuj uruchomienie, gdy nikogo nie ma w domu (Roomba, glosne urzadzenia).
    prefer_absent: bool = False
    # Udzial energii elektrycznej zamienianej na cieplo wewnetrzne budynku.
    internal_gain_ratio: float = 0.7
    # Pobor poza cyklem wg rozporzadzen ekoprojektu (dane EPREL): czuwanie z aktywna
    # siecia oraz tryb opoznionego startu, w ktorym urzadzenie czeka na zaplanowana godzine.
    standby_kw: float = Field(default=0.0, ge=0.0)
    delay_start_kw: float = Field(default=0.0, ge=0.0)

    @field_validator("phases")
    @classmethod
    def _validate_phases(cls, value: list[PhaseConfig]) -> list[PhaseConfig]:
        if not value:
            raise ValueError("Urzadzenie przesuwalne musi miec co najmniej jedna faze")
        return value

    @property
    def duration_minutes(self) -> int:
        return sum(phase.minutes for phase in self.phases)

    @property
    def cycle_energy_kwh(self) -> float:
        return sum(phase.power_kw * phase.minutes / 60.0 for phase in self.phases)


class ChargerConfig(BaseModel):
    """Odbiornik przerywalny: wallbox, inteligentne gniazdko, stacja dokujaca."""

    id: str
    name: str
    room: str = "dom"
    icon: str = "plug"
    enabled: bool = True
    capacity_kwh: float = Field(gt=0.0)
    max_power_kw: float = Field(gt=0.0)
    # Najmniejsza moc, przy ktorej ladowanie moze trwac. Dla samochodu wynika z dolnej
    # granicy pradu wg IEC 61851 (6 A); ograniczenie ponizej niej wstrzymuje ladowanie.
    min_power_kw: float = Field(default=0.0, ge=0.0)
    efficiency: float = Field(default=0.92, gt=0.0, le=1.0)
    initial_soc_ratio: float = Field(default=0.4, ge=0.0, le=1.0)
    internal_gain_ratio: float = 0.05

    @model_validator(mode="after")
    def _validate_power_range(self) -> ChargerConfig:
        if self.min_power_kw > self.max_power_kw:
            raise ValueError("min_power_kw nie moze przekraczac max_power_kw")
        return self


class CapacityPoint(BaseModel):
    """Punkt krzywej mocy grzewczej pompy ciepla z karty katalogowej."""

    outdoor_temp_c: float
    max_thermal_kw: float = Field(gt=0.0)


class HeatPumpConfig(BaseModel):
    enabled: bool = True
    name: str = "Pompa ciepla"
    room: str = "kotlownia"
    # Moc maksymalna stosowana, gdy krzywa ``capacity_curve`` nie jest podana.
    max_thermal_kw: float = 6.0
    # Maksymalna moc grzewcza w funkcji temperatury zewnetrznej (przy zasilaniu
    # ``supply_temp_c``). Miedzy punktami interpolacja liniowa, poza nimi wartosc skrajna.
    capacity_curve: list[CapacityPoint] = Field(default_factory=list)
    min_thermal_kw: float = 1.2
    supply_temp_c: float = 35.0
    # Sprawnosc wzgledem obiegu Carnota - typowo 0,40-0,50 dla nowoczesnych pomp.
    carnot_efficiency: float = 0.45
    cop_min: float = 1.8
    cop_max: float = 5.0
    hysteresis_k: float = 0.4
    standby_kw: float = 0.02
    # Grzalka elektryczna (COP = 1) pokrywajaca straty, ktorych sprezarka nie nadaza pokryc.
    backup_heater_kw: float = Field(default=0.0, ge=0.0)
    # Powyzej tej temperatury zewnetrznej ogrzewanie jest wylaczone (koniec sezonu grzewczego).
    heating_limit_temp_c: float = 17.0
    # Czas, w ktorym pompa ma zlikwidowac deficyt temperatury - steruje modulacja mocy.
    recovery_time_hours: float = 0.5

    @field_validator("capacity_curve")
    @classmethod
    def _sort_curve(cls, value: list[CapacityPoint]) -> list[CapacityPoint]:
        return sorted(value, key=lambda point: point.outdoor_temp_c)

    def max_thermal_at(self, outdoor_temp_c: float) -> float:
        """Maksymalna moc grzewcza sprezarki przy danej temperaturze zewnetrznej."""
        curve = self.capacity_curve
        if not curve:
            return self.max_thermal_kw
        if outdoor_temp_c <= curve[0].outdoor_temp_c:
            return curve[0].max_thermal_kw
        for lower, upper in zip(curve, curve[1:], strict=False):
            if outdoor_temp_c <= upper.outdoor_temp_c:
                span = upper.outdoor_temp_c - lower.outdoor_temp_c
                ratio = (outdoor_temp_c - lower.outdoor_temp_c) / span if span > 0 else 1.0
                return lower.max_thermal_kw + ratio * (upper.max_thermal_kw - lower.max_thermal_kw)
        return curve[-1].max_thermal_kw


class DHWTankConfig(BaseModel):
    enabled: bool = True
    name: str = "Zasobnik CWU"
    room: str = "kotlownia"
    volume_l: float = 200.0
    initial_temp_c: float = 50.0
    setpoint_c: float = 50.0
    min_comfort_temp_c: float = 42.0
    max_temp_c: float = 60.0
    boost_temp_c: float = 58.0
    setback_temp_c: float = 45.0
    heater_kw: float = 2.0
    hysteresis_k: float = 3.0
    # Jesli True, zasobnik jest ladowany pompa ciepla (COP > 1), inaczej grzalka (COP = 1).
    heated_by_heat_pump: bool = True
    heat_pump_supply_temp_c: float = 55.0
    standing_loss_w_per_k: float = 1.8
    cold_inlet_temp_c: float = 10.0
    # Liczba warstw modelu stratyfikacji zasobnika.
    stratification_nodes: int = Field(default=4, ge=1, le=12)


class AirConditionerConfig(BaseModel):
    enabled: bool = True
    name: str = "Klimatyzacja"
    room: str = "salon"
    max_cooling_kw: float = 3.5
    eer: float = 3.2
    hysteresis_k: float = 0.5
    standby_kw: float = 0.01
    # Ponizej tej temperatury zewnetrznej chlodzenie jest wylaczone.
    cooling_limit_temp_c: float = 22.0
    recovery_time_hours: float = 0.5


class DistrictHeatingConfig(BaseModel):
    """Ogrzewanie z sieci cieplowniczej (wezel cieplny w budynku wielorodzinnym).

    Cieplo pochodzi spoza instalacji elektrycznej, wiec nie wplywa na rachunek za prad.
    Grzejniki z zaworami termostatycznymi utrzymuja w sezonie grzewczym stala
    temperature rowna nastawie bazowej budynku.
    """

    enabled: bool = False
    name: str = "Ogrzewanie miejskie"
    room: str = "dom"
    # Ponizej tej sredniej biezacej temperatury zewnetrznej wezel dostarcza cieplo.
    heating_limit_temp_c: float = 15.0
    # Moc grzejnikow - z zapasem wzgledem obciazenia projektowego mieszkania.
    max_thermal_kw: float = 8.0


class BlindsConfig(BaseModel):
    enabled: bool = True
    name: str = "Rolety"
    room: str = "salon"
    motor_wh_per_move: float = 6.0
    move_seconds: int = 30


class LightingConfig(BaseModel):
    enabled: bool = True
    name: str = "Oswietlenie LED"
    room: str = "dom"
    rated_kw: float = 0.28
    daylight_threshold_w_m2: float = 140.0
    standby_kw: float = 0.01


class BaseLoadConfig(BaseModel):
    """Obciazenie nieelastyczne - tlo, ktorego optymalizator nie przesuwa."""

    enabled: bool = True
    name: str = "Obciazenie bytowe"
    room: str = "dom"
    always_on_kw: float = 0.11
    fridge_kw: float = 0.09
    fridge_duty_cycle: float = 0.42
    fridge_period_minutes: int = 45
    awake_activity_kw: float = 0.22
    cooking_kw: float = 1.6
    internal_gain_ratio: float = 0.95


class PVConfig(BaseModel):
    enabled: bool = False
    name: str = "Instalacja PV"
    room: str = "dach"
    peak_kw: float = 6.0
    tilt_deg: float = 35.0
    azimuth_deg: float = 180.0
    performance_ratio: float = 0.82


class BatteryConfig(BaseModel):
    enabled: bool = False
    name: str = "Magazyn energii"
    room: str = "kotlownia"
    capacity_kwh: float = 10.0
    max_charge_kw: float = 3.5
    max_discharge_kw: float = 3.5
    round_trip_efficiency: float = Field(default=0.90, gt=0.0, le=1.0)
    min_soc_ratio: float = Field(default=0.10, ge=0.0, lt=1.0)
    initial_soc_ratio: float = Field(default=0.30, ge=0.0, le=1.0)


class GridConfig(BaseModel):
    connection_limit_kw: float = 11.0
    allow_export: bool = True


class ApplianceRequestRule(BaseModel):
    """Regula generowania zgloszen dla urzadzenia przesuwalnego."""

    device_id: str
    runs_per_week: float = Field(default=3.0, ge=0.0, le=21.0)
    # Godzina, o ktorej uzytkownik zglasza gotowosc (np. zaladowal pralke).
    request_hour_min: float = 17.0
    request_hour_max: float = 21.0
    # Ile godzin system ma na wykonanie cyklu.
    deadline_hours: float = Field(default=12.0, gt=0.0)
    # Ograniczenie do wybranych dni tygodnia (0 = poniedzialek).
    weekdays: list[int] | None = None
    # Zgloszenie powiazane - powstaje razem z nadrzednym (suszarka po pralce).
    linked_to: str | None = None


class ChargeRequestRule(BaseModel):
    """Regula generowania zgloszen ladowania."""

    device_id: str
    plug_in_hour: float = 18.0
    deadline_hour: float = 7.0
    deadline_next_day: bool = True
    energy_kwh: float = 12.0
    jitter_minutes: int = 45
    weekdays: list[int] | None = None
    probability: float = Field(default=1.0, ge=0.0, le=1.0)


class RequestPlanConfig(BaseModel):
    appliances: list[ApplianceRequestRule] = Field(default_factory=list)
    chargers: list[ChargeRequestRule] = Field(default_factory=list)


class DevicesConfig(BaseModel):
    shiftables: list[ShiftableApplianceConfig] = Field(default_factory=list)
    chargers: list[ChargerConfig] = Field(default_factory=list)
    heat_pump: HeatPumpConfig = Field(default_factory=HeatPumpConfig)
    dhw: DHWTankConfig = Field(default_factory=DHWTankConfig)
    air_conditioner: AirConditionerConfig = Field(default_factory=AirConditionerConfig)
    district_heating: DistrictHeatingConfig = Field(default_factory=DistrictHeatingConfig)
    blinds: BlindsConfig = Field(default_factory=BlindsConfig)
    lighting: LightingConfig = Field(default_factory=LightingConfig)
    base_load: BaseLoadConfig = Field(default_factory=BaseLoadConfig)
    pv: PVConfig = Field(default_factory=PVConfig)
    battery: BatteryConfig = Field(default_factory=BatteryConfig)


class ScenarioConfig(BaseModel):
    """Kompletny opis symulowanego budynku."""

    id: str
    name: str
    description: str = ""
    location: Location = Field(default_factory=Location)
    building: BuildingConfig = Field(default_factory=BuildingConfig)
    household: HouseholdConfig = Field(default_factory=HouseholdConfig)
    grid: GridConfig = Field(default_factory=GridConfig)
    devices: DevicesConfig = Field(default_factory=DevicesConfig)
    requests: RequestPlanConfig = Field(default_factory=RequestPlanConfig)

    @model_validator(mode="after")
    def _validate_references(self) -> ScenarioConfig:
        if self.devices.district_heating.enabled and self.devices.heat_pump.enabled:
            raise ValueError(
                "Budynek nie moze miec jednoczesnie pompy ciepla i ogrzewania miejskiego"
            )
        shiftable_ids = {item.id for item in self.devices.shiftables}
        charger_ids = {item.id for item in self.devices.chargers}
        for appliance in self.devices.shiftables:
            if appliance.depends_on and appliance.depends_on not in shiftable_ids:
                raise ValueError(
                    f"Urzadzenie {appliance.id!r} zalezy od nieznanego {appliance.depends_on!r}"
                )
        for rule in self.requests.appliances:
            if rule.device_id not in shiftable_ids:
                raise ValueError(f"Regula zgloszen wskazuje nieznane urzadzenie {rule.device_id!r}")
            if rule.linked_to and rule.linked_to not in shiftable_ids:
                raise ValueError(f"Regula zgloszen wskazuje nieznane powiazanie {rule.linked_to!r}")
        for charge_rule in self.requests.chargers:
            if charge_rule.device_id not in charger_ids:
                raise ValueError(
                    f"Regula ladowania wskazuje nieznany odbiornik {charge_rule.device_id!r}"
                )
        return self

    def shiftable(self, device_id: str) -> ShiftableApplianceConfig:
        for item in self.devices.shiftables:
            if item.id == device_id:
                return item
        raise KeyError(f"Brak urzadzenia przesuwalnego {device_id!r}")

    def charger(self, device_id: str) -> ChargerConfig:
        for item in self.devices.chargers:
            if item.id == device_id:
                return item
        raise KeyError(f"Brak odbiornika ladowania {device_id!r}")


def load_scenario(path: Path | str) -> ScenarioConfig:
    raw: Any = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return ScenarioConfig.model_validate(raw)


def load_scenarios(directory: Path | str) -> dict[str, ScenarioConfig]:
    folder = Path(directory)
    scenarios: dict[str, ScenarioConfig] = {}
    if folder.is_dir():
        for path in sorted(folder.glob("*.yaml")):
            scenario = load_scenario(path)
            scenarios[scenario.id] = scenario
    return scenarios
