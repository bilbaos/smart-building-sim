"""Testy planu magazynu energii na kontrolowanych profilach doby.

Ceny odpowiadaja stawkom G13s (energia + dystrybucja) w dni robocze: latem najtansze
jest poludnie, zima noc. Profile bilansu sa uproszczone tak, zeby poprawna decyzja
dala sie wskazac recznie.
"""

from __future__ import annotations

from math import sqrt

import pytest

from app.control.battery_plan import BatteryModel, BatteryPlan, plan_battery

BATTERY = BatteryModel(
    capacity_kwh=10.0,
    min_soc_kwh=0.5,
    max_charge_kw=5.0,
    max_discharge_kw=5.0,
    efficiency_one_way=sqrt(0.9),
)
EXPORT_PRICE = 0.35
GRID_LIMIT_KW = 11.0

SUMMER_NIGHT, SUMMER_OFFPEAK, SUMMER_PEAK = 0.7558, 0.4613, 1.2219
WINTER_NIGHT, WINTER_OFFPEAK, WINTER_PEAK = 0.7435, 0.9286, 1.2821


def summer_day() -> tuple[list[float], list[float]]:
    """Noc z malym poborem, poludnie z duza nadwyzka PV, drogi wieczor."""
    net = [0.5] * 12 + [-4.0] * 8 + [1.5] * 4
    prices = [SUMMER_NIGHT] * 12 + [SUMMER_OFFPEAK] * 8 + [SUMMER_PEAK] * 4
    return net, prices


def winter_day() -> tuple[list[float], list[float]]:
    """Doba robocza bez PV: noc 21-7, szczyty 7-10 i 15-21, pozaszczytowa 10-15."""
    net = [0.5] * 7 + [3.0] * 3 + [1.0] * 5 + [3.0] * 6 + [0.5] * 3
    prices = (
        [WINTER_NIGHT] * 7
        + [WINTER_PEAK] * 3
        + [WINTER_OFFPEAK] * 5
        + [WINTER_PEAK] * 6
        + [WINTER_NIGHT] * 3
    )
    return net, prices


def make_plan(
    net: list[float], prices: list[float], soc_kwh: float, grid_limit_kw: float = GRID_LIMIT_KW
) -> BatteryPlan:
    return plan_battery(
        battery=BATTERY,
        soc_kwh=soc_kwh,
        net_load_kwh=net,
        import_prices=prices,
        export_price=EXPORT_PRICE,
        grid_limit_kw=grid_limit_kw,
    )


class TestPvHouse:
    def test_does_not_buy_energy_that_pv_will_supply(self) -> None:
        """Ladowanie z sieci w nocy wypieraloby nadwyzke PV oddawana za 0,35 zl/kWh."""
        net, prices = summer_day()
        plan = make_plan(net, prices, soc_kwh=BATTERY.min_soc_kwh)

        assert not any(hour.grid_charge for hour in plan.hours)
        assert all(hour.discharge for hour in plan.hours[20:])

    def test_covers_the_night_when_pv_refills_the_battery(self) -> None:
        """Pelny magazyn nie czeka na szczyt, skoro w poludnie i tak sie naladuje."""
        net, prices = summer_day()
        plan = make_plan(net, prices, soc_kwh=BATTERY.capacity_kwh)

        assert all(hour.discharge for hour in plan.hours[:12])


class TestPriceArbitrage:
    def test_charges_at_night_for_the_morning_peak(self) -> None:
        net, prices = winter_day()
        plan = make_plan(net, prices, soc_kwh=BATTERY.min_soc_kwh)

        assert any(hour.grid_charge for hour in plan.hours[:7])
        assert all(hour.discharge for hour in plan.hours[7:10])
        assert plan.expected_gain_pln > 0.0

    def test_small_spread_does_not_cover_conversion_losses(self) -> None:
        """Przy sprawnosci 90% roznica cen 5% nie zwraca strat ladowania i rozladowania."""
        net = [1.0] * 24
        prices = [1.0 if hour % 2 == 0 else 1.05 for hour in range(24)]
        plan = make_plan(net, prices, soc_kwh=BATTERY.min_soc_kwh)

        assert not any(hour.grid_charge for hour in plan.hours)

    def test_holds_energy_for_more_expensive_hours(self) -> None:
        """Zapas nie wystarczy na caly szczyt, wiec tansza godzina pokrywana jest z sieci."""
        net = [2.0] + [2.5] * 4
        prices = [WINTER_NIGHT] + [WINTER_PEAK] * 4
        plan = make_plan(net, prices, soc_kwh=BATTERY.capacity_kwh)

        first = plan.hours[0]
        assert not first.discharge
        assert not first.natural
        assert first.soc_end_kwh == pytest.approx(BATTERY.capacity_kwh)

    def test_grid_charging_respects_the_connection_limit(self) -> None:
        net, prices = winter_day()
        limit_kw = 2.0
        plan = make_plan(net, prices, soc_kwh=BATTERY.min_soc_kwh, grid_limit_kw=limit_kw)

        soc = BATTERY.min_soc_kwh
        for hour, decision in enumerate(plan.hours):
            charged_ac = max(0.0, decision.soc_end_kwh - soc) / BATTERY.efficiency_one_way
            if charged_ac > 0.0:
                assert net[hour] + charged_ac <= limit_kw + 1e-6
            soc = decision.soc_end_kwh


class TestPlanProperties:
    @pytest.mark.parametrize("profile", [summer_day, winter_day])
    @pytest.mark.parametrize("soc_ratio", [0.0, 0.5, 1.0])
    def test_plan_is_never_worse_than_self_consumption(
        self, profile: object, soc_ratio: float
    ) -> None:
        assert callable(profile)
        net, prices = profile()
        soc = BATTERY.min_soc_kwh + soc_ratio * (BATTERY.capacity_kwh - BATTERY.min_soc_kwh)
        plan = make_plan(net, prices, soc_kwh=soc)

        assert plan.expected_cost_pln <= plan.self_consumption_cost_pln + 1e-6

    def test_state_of_charge_stays_within_limits(self) -> None:
        net, prices = winter_day()
        plan = make_plan(net, prices, soc_kwh=BATTERY.min_soc_kwh)

        for decision in plan.hours:
            assert BATTERY.min_soc_kwh - 1e-9 <= decision.soc_end_kwh <= BATTERY.capacity_kwh + 1e-9

    def test_empty_horizon_gives_empty_plan(self) -> None:
        plan = make_plan([], [], soc_kwh=5.0)

        assert plan.hours == []
        assert plan.expected_cost_pln == 0.0
