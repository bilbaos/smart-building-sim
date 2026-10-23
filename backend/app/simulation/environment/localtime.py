"""Czas lokalny budynku.

Cala symulacja operuje na naiwnym ``datetime`` w czasie urzedowym budynku, bo w nim
zdefiniowane sa strefy taryfy i plan dnia domownikow. Model sloneczny i dane Open-Meteo
potrzebuja jednak przesuniecia wzgledem UTC, ktore w Polsce zmienia sie dwa razy w roku
(CET zima, CEST lato). Stale przesuniecie +1 h przesuwaloby latem Slonce, a z nim
produkcje PV i zyski przez okna, o godzine wzgledem stref taryfowych.

Uproszczenie: doba symulacji ma zawsze 24 godziny. W dniu zmiany czasu na zimowy
powtorzona godzina 2:00-3:00 jest liczona raz, a w dniu zmiany na letni nieistniejaca
godzina jest symulowana z przesunieciem sprzed zmiany.
"""

from __future__ import annotations

from datetime import UTC, datetime
from functools import lru_cache
from zoneinfo import ZoneInfo

DEFAULT_TIMEZONE = "Europe/Warsaw"


@lru_cache(maxsize=8)
def zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def utc_offset_hours(moment: datetime, timezone: str) -> float:
    """Przesuniecie czasu lokalnego wzgledem UTC (w godzinach) w danej chwili."""
    offset = moment.replace(tzinfo=zone(timezone)).utcoffset()
    return offset.total_seconds() / 3600.0 if offset is not None else 0.0


def local_from_utc(moment_utc: datetime, timezone: str) -> datetime:
    """Zamienia naiwny znacznik UTC na naiwny czas lokalny."""
    return moment_utc.replace(tzinfo=UTC).astimezone(zone(timezone)).replace(tzinfo=None)


def utc_from_local(moment: datetime, timezone: str) -> datetime:
    """Zamienia naiwny czas lokalny na naiwny znacznik UTC."""
    return moment.replace(tzinfo=zone(timezone)).astimezone(UTC).replace(tzinfo=None)
