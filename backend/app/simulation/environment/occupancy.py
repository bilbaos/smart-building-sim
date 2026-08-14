"""Model obecnosci domownikow.

Profil dobowy jest losowany deterministycznie na podstawie ziarna i numeru dnia,
dzieki czemu oba porownywane przebiegi (bazowy i zoptymalizowany) widza dokladnie
te same zachowania mieszkancow.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, datetime

from app.simulation.scenario import HouseholdConfig
from app.tariff.calendar import HolidayCalendar, PolishHolidayCalendar, day_type_for
from app.tariff.models import DayType

MINUTES_IN_DAY = 24 * 60
SMALL_DRAW_COUNT = 4
SMALL_DRAW_MINUTES = 3


@dataclass(frozen=True)
class DrawEvent:
    """Pojedynczy rozbior cieplej wody uzytkowej."""

    start_minute: int
    duration_minutes: int
    liters_per_minute: float

    def contains(self, minute_of_day: int) -> bool:
        return self.start_minute <= minute_of_day < self.start_minute + self.duration_minutes


@dataclass(frozen=True)
class DayPlan:
    """Plan jednej doby wygenerowany deterministycznie."""

    day: date
    wake_minute: int
    sleep_minute: int
    away_start_minute: int | None
    away_end_minute: int | None
    draws: tuple[DrawEvent, ...]
    cooking_windows: tuple[tuple[int, int], ...]

    def is_away(self, minute_of_day: int) -> bool:
        if self.away_start_minute is None or self.away_end_minute is None:
            return False
        return self.away_start_minute <= minute_of_day < self.away_end_minute

    def is_awake(self, minute_of_day: int) -> bool:
        return self.wake_minute <= minute_of_day < self.sleep_minute

    def is_cooking(self, minute_of_day: int) -> bool:
        return any(start <= minute_of_day < end for start, end in self.cooking_windows)

    def draw_at(self, minute_of_day: int) -> float:
        return sum(event.liters_per_minute for event in self.draws if event.contains(minute_of_day))


@dataclass(frozen=True)
class OccupancySample:
    """Stan gospodarstwa domowego w danej minucie."""

    timestamp: datetime
    residents: int
    occupants_home: int
    awake: bool
    cooking: bool
    hot_water_draw_l_per_min: float

    @property
    def anyone_home(self) -> bool:
        return self.occupants_home > 0


class OccupancyModel:
    """Generuje profile obecnosci, rozbioru CWU i gotowania."""

    def __init__(
        self,
        household: HouseholdConfig,
        seed: int = 0,
        holiday_calendar: HolidayCalendar | None = None,
    ) -> None:
        self.household = household
        self.seed = seed
        self.calendar: HolidayCalendar = holiday_calendar or PolishHolidayCalendar()
        self._plans: dict[date, DayPlan] = {}

    @staticmethod
    def _minutes(hour: float) -> int:
        return int(round(hour * 60.0))

    @staticmethod
    def _clamp(minute: int) -> int:
        return max(0, min(MINUTES_IN_DAY - 1, minute))

    def _day_rng(self, day: date) -> random.Random:
        return random.Random(self.seed * 1_000_003 + day.toordinal() * 31 + 17)

    def _build_plan(self, day: date) -> DayPlan:
        rng = self._day_rng(day)
        household = self.household
        is_workday = day_type_for(day, self.calendar) is DayType.WORKDAY

        wake = self._clamp(self._minutes(household.wake_hour) + rng.randint(-20, 20))
        sleep = self._clamp(self._minutes(household.sleep_hour) + rng.randint(-30, 30))
        if sleep <= wake + 300:
            sleep = self._clamp(wake + 720)

        away_start: int | None = None
        away_end: int | None = None
        if is_workday:
            away_start = self._clamp(
                self._minutes(household.workday_leave_hour) + rng.randint(-15, 15)
            )
            away_end = self._clamp(
                self._minutes(household.workday_return_hour) + rng.randint(-45, 60)
            )
        elif rng.random() < household.weekend_outing_probability:
            away_start = self._clamp(
                self._minutes(household.weekend_leave_hour) + rng.randint(-60, 60)
            )
            away_end = self._clamp(
                self._minutes(household.weekend_return_hour) + rng.randint(-45, 90)
            )
        if away_start is not None and away_end is not None and away_end <= away_start:
            away_end = self._clamp(away_start + 120)

        draws = self._build_draws(day, rng, wake, sleep, away_start, away_end)
        cooking = self._build_cooking(rng, wake, away_end, is_workday)

        return DayPlan(
            day=day,
            wake_minute=wake,
            sleep_minute=sleep,
            away_start_minute=away_start,
            away_end_minute=away_end,
            draws=draws,
            cooking_windows=cooking,
        )

    def _build_draws(
        self,
        day: date,
        rng: random.Random,
        wake: int,
        sleep: int,
        away_start: int | None,
        away_end: int | None,
    ) -> tuple[DrawEvent, ...]:
        household = self.household
        events: list[DrawEvent] = []

        morning_limit = away_start if away_start is not None else wake + 180
        for index in range(household.residents):
            takes_morning_shower = rng.random() < 0.65
            if takes_morning_shower and morning_limit - wake > household.shower_minutes + 10:
                start = rng.randint(wake, max(wake, morning_limit - household.shower_minutes - 5))
            else:
                evening_start = max(wake, (away_end or wake) + 60, sleep - 240)
                start = rng.randint(
                    min(evening_start, sleep - household.shower_minutes - 5),
                    max(evening_start, sleep - household.shower_minutes - 5),
                )
            events.append(
                DrawEvent(
                    start_minute=self._clamp(start + index * 2),
                    duration_minutes=household.shower_minutes,
                    liters_per_minute=household.shower_liters_per_minute,
                )
            )

        shower_liters = sum(event.duration_minutes * event.liters_per_minute for event in events)
        remaining = max(0.0, household.daily_hot_water_l - shower_liters)
        if remaining > 0.0:
            per_event = remaining / (SMALL_DRAW_COUNT * SMALL_DRAW_MINUTES)
            for _ in range(SMALL_DRAW_COUNT):
                minute = rng.randint(wake, max(wake + 1, sleep - SMALL_DRAW_MINUTES))
                if (
                    away_start is not None
                    and away_end is not None
                    and away_start <= minute < away_end
                ):
                    # Drobne pobory nie moga wypadac w godzinach nieobecnosci domownikow.
                    minute = self._clamp(away_end + rng.randint(0, 120))
                events.append(
                    DrawEvent(
                        start_minute=self._clamp(minute),
                        duration_minutes=SMALL_DRAW_MINUTES,
                        liters_per_minute=per_event,
                    )
                )

        return tuple(sorted(events, key=lambda item: item.start_minute))

    def _build_cooking(
        self,
        rng: random.Random,
        wake: int,
        away_end: int | None,
        is_workday: bool,
    ) -> tuple[tuple[int, int], ...]:
        windows: list[tuple[int, int]] = []
        breakfast_start = self._clamp(wake + rng.randint(10, 40))
        windows.append((breakfast_start, self._clamp(breakfast_start + 20)))

        dinner_anchor = (away_end if away_end is not None else self._minutes(12.0)) + rng.randint(
            30, 120
        )
        dinner_start = self._clamp(dinner_anchor)
        windows.append((dinner_start, self._clamp(dinner_start + 45)))

        if not is_workday:
            lunch_start = self._clamp(self._minutes(13.0) + rng.randint(-45, 45))
            windows.append((lunch_start, self._clamp(lunch_start + 35)))

        return tuple(sorted(windows))

    def plan_for(self, day: date) -> DayPlan:
        if day not in self._plans:
            self._plans[day] = self._build_plan(day)
        return self._plans[day]

    def sample(self, moment: datetime) -> OccupancySample:
        plan = self.plan_for(moment.date())
        minute_of_day = moment.hour * 60 + moment.minute
        away = plan.is_away(minute_of_day)
        awake = plan.is_awake(minute_of_day)
        occupants_home = 0 if away else self.household.residents
        draw = 0.0 if away else plan.draw_at(minute_of_day)
        cooking = (not away) and plan.is_cooking(minute_of_day)
        return OccupancySample(
            timestamp=moment,
            residents=self.household.residents,
            occupants_home=occupants_home,
            awake=awake,
            cooking=cooking,
            hot_water_draw_l_per_min=draw,
        )
