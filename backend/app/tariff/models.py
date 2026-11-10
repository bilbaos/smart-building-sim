"""Modele danych taryfy.

Konwencje jednostek obowiazujace w calym projekcie:

* moc          - kW
* energia      - kWh
* cena         - PLN/kWh (brutto, jesli ``prices_include_vat`` jest ustawione)
* temperatura  - stopnie Celsjusza
* czas         - naiwny ``datetime`` w czasie lokalnym budynku (Europe/Warsaw)

Wszystkie taryfy maja jeden format: cenniki (``price_sets``) z jedna cena energii
i jedna stawka dystrybucji na strefe oraz harmonogram (``schedule``) - reguly
przypisujace miesiacom i rodzajom dni cennik i godziny stref. Zmiana ceny to zmiana
jednej liczby w cenniku albo w oplatach stalych.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from enum import StrEnum

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    computed_field,
    field_validator,
    model_validator,
)

HOURS_IN_DAY = 24
AVERAGE_DAYS_IN_MONTH = 30.4375
MONTHS = tuple(range(1, 13))
SUMMER_MONTHS = frozenset(range(4, 10))
_HOUR_RANGE = re.compile(r"^\s*(\d{1,2})\s*-\s*(\d{1,2})\s*$")


class Season(StrEnum):
    """Sezon kalendarzowy: lato 1.04-30.09, zima 1.10-31.03.

    Informacja dla interfejsu - o cenach i strefach decyduje wylacznie harmonogram
    taryfy.
    """

    WINTER = "winter"
    SUMMER = "summer"

    @classmethod
    def of_month(cls, month: int) -> Season:
        return cls.SUMMER if month in SUMMER_MONTHS else cls.WINTER


class DayType(StrEnum):
    """Rodzaj doby. Dzien wolny to sobota, niedziela i swieto ustawowe."""

    WORKDAY = "workday"
    HOLIDAY = "holiday"


class DaySelector(StrEnum):
    """Dni, w ktorych obowiazuje regula harmonogramu."""

    WORKDAY = "workday"
    HOLIDAY = "holiday"
    ALL = "all"

    def day_types(self) -> tuple[DayType, ...]:
        if self is DaySelector.ALL:
            return (DayType.WORKDAY, DayType.HOLIDAY)
        return (DayType(self.value),)


class Zone(StrEnum):
    """Strefa taryfy.

    Identyfikatory pochodza z G13s, ale wspoldziela je wszystkie taryfy: kazda nadaje
    im wlasne nazwy (``TariffDefinition.zones``). W dni robocze ``day_peak`` oznacza
    strefe najdrozsza, a ``night`` i ``day_offpeak`` - strefy tansze, dzieki czemu
    udzial energii kupionej w tanich strefach jest porownywalny miedzy taryfami.
    """

    NIGHT = "night"
    DAY_OFFPEAK = "day_offpeak"
    DAY_PEAK = "day_peak"


#: Nazwy stref G13s - uzywane, gdy punkt ceny nie ma nazwy z taryfy.
ZONE_LABELS_PL: dict[Zone, str] = {
    Zone.NIGHT: "nocna",
    Zone.DAY_OFFPEAK: "dzienna pozaszczytowa",
    Zone.DAY_PEAK: "dzienna szczytowa",
}


def parse_hour_range(text: str) -> list[int]:
    """Godziny przedzialu ``"od-do"`` (``do`` wylacznie); ``"22-6"`` przechodzi przez polnoc.

    ``"0-24"`` to cala doba.
    """
    match = _HOUR_RANGE.match(text)
    if match is None:
        raise ValueError(f"Przedzial godzin {text!r} musi miec postac 'od-do', np. '22-6'")
    start, end = int(match.group(1)), int(match.group(2))
    if not 0 <= start < HOURS_IN_DAY or not 0 <= end <= HOURS_IN_DAY or start == end:
        raise ValueError(f"Niepoprawny przedzial godzin {text!r}: godziny 0-24, od rozne od do")
    if start < end:
        return list(range(start, end))
    return list(range(start, HOURS_IN_DAY)) + list(range(0, end))


class FixedFees(BaseModel):
    """Miesieczne oplaty stale (netto/brutto zgodnie z konwencja taryfy)."""

    network_fixed_monthly: float = Field(default=0.0, ge=0.0)
    subscription_monthly: float = Field(default=0.0, ge=0.0)
    trade_monthly: float = Field(default=0.0, ge=0.0)

    @computed_field
    @property
    def total_monthly(self) -> float:
        return round(self.network_fixed_monthly + self.subscription_monthly + self.trade_monthly, 4)

    def for_duration(self, duration: timedelta) -> float:
        """Oplaty stale rozliczone pro rata na dlugosc symulacji."""
        days = duration.total_seconds() / 86400.0
        return self.total_monthly * days / AVERAGE_DAYS_IN_MONTH


class ZoneRate(BaseModel):
    """Cena energii i skladnik zmienny stawki sieciowej w jednej strefie (PLN/kWh)."""

    energy: float = Field(ge=0.0)
    distribution: float = Field(ge=0.0)


class PriceSet(BaseModel):
    """Cennik: stawki wszystkich stref obowiazujace w dniach przypisanych regulami."""

    label: str = ""
    rates: dict[Zone, ZoneRate] = Field(min_length=1)


class ScheduleRule(BaseModel):
    """Regula harmonogramu: miesiace, dni, cennik i godziny stref w dobie."""

    months: list[int] = Field(min_length=1)
    days: DaySelector
    price_set: str
    hours: dict[Zone, list[str]] = Field(min_length=1)

    _zones: list[Zone] = PrivateAttr(default_factory=list)

    @field_validator("months")
    @classmethod
    def _validate_months(cls, value: list[int]) -> list[int]:
        invalid = [month for month in value if month not in MONTHS]
        if invalid:
            raise ValueError(f"Niepoprawne miesiace: {invalid} (dozwolone 1-12)")
        if len(set(value)) != len(value):
            raise ValueError(f"Miesiace powtarzaja sie w regule: {value}")
        return value

    @model_validator(mode="after")
    def _build_day(self) -> ScheduleRule:
        by_hour: dict[int, Zone] = {}
        for zone, ranges in self.hours.items():
            for text in ranges:
                for hour in parse_hour_range(text):
                    if hour in by_hour:
                        raise ValueError(
                            f"Godzina {hour} nalezy jednoczesnie do stref "
                            f"{by_hour[hour].value} i {zone.value} (miesiace {self.months})"
                        )
                    by_hour[hour] = zone
        missing = [hour for hour in range(HOURS_IN_DAY) if hour not in by_hour]
        if missing:
            raise ValueError(
                f"Godziny {missing} nie naleza do zadnej strefy (miesiace {self.months})"
            )
        self._zones = [by_hour[hour] for hour in range(HOURS_IN_DAY)]
        return self

    def zone_at(self, hour: int) -> Zone:
        return self._zones[hour % HOURS_IN_DAY]


class TariffDefinition(BaseModel):
    """Kompletna definicja taryfy wczytywana z pliku JSON."""

    model_config = ConfigDict(populate_by_name=True)

    id: str
    name: str
    description: str = ""
    #: Data, od ktorej obowiazuja stawki (informacyjnie - nie ogranicza symulacji).
    valid_from: date | None = None
    sources: list[str] = Field(default_factory=list)
    currency: str = "PLN"
    prices_include_vat: bool = True
    co2_intensity_kg_per_kwh: float = Field(default=0.65, ge=0.0)
    feed_in_price_pln_per_kwh: float = Field(default=0.0, ge=0.0)
    fixed_fees: FixedFees = Field(default_factory=FixedFees)
    #: Strefy taryfy z nazwami nadanymi przez sprzedawce.
    zones: dict[Zone, str] = Field(min_length=1)
    price_sets: dict[str, PriceSet] = Field(min_length=1)
    schedule: list[ScheduleRule] = Field(min_length=1)

    _rules: dict[tuple[int, DayType], ScheduleRule] = PrivateAttr(default_factory=dict)

    @model_validator(mode="after")
    def _validate_schedule(self) -> TariffDefinition:
        used_zones: set[Zone] = set()
        rules: dict[tuple[int, DayType], ScheduleRule] = {}

        for rule in self.schedule:
            price_set = self.price_sets.get(rule.price_set)
            if price_set is None:
                available = ", ".join(sorted(self.price_sets))
                raise ValueError(
                    f"Regula dla miesiecy {rule.months} wskazuje nieznany cennik "
                    f"{rule.price_set!r}. Dostepne: {available}"
                )
            rule_zones = set(rule.hours)
            unpriced = rule_zones - set(price_set.rates)
            if unpriced:
                names = ", ".join(sorted(zone.value for zone in unpriced))
                raise ValueError(f"Cennik {rule.price_set} nie ma stawek dla stref: {names}")
            used_zones |= rule_zones

            for month in rule.months:
                for day_type in rule.days.day_types():
                    if (month, day_type) in rules:
                        raise ValueError(
                            f"Miesiac {month} ({day_type.value}) ma wiecej niz jedna regule"
                        )
                    rules[(month, day_type)] = rule

        uncovered = [
            f"{month} ({day_type.value})"
            for month in MONTHS
            for day_type in DayType
            if (month, day_type) not in rules
        ]
        if uncovered:
            raise ValueError(f"Harmonogram nie obejmuje: {', '.join(uncovered)}")

        undescribed = used_zones - set(self.zones)
        if undescribed:
            names = ", ".join(sorted(zone.value for zone in undescribed))
            raise ValueError(f"Strefy bez nazwy w 'zones': {names}")
        unused = set(self.zones) - used_zones
        if unused:
            names = ", ".join(sorted(zone.value for zone in unused))
            raise ValueError(f"Strefy opisane w 'zones', ale nieuzywane w harmonogramie: {names}")

        self._rules = rules
        return self

    def rule_for(self, month: int, day_type: DayType) -> ScheduleRule:
        return self._rules[(month, day_type)]

    def rate_for(self, rule: ScheduleRule, zone: Zone) -> ZoneRate:
        return self.price_sets[rule.price_set].rates[zone]

    def zone_label(self, zone: Zone) -> str:
        return self.zones.get(zone, ZONE_LABELS_PL[zone])

    def used_zones(self) -> list[Zone]:
        """Strefy taryfy w stalej kolejnosci identyfikatorow."""
        return [zone for zone in Zone if zone in self.zones]


class PricePoint(BaseModel):
    """Cena obowiazujaca w jednej godzinie doby."""

    start: datetime
    hour: int
    energy: float
    distribution: float
    zone: Zone
    #: Nazwa strefy w nomenklaturze taryfy; puste pole - nazwa strefy G13s.
    zone_label: str = ""
    season: Season
    day_type: DayType

    @model_validator(mode="after")
    def _default_zone_label(self) -> PricePoint:
        if not self.zone_label:
            self.zone_label = ZONE_LABELS_PL[self.zone]
        return self

    @computed_field
    @property
    def total(self) -> float:
        return round(self.energy + self.distribution, 6)


class PriceCurve(BaseModel):
    """Krzywa cen na horyzoncie planowania, z rozdzielczoscia jednej godziny."""

    points: list[PricePoint]

    def __len__(self) -> int:
        return len(self.points)

    def __getitem__(self, index: int) -> PricePoint:
        return self.points[index]

    @property
    def start(self) -> datetime:
        return self.points[0].start

    @property
    def end(self) -> datetime:
        """Koniec ostatniej godziny krzywej (wylacznie)."""
        return self.points[-1].start + timedelta(hours=1)

    def totals(self) -> list[float]:
        return [point.total for point in self.points]

    def index_of(self, moment: datetime) -> int:
        """Indeks godziny zawierajacej ``moment``; poza zakresem obcinany do krancow."""
        offset = int((moment - self.start).total_seconds() // 3600)
        return max(0, min(offset, len(self.points) - 1))

    def point_at(self, moment: datetime) -> PricePoint:
        return self.points[self.index_of(moment)]

    def price_at_minute(self, offset_minutes: int) -> PricePoint:
        """Cena dla minuty liczonej od poczatku krzywej."""
        index = max(0, min(offset_minutes // 60, len(self.points) - 1))
        return self.points[index]

    def percentile(self, quantile: float) -> float:
        """Percentyl cen calkowitych (interpolacja liniowa, bez zaleznosci od numpy)."""
        if not self.points:
            raise ValueError("Krzywa cen jest pusta")
        values = sorted(self.totals())
        if len(values) == 1:
            return values[0]
        position = max(0.0, min(1.0, quantile)) * (len(values) - 1)
        lower = int(position)
        upper = min(lower + 1, len(values) - 1)
        weight = position - lower
        return values[lower] * (1.0 - weight) + values[upper] * weight

    def cheapest_hours(self, count: int) -> list[int]:
        """Indeksy ``count`` najtanszych godzin, posortowane chronologicznie."""
        ordered = sorted(range(len(self.points)), key=lambda i: (self.points[i].total, i))
        return sorted(ordered[: max(0, count)])

    def slice_from(self, moment: datetime, hours: int) -> PriceCurve:
        start_index = self.index_of(moment)
        return PriceCurve(points=self.points[start_index : start_index + hours])
