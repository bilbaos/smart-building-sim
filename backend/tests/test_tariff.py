"""Testy modelu taryfy: sezony, typy dni, granice stref i skladniki ceny.

Blad w klasyfikacji godziny przenosi sie na caly wynik pracy - cena godzinowa jest
podstawa zarowno rozliczenia, jak i decyzji planera. Dlatego granice stref sa
sprawdzane co godzine doby, a nie tylko w pojedynczych punktach.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from app.tariff.models import DayType, Season, Zone
from app.tariff.provider import TariffProvider
from app.tariff.registry import TARIFF_ID, TariffRegistry

WINTER_WORKDAY = date(2026, 1, 12)
SUMMER_WORKDAY = date(2026, 8, 7)
SUMMER_SATURDAY = date(2026, 8, 8)
CHRISTMAS = date(2026, 12, 25)


def test_registry_holds_only_g13s(tariff_registry: TariffRegistry) -> None:
    """Symulator rozlicza wylacznie taryfe G13s - inne pliki nie powinny sie pojawic."""
    assert tariff_registry.ids() == [TARIFF_ID]
    assert tariff_registry.default().id == TARIFF_ID


WINTER_SATURDAY = date(2026, 1, 17)


@pytest.mark.parametrize(
    ("day", "hour", "energy", "distribution"),
    [
        (WINTER_WORKDAY, 8, 0.8723, 0.4098),
        (WINTER_WORKDAY, 12, 0.6827, 0.2459),
        (WINTER_WORKDAY, 23, 0.6089, 0.1346),
        (WINTER_SATURDAY, 8, 0.5258, 0.2411),
        (WINTER_SATURDAY, 12, 0.4121, 0.1476),
        (WINTER_SATURDAY, 3, 0.6089, 0.1346),
        (SUMMER_WORKDAY, 8, 0.8723, 0.3496),
        (SUMMER_WORKDAY, 12, 0.3383, 0.1230),
        (SUMMER_WORKDAY, 22, 0.6212, 0.1346),
        (SUMMER_SATURDAY, 18, 0.3526, 0.1446),
        (SUMMER_SATURDAY, 12, 0.1390, 0.0492),
        (SUMMER_SATURDAY, 2, 0.6212, 0.1346),
    ],
)
def test_rates_match_the_tauron_price_list(
    tariff: TariffProvider, day: date, hour: int, energy: float, distribution: float
) -> None:
    """Stawki brutto z materialu TAURON 'Tanie godziny - jak dziala taryfa G13s' (08/2026)."""
    point = tariff.price_at(datetime(day.year, day.month, day.day, hour))

    assert point.energy == pytest.approx(energy)
    assert point.distribution == pytest.approx(distribution)


def test_season_boundaries(tariff: TariffProvider) -> None:
    """Sezon letni obejmuje kwiecien-wrzesien wlacznie, zgodnie z definicja taryfy."""
    assert tariff.classify(date(2026, 3, 31))[0] is Season.WINTER
    assert tariff.classify(date(2026, 4, 1))[0] is Season.SUMMER
    assert tariff.classify(date(2026, 9, 30))[0] is Season.SUMMER
    assert tariff.classify(date(2026, 10, 1))[0] is Season.WINTER


def test_day_type_classification(tariff: TariffProvider) -> None:
    """Dzien wolny to sobota, niedziela oraz swieto ustawowe wypadajace w tygodniu."""
    assert tariff.classify(SUMMER_WORKDAY)[1] is DayType.WORKDAY
    assert tariff.classify(SUMMER_SATURDAY)[1] is DayType.HOLIDAY
    # Boze Narodzenie 2026 wypada w piatek, a mimo to jest dniem wolnym.
    assert CHRISTMAS.weekday() == 4
    assert tariff.classify(CHRISTMAS)[1] is DayType.HOLIDAY


@pytest.mark.parametrize(
    ("hour", "expected"),
    [
        (0, Zone.NIGHT),
        (6, Zone.NIGHT),
        (7, Zone.DAY_PEAK),
        (9, Zone.DAY_PEAK),
        (10, Zone.DAY_OFFPEAK),
        (14, Zone.DAY_OFFPEAK),
        (15, Zone.DAY_PEAK),
        (20, Zone.DAY_PEAK),
        (21, Zone.NIGHT),
        (23, Zone.NIGHT),
    ],
)
def test_winter_zone_boundaries(tariff: TariffProvider, hour: int, expected: Zone) -> None:
    moment = datetime.combine(WINTER_WORKDAY, datetime.min.time()) + timedelta(hours=hour)
    assert tariff.price_at(moment).zone is expected


def test_summer_offpeak_window_is_longer(tariff: TariffProvider) -> None:
    """Latem tania strefa dzienna jest szersza - to podstawa oszczednosci w tej porze roku."""
    day = datetime.combine(SUMMER_WORKDAY, datetime.min.time())
    zones = [tariff.price_at(day + timedelta(hours=hour)).zone for hour in range(24)]
    assert zones.count(Zone.DAY_OFFPEAK) > 6

    winter_day = datetime.combine(WINTER_WORKDAY, datetime.min.time())
    winter_zones = [tariff.price_at(winter_day + timedelta(hours=hour)).zone for hour in range(24)]
    assert zones.count(Zone.DAY_OFFPEAK) > winter_zones.count(Zone.DAY_OFFPEAK)


def test_price_components_are_consistent(tariff: TariffProvider) -> None:
    point = tariff.price_at(datetime.combine(WINTER_WORKDAY, datetime.min.time()))
    assert point.energy > 0.0
    assert point.distribution > 0.0
    assert point.total == pytest.approx(point.energy + point.distribution)


def test_night_is_cheaper_than_peak(tariff: TariffProvider) -> None:
    day = datetime.combine(WINTER_WORKDAY, datetime.min.time())
    night = tariff.price_at(day + timedelta(hours=3)).total
    peak = tariff.price_at(day + timedelta(hours=19)).total
    assert night < peak


def test_holiday_prices_are_lower_than_workday(tariff: TariffProvider) -> None:
    workday = tariff.price_at(datetime(2026, 1, 12, 19)).total
    holiday = tariff.price_at(datetime(2026, 1, 11, 19)).total
    assert holiday < workday


def test_curve_covers_requested_horizon(tariff: TariffProvider) -> None:
    start = datetime(2026, 1, 12, 5)
    curve = tariff.curve(start, 36)
    assert len(curve) == 36
    assert curve.start == start
    assert curve.end == start + timedelta(hours=36)
    assert curve.point_at(start + timedelta(minutes=30)).total == curve.points[0].total


def test_curve_percentile_orders_prices(tariff: TariffProvider) -> None:
    curve = tariff.curve(datetime(2026, 1, 12, 0), 24)
    assert curve.percentile(0.1) <= curve.percentile(0.5) <= curve.percentile(0.9)
    assert min(curve.totals()) <= curve.percentile(0.1)


def test_fixed_fee_scales_with_period(tariff: TariffProvider) -> None:
    start = datetime(2026, 1, 1)
    week = tariff.fixed_fee_for_period(start, start + timedelta(days=7))
    month = tariff.fixed_fee_for_period(start, start + timedelta(days=28))
    assert week > 0.0
    assert month == pytest.approx(week * 4.0, rel=0.05)


@pytest.mark.parametrize(
    ("hour", "expected"),
    [
        (6, Zone.NIGHT),
        (7, Zone.DAY_PEAK),
        (8, Zone.DAY_PEAK),
        (9, Zone.DAY_OFFPEAK),
        (16, Zone.DAY_OFFPEAK),
        (17, Zone.DAY_PEAK),
        (20, Zone.DAY_PEAK),
        (21, Zone.NIGHT),
    ],
)
def test_summer_zone_boundaries(tariff: TariffProvider, hour: int, expected: Zone) -> None:
    moment = datetime.combine(SUMMER_WORKDAY, datetime.min.time()) + timedelta(hours=hour)
    assert tariff.price_at(moment).zone is expected
