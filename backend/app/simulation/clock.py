"""Zegar symulacji o stalym kroku.

Krok domyslny wynosi jedna minute. Przy stalej czasowej budynku rzedu kilkudziesieciu
godzin taki krok gwarantuje stabilnosc calkowania modelu RC z duzym zapasem, a
jednoczesnie pozwala wiernie odwzorowac krotkie fazy cykli urzadzen AGD.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta


@dataclass
class SimClock:
    """Zegar krokowy z informacja o postepie symulacji."""

    start: datetime
    end: datetime
    step_minutes: int = 1
    current: datetime = field(init=False)

    def __post_init__(self) -> None:
        if self.step_minutes <= 0:
            raise ValueError("Krok symulacji musi byc dodatni")
        if self.end <= self.start:
            raise ValueError("Koniec symulacji musi byc pozniejszy niz poczatek")
        self.current = self.start

    @property
    def step(self) -> timedelta:
        return timedelta(minutes=self.step_minutes)

    @property
    def step_hours(self) -> float:
        return self.step_minutes / 60.0

    @property
    def duration(self) -> timedelta:
        return self.end - self.start

    @property
    def total_steps(self) -> int:
        return int(math.ceil(self.duration.total_seconds() / (self.step_minutes * 60.0)))

    @property
    def elapsed_steps(self) -> int:
        return int((self.current - self.start).total_seconds() // (self.step_minutes * 60.0))

    @property
    def finished(self) -> bool:
        return self.current >= self.end

    @property
    def progress(self) -> float:
        total = self.total_steps
        if total <= 0:
            return 1.0
        return max(0.0, min(1.0, self.elapsed_steps / total))

    def tick(self) -> datetime:
        """Przesuwa zegar o jeden krok i zwraca nowy czas biezacy."""
        self.current = self.current + self.step
        return self.current

    def reset(self) -> None:
        self.current = self.start

    def __iter__(self) -> Iterator[datetime]:
        """Iteruje po kolejnych znacznikach czasu, nie modyfikujac stanu zegara."""
        moment = self.start
        while moment < self.end:
            yield moment
            moment = moment + self.step
