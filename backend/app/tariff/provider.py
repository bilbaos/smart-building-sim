"""Dostawca cen - jedyne zrodlo prawdy o taryfie dla symulatora, optymalizatora i API."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

from app.tariff.calendar import HolidayCalendar, PolishHolidayCalendar, day_type_for
from app.tariff.models import (
    DayType,
    PriceCurve,
    PricePoint,
    Season,
    TariffDefinition,
    Zone,
)


class TariffProvider:
    """Zwraca ceny godzinowe dla dowolnego momentu w czasie."""

    def __init__(
        self,
        definition: TariffDefinition,
        holiday_calendar: HolidayCalendar | None = None,
        *,
        version_id: int | None = None,
        version: int | None = None,
    ) -> None:
        self.definition = definition
        self.calendar: HolidayCalendar = holiday_calendar or PolishHolidayCalendar()
        # Wersja cennika w bazie; None - definicja wczytana wprost z pliku.
        self.version_id = version_id
        self.version = version

    @classmethod
    def from_file(
        cls, path: Path | str, holiday_calendar: HolidayCalendar | None = None
    ) -> TariffProvider:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(TariffDefinition.model_validate(raw), holiday_calendar)

    @property
    def id(self) -> str:
        return self.definition.id

    @property
    def name(self) -> str:
        return self.definition.name

    def classify(self, day: date) -> tuple[Season, DayType]:
        return Season.of_month(day.month), day_type_for(day, self.calendar)

    def price_at(self, moment: datetime) -> PricePoint:
        """Cena godziny zawierajacej ``moment`` (minuty i sekundy sa obcinane)."""
        season, day_type = self.classify(moment.date())
        rule = self.definition.rule_for(moment.month, day_type)
        zone = rule.zone_at(moment.hour)
        rate = self.definition.rate_for(rule, zone)
        return PricePoint(
            start=moment.replace(minute=0, second=0, microsecond=0),
            hour=moment.hour,
            energy=rate.energy,
            distribution=rate.distribution,
            zone=zone,
            zone_label=self.definition.zone_label(zone),
            season=season,
            day_type=day_type,
        )

    def curve(self, start: datetime, hours: int) -> PriceCurve:
        """Krzywa ``hours`` kolejnych godzin, poczynajac od godziny zawierajacej ``start``."""
        if hours <= 0:
            raise ValueError("Horyzont krzywej cen musi byc dodatni")
        anchor = start.replace(minute=0, second=0, microsecond=0)
        points = [self.price_at(anchor + timedelta(hours=offset)) for offset in range(hours)]
        return PriceCurve(points=points)

    def daily_curve(self, day: date) -> PriceCurve:
        return self.curve(datetime(day.year, day.month, day.day), 24)

    def fixed_fee_for_period(self, start: datetime, end: datetime) -> float:
        """Oplaty stale rozliczone proporcjonalnie do dlugosci symulacji."""
        return self.definition.fixed_fees.for_duration(end - start)

    def feed_in_price(self) -> float:
        return self.definition.feed_in_price_pln_per_kwh

    def co2_intensity(self) -> float:
        return self.definition.co2_intensity_kg_per_kwh

    def zone_label(self, zone: Zone) -> str:
        return self.definition.zone_label(zone)
