"""Testy modeli fizycznych: zasobnik CWU ze stratyfikacja, model RC budynku i COP.

Modele fizyczne sa fundamentem wiarygodnosci wynikow, dlatego sprawdzane sa nie tylko
kierunki zmian, ale takze bilans energii i niezaleznosc wyniku od dlugosci kroku
calkowania. Ostatnia wlasnosc jest istotna, bo silnik moze pracowac z krokiem innym
niz jedna minuta.
"""

from __future__ import annotations

import pytest

from app.simulation.thermal.dhw_tank import (
    WATER_HEAT_CAPACITY_KWH_PER_L_K,
    WaterTankModel,
)
from app.simulation.thermal.heat_pump import HeatPumpPerformance
from app.simulation.thermal.rc_model import BuildingThermalModel


def make_tank(**overrides: float | int) -> WaterTankModel:
    defaults: dict[str, float | int] = {
        "volume_l": 250.0,
        "temp_c": 50.0,
        "cold_inlet_temp_c": 10.0,
        "standing_loss_w_per_k": 1.8,
        "node_count": 4,
    }
    defaults.update(overrides)
    return WaterTankModel(**defaults)  # type: ignore[arg-type]


class TestWaterTank:
    def test_starts_uniform(self) -> None:
        tank = make_tank()
        assert tank.temps_c == [50.0] * 4
        assert tank.tap_temp_c == pytest.approx(50.0)
        assert tank.mean_temp_c == pytest.approx(50.0)

    def test_single_shower_keeps_tap_temperature(self) -> None:
        """Pobor jednej kapieli nie moze wychlodzic wyplywu - to sens stratyfikacji.

        W modelu jednowezlowym 56 l poboru obnizylo temperature calego zasobnika o ponad
        9 K i uruchamialo faszywe naruszenie komfortu.
        """
        tank = make_tank()
        tank.step(heat_input_kw=0.0, draw_l_per_min=8.0, ambient_temp_c=20.0, hours=7.0 / 60.0)
        assert tank.tap_temp_c > 49.0
        assert tank.bottom_temp_c < tank.tap_temp_c

    def test_tap_cools_progressively_as_the_tank_empties(self) -> None:
        """Zapas cieplej wody jest skonczony: dlugi pobor musi wychlodzic wyplyw.

        Zasobnik zachowuje sie jak kaskada warstw z mieszaniem, wiec woda zimna dochodzi
        do wyplywu stopniowo - po wymianie jednej objetosci wyplyw jest wyraznie chlodniejszy,
        a po dwoch zblizony do temperatury wody wodociagowej.
        """
        tank = make_tank()
        for _ in range(250):
            tank.step(heat_input_kw=0.0, draw_l_per_min=1.0, ambient_temp_c=20.0, hours=1.0 / 60.0)
        after_one_volume = tank.tap_temp_c
        assert 15.0 < after_one_volume < 35.0

        for _ in range(250):
            tank.step(heat_input_kw=0.0, draw_l_per_min=1.0, ambient_temp_c=20.0, hours=1.0 / 60.0)
        assert tank.tap_temp_c < after_one_volume
        assert tank.tap_temp_c < 15.0

    def test_draw_energy_balance(self) -> None:
        """Energia zabrana przez pobor odpowiada podgrzaniu wody wodociagowej.

        Zgodnosc nie jest idealna, bo w trakcie poboru temperatura wyplywu nieco spada,
        wiec woda opuszczajaca zasobnik unosi minimalnie mniej energii niz wyliczona z
        temperatury poczatkowej.
        """
        tank = make_tank(standing_loss_w_per_k=0.0, interface_loss_w_per_k=0.0)
        before = tank.mean_temp_c
        liters = 30.0
        tank.step(
            heat_input_kw=0.0,
            draw_l_per_min=liters,
            ambient_temp_c=20.0,
            hours=1.0 / 60.0,
        )
        removed_kwh = (before - tank.mean_temp_c) * tank.heat_capacity_kwh_per_k
        expected_kwh = liters * WATER_HEAT_CAPACITY_KWH_PER_L_K * (before - tank.cold_inlet_temp_c)
        assert removed_kwh == pytest.approx(expected_kwh, rel=1e-3)
        assert removed_kwh <= expected_kwh

    def test_heat_input_energy_balance(self) -> None:
        tank = make_tank(standing_loss_w_per_k=0.0, interface_loss_w_per_k=0.0)
        before = tank.mean_temp_c
        tank.step(heat_input_kw=3.0, draw_l_per_min=0.0, ambient_temp_c=20.0, hours=0.5)
        gained_kwh = (tank.mean_temp_c - before) * tank.heat_capacity_kwh_per_k
        assert gained_kwh == pytest.approx(1.5, rel=1e-6)

    def test_heating_the_bottom_warms_the_whole_tank(self) -> None:
        """Wyporne mieszanie przenosi cieplo z wymiennika do gornych warstw."""
        tank = make_tank(temp_c=30.0)
        for _ in range(120):
            tank.step(heat_input_kw=3.0, draw_l_per_min=0.0, ambient_temp_c=20.0, hours=1.0 / 60.0)
        assert tank.tap_temp_c > 40.0
        assert tank.bottom_temp_c == pytest.approx(tank.tap_temp_c, abs=1.0)

    def test_stratification_is_never_inverted(self) -> None:
        tank = make_tank(temp_c=45.0)
        for index in range(600):
            draw = 8.0 if index % 60 < 7 else 0.0
            tank.step(heat_input_kw=3.0, draw_l_per_min=draw, ambient_temp_c=20.0, hours=1.0 / 60.0)
            temperatures = tank.temps_c
            for upper, lower in zip(temperatures, temperatures[1:], strict=False):
                assert upper >= lower - 1e-9

    def test_standing_loss_cools_the_tank(self) -> None:
        tank = make_tank()
        tank.step(heat_input_kw=0.0, draw_l_per_min=0.0, ambient_temp_c=20.0, hours=6.0)
        assert tank.mean_temp_c < 50.0
        assert tank.mean_temp_c > 45.0

    def test_draw_is_independent_of_step_length(self) -> None:
        """Ten sam pobor podzielony na krotsze kroki daje ten sam wynik."""
        coarse = make_tank()
        coarse.step(heat_input_kw=0.0, draw_l_per_min=60.0, ambient_temp_c=20.0, hours=1.0 / 60.0)

        fine = make_tank()
        for _ in range(6):
            fine.step(
                heat_input_kw=0.0, draw_l_per_min=60.0, ambient_temp_c=20.0, hours=1.0 / 360.0
            )

        assert coarse.tap_temp_c == pytest.approx(fine.tap_temp_c, abs=0.05)
        assert coarse.mean_temp_c == pytest.approx(fine.mean_temp_c, abs=0.05)

    def test_temperature_never_falls_below_inlet(self) -> None:
        tank = make_tank()
        for _ in range(1000):
            tank.step(heat_input_kw=0.0, draw_l_per_min=5.0, ambient_temp_c=5.0, hours=1.0 / 60.0)
        assert min(tank.temps_c) >= tank.cold_inlet_temp_c - 1e-9


