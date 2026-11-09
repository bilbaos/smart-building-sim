"""Modele danych taryfy.

Konwencje jednostek obowiazujace w calym projekcie:

* moc          - kW
* energia      - kWh
* cena         - PLN/kWh (brutto, jesli ``prices_include_vat`` jest ustawione)
* temperatura  - stopnie Celsjusza
* czas         - naiwny ``datetime`` w czasie lokalnym budynku (Europe/Warsaw)
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator, model_validator

HOURS_IN_DAY = 24
AVERAGE_DAYS_IN_MONTH = 30.4375


class Season(StrEnum):
    """Sezon taryfowy. Zima: 1.10-31.03, lato: 1.04-30.09."""

    WINTER = "winter"
    SUMMER = "summer"


class DayType(StrEnum):
    """Rodzaj doby. Dzien wolny to sobota, niedziela i swieto ustawowe."""

    WORKDAY = "workday"
    HOLIDAY = "holiday"


class PriceSetKey(StrEnum):
    """Klucz jednego z czterech zestawow cenowych oferty G13s."""

    WINTER_WORKDAY = "winter_workday"
    WINTER_HOLIDAY = "winter_holiday"
    SUMMER_WORKDAY = "summer_workday"
    SUMMER_HOLIDAY = "summer_holiday"

    @classmethod
    def of(cls, season: Season, day_type: DayType) -> PriceSetKey:
        return cls(f"{season.value}_{day_type.value}")

    @property
    def season(self) -> Season:
        return Season(self.value.split("_", 1)[0])

    @property
    def day_type(self) -> DayType:
        return DayType(self.value.split("_", 1)[1])


class Zone(StrEnum):
    """Strefa taryfy.

    Identyfikatory pochodza z G13s, ale wspoldziela je wszystkie taryfy: kazda nadaje
    im wlasne etykiety (``TariffDefinition.zone_labels``). W dni robocze ``day_peak``
    oznacza strefe najdrozsza, a ``night`` i ``day_offpeak`` - strefy tansze, dzieki
    czemu udzial energii kupionej w tanich strefach jest porownywalny miedzy taryfami.
    """

    NIGHT = "night"
    DAY_OFFPEAK = "day_offpeak"
    DAY_PEAK = "day_peak"


#: Etykiety stref G13s - domyslne dla taryf, ktore nie definiuja wlasnych.
ZONE_LABELS_PL: dict[Zone, str] = {
    Zone.NIGHT: "nocna",
    Zone.DAY_OFFPEAK: "dzienna pozaszczytowa",
    Zone.DAY_PEAK: "dzienna szczytowa",
}


class SeasonWindow(BaseModel):
    """Granice sezonu letniego zapisane jako ``MM-DD``."""

    summer_start: str = "04-01"
    summer_end: str = "09-30"

    @field_validator("summer_start", "summer_end")
    @classmethod
    def _validate_month_day(cls, value: str) -> str:
        parts = value.split("-")
        if len(parts) != 2:
            raise ValueError(f"Oczekiwano formatu MM-DD, otrzymano {value!r}")
        month, day = int(parts[0]), int(parts[1])
        if not 1 <= month <= 12 or not 1 <= day <= 31:
            raise ValueError(f"Niepoprawna data sezonu: {value!r}")
        return value

    @staticmethod
    def _as_tuple(value: str) -> tuple[int, int]:
        month, day = value.split("-")
        return int(month), int(day)

    def season_for(self, day: date) -> Season:
        start = self._as_tuple(self.summer_start)
        end = self._as_tuple(self.summer_end)
        current = (day.month, day.day)
        if start <= end:
            in_summer = start <= current <= end
        else:  # okno przechodzace przez przelom roku
            in_summer = current >= start or current <= end
        return Season.SUMMER if in_summer else Season.WINTER


class FixedFees(BaseModel):
    """Miesieczne oplaty stale (netto/brutto zgodnie z konwencja taryfy)."""

    network_fixed_monthly: float = 0.0
    subscription_monthly: float = 0.0
    trade_monthly: float = 0.0

    @computed_field
    @property
    def total_monthly(self) -> float:
        return round(self.network_fixed_monthly + self.subscription_monthly + self.trade_monthly, 4)

    def for_duration(self, duration: timedelta) -> float:
        """Oplaty stale rozliczone pro rata na dlugosc symulacji."""
        days = duration.total_seconds() / 86400.0
        return self.total_monthly * days / AVERAGE_DAYS_IN_MONTH


MONTHS = range(1, 13)


def _check_schedule_length(name: str, schedule: list[Zone]) -> None:
    if len(schedule) != HOURS_IN_DAY:
        raise ValueError(
            f"Harmonogram stref {name} musi miec {HOURS_IN_DAY} pozycji, ma {len(schedule)}"
        )


def _check_zones_priced(key: PriceSetKey, used: set[Zone], priced: dict[Zone, float]) -> None:
    missing = used - set(priced)
    if missing:
        names = ", ".join(sorted(zone.value for zone in missing))
        raise ValueError(f"Zestaw {key.value} nie definiuje stawek dla stref: {names}")


class DistributionModel(BaseModel):
    """Warstwa dystrybucyjna: harmonogram stref w dobie i stawki zmienne.

    Strefe godziny wyznacza pierwszy pasujacy harmonogram:

    1. ``price_set_zone_schedule`` - dla zestawu cen (np. caly weekend w strefie
       taniej w PGE G12w),
    2. ``monthly_zone_schedule`` - dla miesiaca (np. Enea G13active, w ktorej
       godziny stref zmieniaja sie co miesiac),
    3. ``zone_schedule`` - dla sezonu (TAURON G13s).
    """

    zone_schedule: dict[Season, list[Zone]] = Field(default_factory=dict)
    price_set_zone_schedule: dict[PriceSetKey, list[Zone]] = Field(default_factory=dict)
    monthly_zone_schedule: dict[int, list[Zone]] = Field(default_factory=dict)
    rates: dict[PriceSetKey, dict[Zone, float]]

    @model_validator(mode="after")
    def _validate_schedules(self) -> DistributionModel:
        for season, schedule in self.zone_schedule.items():
            _check_schedule_length(f"dla sezonu {season.value}", schedule)
        for key, schedule in self.price_set_zone_schedule.items():
            _check_schedule_length(f"dla zestawu {key.value}", schedule)
        for month, schedule in self.monthly_zone_schedule.items():
            if month not in MONTHS:
                raise ValueError(f"Niepoprawny miesiac harmonogramu stref: {month}")
            _check_schedule_length(f"dla miesiaca {month}", schedule)

        if set(self.monthly_zone_schedule) != set(MONTHS):
            for season in Season:
                if season not in self.zone_schedule:
                    raise ValueError(f"Brak harmonogramu stref dla sezonu {season.value}")

        for key in PriceSetKey:
            if key not in self.rates:
                raise ValueError(f"Brak stawek dystrybucyjnych dla zestawu {key.value}")
            _check_zones_priced(key, self.zones_for_price_set(key), self.rates[key])
        return self

    def zones_for_price_set(self, key: PriceSetKey) -> set[Zone]:
        """Strefy, ktore moga wystapic w dniu rozliczanym zestawem ``key``.

        Harmonogram miesieczny nie zna granic sezonu, wiec jego strefy licza sie
        do kazdego zestawu.
        """
        if key in self.price_set_zone_schedule:
            return set(self.price_set_zone_schedule[key])
        used = set(self.zone_schedule.get(key.season, []))
        for schedule in self.monthly_zone_schedule.values():
            used.update(schedule)
        return used

    def zone_for(self, key: PriceSetKey, month: int, hour: int) -> Zone:
        hour %= HOURS_IN_DAY
        if key in self.price_set_zone_schedule:
            return self.price_set_zone_schedule[key][hour]
        if month in self.monthly_zone_schedule:
            return self.monthly_zone_schedule[month][hour]
        return self.zone_schedule[key.season][hour]

    def rate_at(self, key: PriceSetKey, zone: Zone) -> float:
        return self.rates[key][zone]


class TariffDefinition(BaseModel):
    """Kompletna definicja taryfy wczytywana z pliku JSON.

    Ceny energii podaje sie na jeden z dwoch sposobow: ``energy_prices`` - 24 stawki
    godzinowe na zestaw (TAURON G13s), albo ``energy_zone_prices`` - stawka na strefe,
    gdy cena sprzedawcy wynika wprost ze strefy, a godziny stref zmieniaja sie co
    miesiac (Enea G13active).
    """

    model_config = ConfigDict(populate_by_name=True)

    id: str
    name: str
    description: str = ""
    currency: str = "PLN"
    prices_include_vat: bool = True
    co2_intensity_kg_per_kwh: float = 0.65
    feed_in_price_pln_per_kwh: float = 0.0
    season: SeasonWindow = Field(default_factory=SeasonWindow)
    energy_prices: dict[PriceSetKey, list[float]] = Field(default_factory=dict)
    energy_zone_prices: dict[PriceSetKey, dict[Zone, float]] = Field(default_factory=dict)
    distribution: DistributionModel
    fixed_fees: FixedFees = Field(default_factory=FixedFees)
    zone_labels: dict[Zone, str] = Field(default_factory=lambda: dict(ZONE_LABELS_PL))

    @field_validator("energy_prices")
    @classmethod
    def _validate_energy_prices(
        cls, value: dict[PriceSetKey, list[float]]
    ) -> dict[PriceSetKey, list[float]]:
        if not value:
            return value
        for key in PriceSetKey:
            if key not in value:
                raise ValueError(f"Brak cen energii dla zestawu {key.value}")
            if len(value[key]) != HOURS_IN_DAY:
                raise ValueError(
                    f"Zestaw {key.value} musi zawierac {HOURS_IN_DAY} stawek godzinowych, "
                    f"zawiera {len(value[key])}"
                )
            if any(price < 0 for price in value[key]):
                raise ValueError(f"Zestaw {key.value} zawiera ujemna stawke energii")
        return value

    @field_validator("zone_labels")
    @classmethod
    def _complete_zone_labels(cls, value: dict[Zone, str]) -> dict[Zone, str]:
        return {**ZONE_LABELS_PL, **value}

    @model_validator(mode="after")
    def _validate_energy_zone_prices(self) -> TariffDefinition:
        if bool(self.energy_prices) == bool(self.energy_zone_prices):
            raise ValueError(
                "Ceny energii podaje sie dokladnie jednym polem: "
                "energy_prices (godzinowo) albo energy_zone_prices (wg stref)"
            )
        if not self.energy_zone_prices:
            return self
        for key in PriceSetKey:
            if key not in self.energy_zone_prices:
                raise ValueError(f"Brak cen energii dla zestawu {key.value}")
            prices = self.energy_zone_prices[key]
            if any(price < 0 for price in prices.values()):
                raise ValueError(f"Zestaw {key.value} zawiera ujemna stawke energii")
            _check_zones_priced(key, self.distribution.zones_for_price_set(key), prices)
        return self

    def energy_price_at(self, key: PriceSetKey, hour: int, zone: Zone) -> float:
        if self.energy_zone_prices:
            return self.energy_zone_prices[key][zone]
        return self.energy_prices[key][hour % HOURS_IN_DAY]

    def zone_label(self, zone: Zone) -> str:
        return self.zone_labels[zone]


class PricePoint(BaseModel):
    """Cena obowiazujaca w jednej godzinie doby."""

    start: datetime
    hour: int
    energy: float
    distribution: float
    zone: Zone
    #: Nazwa strefy w nomenklaturze taryfy; puste pole - etykieta G13s.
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
