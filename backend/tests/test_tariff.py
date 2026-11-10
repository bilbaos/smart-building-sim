"""Testy modelu taryfy: sezony, typy dni, granice stref i skladniki ceny.

Blad w klasyfikacji godziny przenosi sie na caly wynik pracy - cena godzinowa jest
podstawa zarowno rozliczenia, jak i decyzji planera. Dlatego granice stref sa
sprawdzane co godzine doby, a nie tylko w pojedynczych punktach.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app.metrics.report import LOW_PRICE_ZONES
from app.tariff.models import DayType, Season, TariffDefinition, Zone, parse_hour_range
from app.tariff.provider import TariffProvider
from app.tariff.registry import DEFAULT_TARIFF_ID, TariffRegistry

WINTER_WORKDAY = date(2026, 1, 12)
SUMMER_WORKDAY = date(2026, 8, 7)
SUMMER_SATURDAY = date(2026, 8, 8)
CHRISTMAS = date(2026, 12, 25)

TARIFF_IDS = ["enea_g13active", "energa_g12r", "pge_g12w", "tauron_g13s"]


def test_registry_holds_the_four_offers(tariff_registry: TariffRegistry) -> None:
    """TAURON G13s jest punktem odniesienia, pozostale oferty sa do niego porownywane."""
    assert tariff_registry.ids() == TARIFF_IDS
    assert tariff_registry.default().id == DEFAULT_TARIFF_ID == "tauron_g13s"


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


# ----------------------------------------------------------------------
# Wspolne wlasciwosci wszystkich taryf
# ----------------------------------------------------------------------
def _zones_of_day(provider: TariffProvider, day: date) -> list[Zone]:
    midnight = datetime.combine(day, datetime.min.time())
    return [provider.price_at(midnight + timedelta(hours=hour)).zone for hour in range(24)]


@pytest.mark.parametrize("tariff_id", TARIFF_IDS)
def test_peak_zone_is_the_most_expensive(tariff_registry: TariffRegistry, tariff_id: str) -> None:
    """Udzial tanich stref jest porownywalny miedzy taryfami tylko przy tej konwencji.

    Dni wolne sa pominiete: w G13s latem noc jest tam drozsza od szczytu.
    """
    provider = tariff_registry.get(tariff_id)
    day = date(2026, 1, 1)
    while day < date(2027, 1, 1):
        if provider.classify(day)[1] is DayType.HOLIDAY:
            day += timedelta(days=1)
            continue
        points = provider.daily_curve(day).points
        peak = [point.total for point in points if point.zone not in LOW_PRICE_ZONES]
        cheap = [point.total for point in points if point.zone in LOW_PRICE_ZONES]
        if peak and cheap:
            assert min(peak) > max(cheap), f"{tariff_id} {day}"
        day += timedelta(days=1)


@pytest.mark.parametrize("tariff_id", TARIFF_IDS)
def test_zone_labels_follow_the_offer(tariff_registry: TariffRegistry, tariff_id: str) -> None:
    provider = tariff_registry.get(tariff_id)
    point = provider.price_at(datetime(2026, 1, 12, 8))
    assert point.zone_label == provider.definition.zones[point.zone]


# ----------------------------------------------------------------------
# PGE G12w
# ----------------------------------------------------------------------
PGE_DAY = 0.7221 + 0.5260
PGE_NIGHT = 0.5271 + 0.1039


def _expected_pge(hours: set[int]) -> list[Zone]:
    return [Zone.NIGHT if hour in hours else Zone.DAY_PEAK for hour in range(24)]


def test_pge_workday_zones_follow_the_season(tariff_registry: TariffRegistry) -> None:
    """Dzien roboczy: noc 22-6 oraz zima 13-15, latem 15-17."""
    pge = tariff_registry.get("pge_g12w")
    night = {22, 23, 0, 1, 2, 3, 4, 5}
    assert _zones_of_day(pge, WINTER_WORKDAY) == _expected_pge(night | {13, 14})
    assert _zones_of_day(pge, SUMMER_WORKDAY) == _expected_pge(night | {15, 16})


@pytest.mark.parametrize("day", [WINTER_SATURDAY, SUMMER_SATURDAY, CHRISTMAS])
def test_pge_days_off_are_entirely_cheap(tariff_registry: TariffRegistry, day: date) -> None:
    pge = tariff_registry.get("pge_g12w")
    points = pge.daily_curve(day).points
    assert {point.zone for point in points} == {Zone.NIGHT}
    assert all(point.total == pytest.approx(PGE_NIGHT) for point in points)


def test_pge_rates(tariff_registry: TariffRegistry) -> None:
    pge = tariff_registry.get("pge_g12w")
    assert pge.price_at(datetime(2026, 1, 12, 10)).total == pytest.approx(PGE_DAY)
    assert pge.price_at(datetime(2026, 1, 12, 13)).total == pytest.approx(PGE_NIGHT)
    assert pge.definition.fixed_fees.total_monthly == pytest.approx(18.43 + 5.54)


# ----------------------------------------------------------------------
# Energa G12r
# ----------------------------------------------------------------------
@pytest.mark.parametrize("day", [WINTER_WORKDAY, WINTER_SATURDAY, SUMMER_WORKDAY, CHRISTMAS])
def test_energa_schedule_is_the_same_every_day(tariff_registry: TariffRegistry, day: date) -> None:
    """Strefa pozaszczytowa 22-7 i 13-16 przez caly rok, takze w dni wolne."""
    energa = tariff_registry.get("energa_g12r")
    offpeak = {22, 23, 0, 1, 2, 3, 4, 5, 6, 13, 14, 15}
    expected = [Zone.DAY_OFFPEAK if hour in offpeak else Zone.DAY_PEAK for hour in range(24)]
    assert _zones_of_day(energa, day) == expected


def test_energa_rates(tariff_registry: TariffRegistry) -> None:
    energa = tariff_registry.get("energa_g12r")
    peak = energa.price_at(datetime(2026, 8, 7, 18))
    offpeak = energa.price_at(datetime(2026, 8, 7, 14))
    assert (peak.energy, peak.distribution) == pytest.approx((0.8262, 0.4477))
    assert (offpeak.energy, offpeak.distribution) == pytest.approx((0.3772, 0.1081))
    assert energa.definition.fixed_fees.total_monthly == pytest.approx(24.81 + 5.71)


# ----------------------------------------------------------------------
# Enea G13active
# ----------------------------------------------------------------------
#: Harmonogram z cennika EneoPewnosc: (zalecany pobor, zalecane ograniczanie) jako
#: przedzialy godzin [od, do); reszta doby to pozostale godziny.
ENEA_SCHEDULE: dict[int, tuple[list[tuple[int, int]], list[tuple[int, int]]]] = {
    1: ([(23, 24), (0, 6)], [(7, 10), (15, 20)]),
    2: ([(23, 24), (0, 6)], [(7, 9), (16, 21)]),
    3: ([(10, 16)], [(6, 9), (16, 23)]),
    4: ([(10, 16)], [(6, 9), (18, 23)]),
    5: ([(9, 17)], [(6, 9), (18, 23)]),
    6: ([(9, 17)], [(6, 9), (18, 23)]),
    7: ([(9, 17)], [(6, 9), (18, 23)]),
    8: ([(9, 17)], [(6, 9), (18, 23)]),
    9: ([(10, 16)], [(6, 9), (17, 23)]),
    10: ([(10, 16)], [(7, 9), (16, 23)]),
    11: ([(23, 24), (0, 6)], [(7, 9), (14, 21)]),
    12: ([(23, 24), (0, 6)], [(7, 10), (13, 20)]),
}


def _hours(ranges: list[tuple[int, int]]) -> set[int]:
    return {hour for start, end in ranges for hour in range(start, end)}


@pytest.mark.parametrize("month", list(ENEA_SCHEDULE))
def test_enea_monthly_schedule_matches_the_price_list(
    tariff_registry: TariffRegistry, month: int
) -> None:
    enea = tariff_registry.get("enea_g13active")
    recommended, restricted = (_hours(ranges) for ranges in ENEA_SCHEDULE[month])
    expected = [
        Zone.NIGHT
        if hour in recommended
        else Zone.DAY_PEAK
        if hour in restricted
        else Zone.DAY_OFFPEAK
        for hour in range(24)
    ]
    # Harmonogram jest wspolny dla dni roboczych i wolnych.
    for day in (date(2026, month, 14), date(2026, month, 15), date(2026, month, 16)):
        assert _zones_of_day(enea, day) == expected, f"miesiac {month}, {day}"


@pytest.mark.parametrize(
    ("zone", "energy", "distribution"),
    [
        (Zone.NIGHT, 0.3410, 0.0898),
        (Zone.DAY_OFFPEAK, 0.6089, 0.3021),
        (Zone.DAY_PEAK, 0.7915, 0.3729),
    ],
)
def test_enea_rates(
    tariff_registry: TariffRegistry, zone: Zone, energy: float, distribution: float
) -> None:
    enea = tariff_registry.get("enea_g13active")
    for day in (WINTER_WORKDAY, SUMMER_SATURDAY):
        points = [point for point in enea.daily_curve(day).points if point.zone is zone]
        assert points
        assert all(point.energy == pytest.approx(energy) for point in points)
        assert all(point.distribution == pytest.approx(distribution) for point in points)
    assert enea.definition.fixed_fees.total_monthly == pytest.approx(17.91 + 19.61)


# ----------------------------------------------------------------------
# Wspolny format plikow taryf
# ----------------------------------------------------------------------
def _raw(data_dir: Path, tariff_id: str = "tauron_g13s") -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(
        (data_dir / "tariffs" / f"{tariff_id}.json").read_text(encoding="utf-8")
    )
    return raw


@pytest.mark.parametrize(
    ("text", "hours"),
    [
        ("10-15", [10, 11, 12, 13, 14]),
        ("22-6", [22, 23, 0, 1, 2, 3, 4, 5]),
        ("23-24", [23]),
        ("0-24", list(range(24))),
        (" 7 - 9 ", [7, 8]),
    ],
)
def test_hour_ranges(text: str, hours: list[int]) -> None:
    """Przedzial 'od-do' jak w cennikach: koniec wylacznie, zakres moze przejsc przez polnoc."""
    assert parse_hour_range(text) == hours


@pytest.mark.parametrize("text", ["7", "7-7", "25-3", "6-25", "a-b", "7:00-9:00"])
def test_invalid_hour_ranges_are_rejected(text: str) -> None:
    with pytest.raises(ValueError, match="Przedzial godzin|Niepoprawny przedzial"):
        parse_hour_range(text)


@pytest.mark.parametrize("tariff_id", TARIFF_IDS)
def test_definition_round_trips_through_the_api_format(
    tariff_registry: TariffRegistry, tariff_id: str
) -> None:
    """Definicja zwracana przez API wczytuje sie z powrotem - podstawa przyszlej edycji."""
    definition = tariff_registry.get(tariff_id).definition
    again = TariffDefinition.model_validate(definition.model_dump(mode="json"))
    assert again == definition


def test_price_change_is_a_single_number(data_dir: Path) -> None:
    """Zmiana ceny w cenniku zmienia cene we wszystkich godzinach strefy i tylko w nich."""
    raw = _raw(data_dir, "energa_g12r")
    raw["price_sets"]["standard"]["rates"]["day_peak"]["energy"] = 0.9000
    provider = TariffProvider(TariffDefinition.model_validate(raw))

    points = provider.daily_curve(WINTER_WORKDAY).points
    assert {p.energy for p in points if p.zone is Zone.DAY_PEAK} == {0.9000}
    assert {p.energy for p in points if p.zone is Zone.DAY_OFFPEAK} == {0.3772}


def test_gap_in_hours_is_rejected(data_dir: Path) -> None:
    raw = _raw(data_dir)
    raw["schedule"][0]["hours"]["day_offpeak"] = ["10-14"]
    with pytest.raises(ValidationError, match=r"Godziny \[14\] nie naleza do zadnej strefy"):
        TariffDefinition.model_validate(raw)


def test_overlapping_hours_are_rejected(data_dir: Path) -> None:
    raw = _raw(data_dir)
    raw["schedule"][0]["hours"]["day_offpeak"] = ["9-15"]
    with pytest.raises(ValidationError, match="Godzina 9 nalezy jednoczesnie do stref"):
        TariffDefinition.model_validate(raw)


def test_every_month_and_day_type_needs_exactly_one_rule(data_dir: Path) -> None:
    raw = _raw(data_dir)
    missing = dict(raw, schedule=raw["schedule"][1:])
    with pytest.raises(ValidationError, match=r"nie obejmuje: 1 \(workday\)"):
        TariffDefinition.model_validate(missing)

    doubled = dict(raw, schedule=[*raw["schedule"], raw["schedule"][0]])
    with pytest.raises(ValidationError, match="Miesiac 1 \\(workday\\) ma wiecej niz jedna"):
        TariffDefinition.model_validate(doubled)


def test_rule_must_point_to_an_existing_price_set(data_dir: Path) -> None:
    raw = _raw(data_dir)
    raw["schedule"][0]["price_set"] = "zima"
    with pytest.raises(ValidationError, match="nieznany cennik 'zima'"):
        TariffDefinition.model_validate(raw)


def test_price_set_must_price_every_zone_of_its_rules(data_dir: Path) -> None:
    raw = _raw(data_dir)
    del raw["price_sets"]["winter_holiday"]["rates"]["night"]
    with pytest.raises(ValidationError, match="winter_holiday nie ma stawek dla stref: night"):
        TariffDefinition.model_validate(raw)


def test_zone_names_must_match_the_schedule(data_dir: Path) -> None:
    raw = _raw(data_dir, "pge_g12w")
    raw["zones"]["day_offpeak"] = "pozaszczytowa"
    with pytest.raises(ValidationError, match="nieuzywane w harmonogramie: day_offpeak"):
        TariffDefinition.model_validate(raw)

    raw = _raw(data_dir, "pge_g12w")
    del raw["zones"]["night"]
    with pytest.raises(ValidationError, match="Strefy bez nazwy w 'zones': night"):
        TariffDefinition.model_validate(raw)


def test_negative_price_is_rejected(data_dir: Path) -> None:
    raw = _raw(data_dir, "energa_g12r")
    raw["price_sets"]["standard"]["rates"]["day_peak"]["distribution"] = -0.1
    with pytest.raises(ValidationError, match="greater than or equal to 0"):
        TariffDefinition.model_validate(raw)