class TestHeatPumpPerformance:
    def test_cop_falls_with_outdoor_temperature(self) -> None:
        performance = HeatPumpPerformance(supply_temp_c=35.0, carnot_efficiency=0.45)
        assert performance.cop(-10.0) < performance.cop(0.0) < performance.cop(10.0)

    def test_cop_stays_within_bounds(self) -> None:
        performance = HeatPumpPerformance(cop_min=1.8, cop_max=5.0)
        assert performance.cop(-25.0) >= 1.8
        assert performance.cop(30.0) <= 5.0

    def test_electrical_and_thermal_power_are_inverse(self) -> None:
        performance = HeatPumpPerformance()
        electrical = performance.electrical_power_kw(4.0, 2.0)
        assert performance.thermal_power_kw(electrical, 2.0) == pytest.approx(4.0)

    def test_dhw_supply_temperature_lowers_cop(self) -> None:
        """Grzanie CWU do 55 C jest mniej efektywne niz ogrzewanie plaszczyznowe."""
        heating = HeatPumpPerformance(supply_temp_c=35.0)
        water = heating.with_supply_temp(55.0)
        assert water.cop(0.0) < heating.cop(0.0)


class TestBuildingThermalModel:
    def make_building(self, indoor: float = 21.0) -> BuildingThermalModel:
        return BuildingThermalModel(
            thermal_capacity_kwh_per_k=12.0,
            heat_loss_kw_per_k=0.22,
            ventilation_kw_per_k=0.05,
            indoor_temp_c=indoor,
        )

    def test_cools_towards_outdoor_temperature(self) -> None:
        building = self.make_building()
        for _ in range(60):
            building.step(
                outdoor_temp_c=0.0,
                hvac_thermal_kw=0.0,
                solar_gain_kw=0.0,
                internal_gain_kw=0.0,
                hours=1.0 / 60.0,
            )
        assert building.indoor_temp_c < 21.0

    def test_heat_input_raises_temperature(self) -> None:
        building = self.make_building()
        building.step(
            outdoor_temp_c=21.0,
            hvac_thermal_kw=6.0,
            solar_gain_kw=0.0,
            internal_gain_kw=0.0,
            hours=1.0,
        )
        # Bez roznicy temperatur nie ma strat, wiec cale cieplo podnosi temperature.
        assert building.indoor_temp_c == pytest.approx(21.0 + 6.0 / 12.0, rel=1e-3)

    def test_steady_state_matches_heat_balance(self) -> None:
        """Moc rowna stratom utrzymuje temperature - warunek poprawnosci wspolczynnika UA."""
        building = self.make_building()
        ua = 0.27
        losses_kw = ua * (21.0 - 0.0)
        for _ in range(600):
            building.step(
                outdoor_temp_c=0.0,
                hvac_thermal_kw=losses_kw,
                solar_gain_kw=0.0,
                internal_gain_kw=0.0,
                hours=1.0 / 60.0,
            )
        assert building.indoor_temp_c == pytest.approx(21.0, abs=0.05)

    def test_solar_and_internal_gains_add_up(self) -> None:
        with_gains = self.make_building()
        without_gains = self.make_building()
        for _ in range(60):
            for building, solar in ((with_gains, 1.5), (without_gains, 0.0)):
                building.step(
                    outdoor_temp_c=10.0,
                    hvac_thermal_kw=0.0,
                    solar_gain_kw=solar,
                    internal_gain_kw=0.3 if solar > 0.0 else 0.0,
                    hours=1.0 / 60.0,
                )
        assert with_gains.indoor_temp_c > without_gains.indoor_temp_c

    def test_time_constant_is_physically_plausible(self) -> None:
        """Stala czasowa budynku RC to iloraz pojemnosci i wspolczynnika strat."""
        building = self.make_building()
        expected_hours = 12.0 / 0.27
        assert building.time_constant_hours == pytest.approx(expected_hours, rel=1e-6)
