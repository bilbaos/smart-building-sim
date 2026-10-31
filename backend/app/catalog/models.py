"""Urzadzenia katalogu opisane wylacznie danymi z certyfikatow i kart katalogowych.

Kazde pole kategorii ma etykiete, jednostke, zrodlo i zakres. Z tych samych definicji
powstaje walidacja danych i opis formularza udostepniany przez API, wiec oba nie moga
sie rozjechac. Wielkosci, ktorych certyfikat nie podaje, sa stalymi modelu w
``converters.py``, a nie polami urzadzenia.
"""

from __future__ import annotations

import types
from enum import StrEnum
from typing import Annotated, Any, Literal, Union, get_args, get_origin

from annotated_types import Ge, Gt, Le, Lt
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator
from pydantic.fields import FieldInfo

# Id urzadzen i budynkow trafiaja do adresow URL i identyfikatorow w symulacji.
ID_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,47}$"

SOURCE_EU_LABEL = "etykieta UE"
SOURCE_PRODUCT_FICHE = "karta produktu"
SOURCE_DATASHEET = "karta katalogowa"
SOURCE_KEYMARK = "certyfikat Keymark"
SOURCE_WLTP = "dane homologacyjne WLTP"


class DeviceCategory(StrEnum):
    WASHING_MACHINE = "washing_machine"
    TUMBLE_DRYER = "tumble_dryer"
    DISHWASHER = "dishwasher"
    REFRIGERATOR = "refrigerator"
    LIGHTING = "lighting"
    HEAT_PUMP = "heat_pump"
    DHW_TANK = "dhw_tank"
    AIR_CONDITIONER = "air_conditioner"
    WALLBOX = "wallbox"
    ELECTRIC_VEHICLE = "electric_vehicle"
    PV_MODULE = "pv_module"
    BATTERY = "battery"
    ROBOT_VACUUM = "robot_vacuum"
    SMART_PLUGS = "smart_plugs"


def certified(
    label: str,
    unit: str,
    source: str,
    *,
    default: Any = ...,
    ge: float | None = None,
    gt: float | None = None,
    le: float | None = None,
    lt: float | None = None,
) -> Any:
    """Pole z certyfikatu: etykieta, jednostka i zrodlo trafiaja do opisu formularza."""
    return Field(
        default,
        title=label,
        ge=ge,
        gt=gt,
        le=le,
        lt=lt,
        json_schema_extra={"unit": unit, "source": source},
    )


