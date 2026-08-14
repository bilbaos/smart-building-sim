"""Kalendarz dni wolnych w Polsce.

Rozroznienie dnia roboczego od wolnego decyduje o wyborze zestawu cenowego,
wiec musi byc dokladne rowniez dla swiat ruchomych. Modul liczy je samodzielnie
(algorytm Meeusa/Jonesa/Butchera), a jesli w srodowisku dostepna jest biblioteka
``holidays``, korzysta z niej jako zrodla nadrzednego.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Protocol

from app.tariff.models import DayType

SATURDAY = 5
SUNDAY = 6


def easter_sunday(year: int) -> date:
    """Niedziela Wielkanocna wg algorytmu Meeusa/Jonesa/Butchera (kalendarz gregorianski)."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    lunar = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * lunar) // 451
    month = (h + lunar - 7 * m + 114) // 31
    day = ((h + lunar - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def polish_holidays(year: int) -> frozenset[date]:
    """Dni ustawowo wolne od pracy w Polsce w podanym roku."""
    easter = easter_sunday(year)
    return frozenset(
        {
            date(year, 1, 1),  # Nowy Rok
            date(year, 1, 6),  # Trzech Kroli
            easter,  # Niedziela Wielkanocna
            easter + timedelta(days=1),  # Poniedzialek Wielkanocny
            date(year, 5, 1),  # Swieto Pracy
            date(year, 5, 3),  # Swieto Konstytucji 3 Maja
            easter + timedelta(days=49),  # Zielone Swiatki
            easter + timedelta(days=60),  # Boze Cialo
            date(year, 8, 15),  # Wniebowziecie NMP
            date(year, 11, 1),  # Wszystkich Swietych
            date(year, 11, 11),  # Narodowe Swieto Niepodleglosci
            date(year, 12, 25),  # Boze Narodzenie
            date(year, 12, 26),  # Drugi dzien Bozego Narodzenia
        }
    )


class HolidayCalendar(Protocol):
    """Interfejs pozwalajacy podmienic kalendarz w testach."""

    def is_holiday(self, day: date) -> bool: ...


class PolishHolidayCalendar:
    """Kalendarz swiat polskich z pamiecia podreczna per rok."""

    def __init__(self, *, prefer_library: bool = True) -> None:
        self._prefer_library = prefer_library
        self._cache: dict[int, frozenset[date]] = {}

    def _load_year(self, year: int) -> frozenset[date]:
        if self._prefer_library:
            try:
                import holidays as holidays_lib
            except ImportError:
                pass
            else:
                try:
                    country = holidays_lib.country_holidays("PL", years=year)
                    days = frozenset(country.keys())
                    if days:
                        return days
                # Awaria biblioteki nie moze zatrzymac symulacji - jest wbudowany kalendarz.
                except Exception:  # pragma: no cover
                    pass
        return polish_holidays(year)

    def holidays_for_year(self, year: int) -> frozenset[date]:
        if year not in self._cache:
            self._cache[year] = self._load_year(year)
        return self._cache[year]

    def is_holiday(self, day: date) -> bool:
        return day in self.holidays_for_year(day.year)


class FixedHolidayCalendar:
    """Kalendarz o jawnie podanym zbiorze dat - uzywany w testach jednostkowych."""

    def __init__(self, days: set[date] | None = None) -> None:
        self._days = set(days or set())

    def is_holiday(self, day: date) -> bool:
        return day in self._days


def day_type_for(day: date, calendar: HolidayCalendar) -> DayType:
    """Sobota, niedziela i swieto ustawowe to dzien wolny, pozostale to dni robocze."""
    if day.weekday() in (SATURDAY, SUNDAY) or calendar.is_holiday(day):
        return DayType.HOLIDAY
    return DayType.WORKDAY
