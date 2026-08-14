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
    """Strefa dystrybucyjna. Zbior obejmuje wszystkie obslugiwane taryfy."""

    NIGHT = "night"
    DAY_OFFPEAK = "day_offpeak"
    DAY_PEAK = "day_peak"
    CHEAP = "cheap"
    EXPENSIVE = "expensive"
    FLAT = "flat"


ZONE_LABELS_PL: dict[Zone, str] = {
    Zone.NIGHT: "nocna",
    Zone.DAY_OFFPEAK: "dzienna pozaszczytowa",
    Zone.DAY_PEAK: "dzienna szczytowa",
    Zone.CHEAP: "tania",
    Zone.EXPENSIVE: "droga",
    Zone.FLAT: "jednostrefowa",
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


class DistributionModel(BaseModel):
    """Warstwa dystrybucyjna: harmonogram stref w dobie i stawki zmienne."""

    zone_schedule: dict[Season, list[Zone]]
    rates: dict[PriceSetKey, dict[Zone, float]]

    @field_validator("zone_schedule")
    @classmethod
    def _validate_schedule(cls, value: dict[Season, list[Zone]]) -> dict[Season, list[Zone]]:
        for season in Season:
            if season not in value:
                raise ValueError(f"Brak harmonogramu stref dla sezonu {season.value}")
            if len(value[season]) != HOURS_IN_DAY:
                raise ValueError(
                    f"Harmonogram stref dla {season.value} musi miec {HOURS_IN_DAY} pozycji, "
                    f"ma {len(value[season])}"
                )
        return value

    @model_validator(mode="after")
    def _validate_rates_cover_zones(self) -> DistributionModel:
        for key in PriceSetKey:
            if key not in self.rates:
                raise ValueError(f"Brak stawek dystrybucyjnych dla zestawu {key.value}")
        for season, schedule in self.zone_schedule.items():
            used = set(schedule)
            for key in PriceSetKey:
                if key.season is not season:
                    continue
                missing = used - set(self.rates[key])
                if missing:
                    names = ", ".join(sorted(zone.value for zone in missing))
                    raise ValueError(f"Zestaw {key.value} nie definiuje stawek dla stref: {names}")
        return self

    def zone_at(self, season: Season, hour: int) -> Zone:
        return self.zone_schedule[season][hour % HOURS_IN_DAY]

    def rate_at(self, key: PriceSetKey, zone: Zone) -> float:
        return self.rates[key][zone]


class TariffDefinition(BaseModel):
    """Kompletna definicja taryfy wczytywana z pliku JSON."""

    model_config = ConfigDict(populate_by_name=True)

    id: str
    name: str
    description: str = ""
    currency: str = "PLN"
    prices_include_vat: bool = True
    co2_intensity_kg_per_kwh: float = 0.65
    feed_in_price_pln_per_kwh: float = 0.0
    season: SeasonWindow = Field(default_factory=SeasonWindow)
    energy_prices: dict[PriceSetKey, list[float]]
    distribution: DistributionModel
    fixed_fees: FixedFees = Field(default_factory=FixedFees)

    @field_validator("energy_prices")
    @classmethod
    def _validate_energy_prices(
        cls, value: dict[PriceSetKey, list[float]]
    ) -> dict[PriceSetKey, list[float]]:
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

    def energy_price_at(self, key: PriceSetKey, hour: int) -> float:
        return self.energy_prices[key][hour % HOURS_IN_DAY]


class PricePoint(BaseModel):
    """Cena obowiazujaca w jednej godzinie doby."""

    start: datetime
    hour: int
    energy: float
    distribution: float
    zone: Zone
    season: Season
    day_type: DayType

    @computed_field
    @property
    def total(self) -> float:
        return round(self.energy + self.distribution, 6)

    @computed_field
    @property
    def zone_label(self) -> str:
        return ZONE_LABELS_PL[self.zone]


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