class CatalogDeviceBase(BaseModel):
    """Pola wspolne: identyfikacja modelu i odnosnik do dokumentu zrodlowego."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=ID_PATTERN)
    name: str = Field(min_length=1, max_length=120)
    # Numer rejestracji w bazie EPREL (https://eprel.ec.europa.eu/qr/<numer>).
    eprel: str | None = Field(default=None, pattern=r"^[0-9]{1,12}$")
    # Dokument, z ktorego pochodza wartosci (karta, instrukcja, certyfikat).
    source: str = Field(default="", max_length=500)
    built_in: bool = False


class _ApplianceLabel(CatalogDeviceBase):
    """AGD z etykieta UE: pralka (2019/2014), suszarka (2023/2534), zmywarka (2019/2017)."""

    energy_per_100_cycles_kwh: float = certified(
        "Energia na 100 cykli programu eco", "kWh", SOURCE_EU_LABEL, gt=0.0, le=1000.0
    )
    program_duration_min: int = certified(
        "Czas programu eco", "min", SOURCE_EU_LABEL, ge=10, le=720
    )
    standby_w: float = certified(
        "Pobor w czuwaniu", "W", SOURCE_PRODUCT_FICHE, ge=0.0, le=20.0
    )
    delay_start_w: float = certified(
        "Pobor przy opoznionym starcie", "W", SOURCE_PRODUCT_FICHE, ge=0.0, le=20.0
    )


class WashingMachine(_ApplianceLabel):
    category: Literal["washing_machine"] = "washing_machine"


class TumbleDryer(_ApplianceLabel):
    category: Literal["tumble_dryer"] = "tumble_dryer"


class Dishwasher(_ApplianceLabel):
    category: Literal["dishwasher"] = "dishwasher"


class Refrigerator(CatalogDeviceBase):
    category: Literal["refrigerator"] = "refrigerator"
    annual_energy_kwh: float = certified(
        "Roczne zuzycie energii", "kWh/rok", SOURCE_EU_LABEL, gt=0.0, le=2000.0
    )


class LightSource(CatalogDeviceBase):
    category: Literal["lighting"] = "lighting"
    power_w: float = certified("Moc zrodla swiatla", "W", SOURCE_EU_LABEL, gt=0.0, le=200.0)
    standby_w: float = certified(
        "Moc w czuwaniu sieciowym", "W", SOURCE_PRODUCT_FICHE, ge=0.0, le=5.0
    )


class HeatPump(CatalogDeviceBase):
    """Pompa ciepla powietrze-woda: karta produktu 811/2013 i punkty EN 14511 przy W35.

    Brakujaca moc w punkcie oznacza moc z najblizszego cieplejszego punktu.
    """

    category: Literal["heat_pump"] = "heat_pump"
    heating_kw_a7: float = certified(
        "Moc grzewcza A7/W35", "kW", SOURCE_KEYMARK, gt=0.0, le=50.0
    )
    cop_a7: float = certified("COP A7/W35", "-", SOURCE_KEYMARK, gt=1.0, le=10.0)
    heating_kw_a2: float | None = certified(
        "Moc grzewcza A2/W35", "kW", SOURCE_KEYMARK, default=None, gt=0.0, le=50.0
    )
    cop_a2: float = certified("COP A2/W35", "-", SOURCE_KEYMARK, gt=1.0, le=10.0)
    heating_kw_am7: float | None = certified(
        "Moc grzewcza A-7/W35", "kW", SOURCE_KEYMARK, default=None, gt=0.0, le=50.0
    )
    cop_am7: float = certified("COP A-7/W35", "-", SOURCE_KEYMARK, gt=1.0, le=10.0)
    heating_kw_am15: float | None = certified(
        "Moc grzewcza A-15/W35", "kW", SOURCE_DATASHEET, default=None, gt=0.0, le=50.0
    )
    cop_am15: float | None = certified(
        "COP A-15/W35", "-", SOURCE_DATASHEET, default=None, gt=1.0, le=10.0
    )
    scop: float = certified("SCOP (W35, klimat umiarkowany)", "-", SOURCE_PRODUCT_FICHE,
                            gt=1.0, le=10.0)
    min_heating_kw: float = certified(
        "Minimalna moc grzewcza", "kW", SOURCE_KEYMARK, gt=0.0, le=50.0
    )
    backup_heater_kw: float = certified(
        "Moc grzalki dodatkowej Psup", "kW", SOURCE_PRODUCT_FICHE, ge=0.0, le=20.0
    )
    standby_w: float = certified("Pobor w czuwaniu PSB", "W", SOURCE_PRODUCT_FICHE,
                                 ge=0.0, le=100.0)

    @model_validator(mode="after")
    def _validate_capacity(self) -> HeatPump:
        if self.min_heating_kw > self.heating_kw_a7:
            raise ValueError("Minimalna moc grzewcza nie moze przekraczac mocy A7/W35")
        return self


class DHWTank(CatalogDeviceBase):
    """Zasobnik lub podgrzewacz CWU: karta produktu 812/2013 i karta katalogowa."""

    category: Literal["dhw_tank"] = "dhw_tank"
    volume_l: float = certified("Pojemnosc", "l", SOURCE_PRODUCT_FICHE, ge=10.0, le=2000.0)
    standing_loss_w: float = certified(
        "Straty postojowe S", "W", SOURCE_PRODUCT_FICHE, ge=0.0, le=500.0
    )
    heater_kw: float = certified(
        "Moc grzalki lub ladowania", "kW", SOURCE_DATASHEET, gt=0.0, le=20.0
    )
    heating: Literal["heat_pump", "electric"] = certified(
        "Rodzaj grzania", "", SOURCE_DATASHEET
    )


class AirConditioner(CatalogDeviceBase):
    category: Literal["air_conditioner"] = "air_conditioner"
    pdesign_c_kw: float = certified(
        "Moc chlodnicza Pdesignc", "kW", SOURCE_EU_LABEL, gt=0.0, le=20.0
    )
    seer: float = certified("SEER", "-", SOURCE_EU_LABEL, gt=1.0, le=15.0)
    standby_w: float = certified("Pobor w czuwaniu PSB", "W", SOURCE_PRODUCT_FICHE,
                                 ge=0.0, le=50.0)


class Wallbox(CatalogDeviceBase):
    category: Literal["wallbox"] = "wallbox"
    max_power_kw: float = certified("Moc maksymalna", "kW", SOURCE_DATASHEET, gt=0.0, le=22.0)
    phases: Literal[1, 3] = certified("Liczba faz", "", SOURCE_DATASHEET)
    min_current_a: float = certified("Prad minimalny", "A", SOURCE_DATASHEET, ge=6.0, le=16.0)
    standby_w: float = certified("Pobor w czuwaniu", "W", SOURCE_DATASHEET, ge=0.0, le=20.0)


class ElectricVehicle(CatalogDeviceBase):
    category: Literal["electric_vehicle"] = "electric_vehicle"
    battery_net_kwh: float = certified(
        "Pojemnosc akumulatora netto", "kWh", SOURCE_WLTP, gt=0.0, le=200.0
    )
    consumption_kwh_per_100km: float = certified(
        "Zuzycie energii", "kWh/100 km", SOURCE_WLTP, ge=5.0, le=40.0
    )
    max_ac_charge_kw: float = certified(
        "Maksymalna moc ladowania AC", "kW", SOURCE_WLTP, gt=0.0, le=22.0
    )


class PVModule(CatalogDeviceBase):
    category: Literal["pv_module"] = "pv_module"
    power_wp: float = certified("Moc modulu", "Wp", SOURCE_DATASHEET, ge=50.0, le=800.0)


class Battery(CatalogDeviceBase):
    category: Literal["battery"] = "battery"
    usable_capacity_kwh: float = certified(
        "Pojemnosc uzytkowa", "kWh", SOURCE_DATASHEET, gt=0.0, le=100.0
    )
    max_charge_kw: float = certified("Moc ladowania", "kW", SOURCE_DATASHEET, gt=0.0, le=50.0)
    max_discharge_kw: float = certified(
        "Moc rozladowania", "kW", SOURCE_DATASHEET, gt=0.0, le=50.0
    )
    round_trip_efficiency_pct: float = certified(
        "Sprawnosc cyklu AC-AC", "%", SOURCE_DATASHEET, ge=50.0, le=100.0
    )
    min_soc_pct: float = certified("Minimalny SoC", "%", SOURCE_DATASHEET, ge=0.0, lt=50.0)


class RobotVacuum(CatalogDeviceBase):
    category: Literal["robot_vacuum"] = "robot_vacuum"
    battery_wh: float = certified("Energia akumulatora", "Wh", SOURCE_DATASHEET, gt=0.0,
                                  le=500.0)
    cleaning_min: int = certified("Czas sprzatania", "min", SOURCE_DATASHEET, ge=5, le=600)
    charging_min: int = certified("Czas ladowania", "min", SOURCE_DATASHEET, ge=5, le=600)
    standby_w: float = certified("Pobor stacji w czuwaniu", "W", SOURCE_DATASHEET,
                                 ge=0.0, le=20.0)


class SmartPlugs(CatalogDeviceBase):
    """Ladowarki akumulatorowe w inteligentnych gniazdkach (rower, laptopy)."""

    category: Literal["smart_plugs"] = "smart_plugs"
    battery_wh: float = certified("Energia akumulatora", "Wh", SOURCE_DATASHEET, gt=0.0,
                                  le=10000.0)
    charger_power_w: float = certified("Moc ladowarki", "W", SOURCE_DATASHEET, gt=0.0,
                                       le=3700.0)


CatalogDevice = Annotated[
    WashingMachine
    | TumbleDryer
    | Dishwasher
    | Refrigerator
    | LightSource
    | HeatPump
    | DHWTank
    | AirConditioner
    | Wallbox
    | ElectricVehicle
    | PVModule
    | Battery
    | RobotVacuum
    | SmartPlugs,
    Field(discriminator="category"),
]

CATALOG_DEVICE_ADAPTER: TypeAdapter[CatalogDevice] = TypeAdapter(CatalogDevice)

DEVICE_CLASSES: dict[DeviceCategory, type[CatalogDeviceBase]] = {
    DeviceCategory.WASHING_MACHINE: WashingMachine,
    DeviceCategory.TUMBLE_DRYER: TumbleDryer,
    DeviceCategory.DISHWASHER: Dishwasher,
    DeviceCategory.REFRIGERATOR: Refrigerator,
    DeviceCategory.LIGHTING: LightSource,
    DeviceCategory.HEAT_PUMP: HeatPump,
    DeviceCategory.DHW_TANK: DHWTank,
    DeviceCategory.AIR_CONDITIONER: AirConditioner,
    DeviceCategory.WALLBOX: Wallbox,
    DeviceCategory.ELECTRIC_VEHICLE: ElectricVehicle,
    DeviceCategory.PV_MODULE: PVModule,
    DeviceCategory.BATTERY: Battery,
    DeviceCategory.ROBOT_VACUUM: RobotVacuum,
    DeviceCategory.SMART_PLUGS: SmartPlugs,
}

# Nazwa kategorii i dokument, z ktorego pochodza jej pola.
CATEGORY_INFO: dict[DeviceCategory, tuple[str, str]] = {
    DeviceCategory.WASHING_MACHINE: ("Pralka", "etykieta UE, rozp. 2019/2014"),
    DeviceCategory.TUMBLE_DRYER: ("Suszarka", "etykieta UE, rozp. 2023/2534"),
    DeviceCategory.DISHWASHER: ("Zmywarka", "etykieta UE, rozp. 2019/2017"),
    DeviceCategory.REFRIGERATOR: ("Lodowka", "etykieta UE, rozp. 2019/2016"),
    DeviceCategory.LIGHTING: ("Oswietlenie", "etykieta UE, rozp. 2019/2015"),
    DeviceCategory.HEAT_PUMP: (
        "Pompa ciepla",
        "karta produktu 811/2013, certyfikat Keymark (EN 14511)",
    ),
    DeviceCategory.DHW_TANK: (
        "Zasobnik CWU / podgrzewacz",
        "karta produktu 812/2013, karta katalogowa",
    ),
    DeviceCategory.AIR_CONDITIONER: ("Klimatyzator", "etykieta UE, rozp. 626/2011"),
    DeviceCategory.WALLBOX: ("Wallbox", "karta katalogowa"),
    DeviceCategory.ELECTRIC_VEHICLE: ("Samochod elektryczny", "dane homologacyjne WLTP"),
    DeviceCategory.PV_MODULE: ("Modul PV", "karta katalogowa"),
    DeviceCategory.BATTERY: ("Magazyn energii", "karta katalogowa"),
    DeviceCategory.ROBOT_VACUUM: ("Robot sprzatajacy", "karta katalogowa"),
    DeviceCategory.SMART_PLUGS: ("Ladowarka akumulatorowa / gniazdka", "karta katalogowa"),
}

COMMON_FIELDS = frozenset(CatalogDeviceBase.model_fields) | {"category"}

OPTION_LABELS: dict[str | int, str] = {
    "heat_pump": "pompa ciepla",
    "electric": "grzalka elektryczna",
    1: "1 faza",
    3: "3 fazy",
}


class CategoryOption(BaseModel):
    value: str | int
    label: str


class CategoryField(BaseModel):
    """Opis pola formularza: walidacja po stronie frontendu odtwarza zakres z modelu."""

    key: str
    label: str
    unit: str
    source: str
    kind: Literal["number", "integer", "choice"]
    required: bool
    default: float | str | None = None
    minimum: float | None = None
    minimum_exclusive: bool = False
    maximum: float | None = None
    maximum_exclusive: bool = False
    options: list[CategoryOption] = Field(default_factory=list)


class CategoryDescription(BaseModel):
    category: DeviceCategory
    label: str
    document: str
    fields: list[CategoryField]


def _value_types(annotation: Any) -> list[Any]:
    if get_origin(annotation) in (Union, types.UnionType):
        return [arg for arg in get_args(annotation) if arg is not type(None)]
    return [annotation]


def _describe_field(key: str, info: FieldInfo) -> CategoryField:
    extra = info.json_schema_extra if isinstance(info.json_schema_extra, dict) else {}
    (value_type,) = _value_types(info.annotation)
    options: list[CategoryOption] = []
    if get_origin(value_type) is Literal:
        kind: Literal["number", "integer", "choice"] = "choice"
        options = [
            CategoryOption(value=value, label=OPTION_LABELS.get(value, str(value)))
            for value in get_args(value_type)
        ]
    elif value_type is int:
        kind = "integer"
    else:
        kind = "number"

    field = CategoryField(
        key=key,
        label=info.title or key,
        unit=str(extra.get("unit", "")),
        source=str(extra.get("source", "")),
        kind=kind,
        required=info.is_required(),
        default=None if info.is_required() else info.default,
        options=options,
    )
    for constraint in info.metadata:
        if isinstance(constraint, Ge):
            field.minimum = _bound(constraint.ge)
        elif isinstance(constraint, Gt):
            field.minimum, field.minimum_exclusive = _bound(constraint.gt), True
        elif isinstance(constraint, Le):
            field.maximum = _bound(constraint.le)
        elif isinstance(constraint, Lt):
            field.maximum, field.maximum_exclusive = _bound(constraint.lt), True
    return field


def _bound(value: object) -> float:
    if not isinstance(value, int | float):
        raise TypeError(f"Granica pola musi byc liczba, a jest {value!r}")
    return float(value)


def describe_category(category: DeviceCategory) -> CategoryDescription:
    model = DEVICE_CLASSES[category]
    label, document = CATEGORY_INFO[category]
    fields = [
        _describe_field(key, info)
        for key, info in model.model_fields.items()
        if key not in COMMON_FIELDS
    ]
    return CategoryDescription(category=category, label=label, document=document, fields=fields)


def describe_categories() -> list[CategoryDescription]:
    return [describe_category(category) for category in DeviceCategory]


def parse_device(raw: Any) -> CatalogDevice:
    """Waliduje surowe dane urzadzenia (YAML, JSON z bazy lub z formularza)."""
    return CATALOG_DEVICE_ADAPTER.validate_python(raw)
