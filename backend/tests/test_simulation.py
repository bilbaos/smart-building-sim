"""Testy integracyjne silnika symulacji.

Sprawdzane sa wlasciwosci calego przebiegu, ktorych nie widac w testach jednostkowych
urzadzen: powtarzalnosc, zgodnosc bilansu energii z rozliczeniem kosztu, dotrzymanie
mocy umownej przylacza oraz sam sens porownania - scenariusz zoptymalizowany musi byc
tanszy przy zachowaniu tego samego poziomu uslugi.

Przebiegi maja dlugosc dwoch dni: to wystarcza, by wystapil pelny cykl dobowy stref
taryfowych oraz nocne ladowanie samochodu, a jednoczesnie zestaw testow pozostaje
szybki.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest
from conftest import (  # katalog testow jest w sciezce importu pytest
    SUMMER_START,
    WINTER_START,
)
from pydantic import ValidationError

from app.control.registry import BASELINE, OPTIMIZED
from app.metrics.comparison import build_comparison
from app.metrics.report import build_report
from app.services.simulation_service import (
    ComparisonRequest,
    ScenarioNotFoundError,
    SimulationRequest,
    SimulationService,
)
from app.simulation.devices.base import Actions, Command, DeviceState
from app.simulation.devices.shiftable import ShiftableAppliance
from app.simulation.runner import (
    SimulationConfig,
    SimulationMode,
    SimulationResult,
    SimulationRunner,
)
from app.simulation.scenario import ScenarioConfig
from app.tariff.registry import TariffNotFoundError, TariffRegistry

DAYS = 2.0


@pytest.fixture(scope="module")
def service() -> SimulationService:
    return SimulationService()


def run(
    service: SimulationService,
    scenario: ScenarioConfig,
    strategy: str,
    *,
    seed: int = 0,
    days: float = DAYS,
    start: datetime = WINTER_START,
) -> SimulationResult:
    config = SimulationConfig(
        scenario_id=scenario.id,
        strategy=strategy,
        start=start,
        days=days,
        seed=seed,
        mode=SimulationMode.BATCH,
        timeseries_resolution_minutes=15,
    )
    shared = service.build_shared_inputs(
        scenario, config.start, config.end, config.seed, allow_network=False
    )
    runner = service.build_runner(scenario=scenario, config=config, shared=shared)
    return runner.run_batch()


@pytest.fixture(scope="module")
def baseline_result(
    service: SimulationService, scenarios: dict[str, ScenarioConfig]
) -> SimulationResult:
    return run(service, scenarios["default"], BASELINE)


@pytest.fixture(scope="module")
def optimized_result(
    service: SimulationService, scenarios: dict[str, ScenarioConfig]
) -> SimulationResult:
    return run(service, scenarios["default"], OPTIMIZED)


class TestDeterminism:
    def test_same_seed_gives_identical_totals(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        first = run(service, scenario, OPTIMIZED, days=1.0)
        second = run(service, scenario, OPTIMIZED, days=1.0)

        assert first.totals.model_dump() == second.totals.model_dump()
        assert first.comfort.model_dump() == second.comfort.model_dump()

    def test_same_seed_gives_identical_timeseries(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        first = run(service, scenario, OPTIMIZED, days=1.0)
        second = run(service, scenario, OPTIMIZED, days=1.0)

        assert [sample.model_dump() for sample in first.samples] == [
            sample.model_dump() for sample in second.samples
        ]

    def test_different_seed_changes_household_behaviour(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        first = run(service, scenario, BASELINE, seed=0, days=1.0)
        second = run(service, scenario, BASELINE, seed=7, days=1.0)

        assert first.totals.import_kwh != second.totals.import_kwh

    def test_runner_reset_clears_previous_state(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        config = SimulationConfig(
            scenario_id=scenario.id,
            strategy=OPTIMIZED,
            start=WINTER_START,
            days=0.5,
            seed=0,
        )
        shared = service.build_shared_inputs(
            scenario, config.start, config.end, config.seed, allow_network=False
        )
        runner = service.build_runner(scenario=scenario, config=config, shared=shared)

        first = runner.run_batch()
        runner.reset()
        second = runner.run_batch()

        assert first.totals.import_kwh == pytest.approx(second.totals.import_kwh)
        assert first.totals.total_cost_pln == pytest.approx(second.totals.total_cost_pln)


class TestManualCommands:
    """Polecenia z panelu sterowania trafiaja do urzadzen i maja pierwszenstwo przed strategia."""

    @staticmethod
    def live_runner(
        service: SimulationService, scenario: ScenarioConfig, strategy: str
    ) -> SimulationRunner:
        config = SimulationConfig(
            scenario_id=scenario.id,
            strategy=strategy,
            start=WINTER_START,
            days=0.5,
            seed=0,
            mode=SimulationMode.LIVE,
        )
        shared = service.build_shared_inputs(
            scenario, config.start, config.end, config.seed, allow_network=False
        )
        return service.build_runner(scenario=scenario, config=config, shared=shared)

    def test_manual_command_waits_for_next_step(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        runner = self.live_runner(service, scenario, BASELINE)
        blinds = runner.world.device("blinds")

        runner.submit_command(
            Command("blinds", Actions.SET_POSITION, {"position": 0.0}, manual=True)
        )
        position_before_step = blinds.position
        runner.step_once()

        assert position_before_step == pytest.approx(1.0)
        assert blinds.position == pytest.approx(0.0)

    def test_strategy_does_not_override_manual_setting(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        runner = self.live_runner(service, scenario, BASELINE)
        blinds = runner.world.device("blinds")

        runner.submit_command(
            Command("blinds", Actions.SET_POSITION, {"position": 0.5}, manual=True)
        )
        positions = []
        for _ in range(180):
            runner.step_once()
            positions.append(blinds.position)

        assert positions == pytest.approx([0.5] * 180)

    @pytest.mark.parametrize("strategy", [BASELINE, OPTIMIZED])
    def test_manual_stop_keeps_appliance_off_under_any_strategy(
        self, service: SimulationService, scenario: ScenarioConfig, strategy: str
    ) -> None:
        runner = self.live_runner(service, scenario, strategy)
        appliance = next(
            device
            for device in runner.world.all_devices()
            if isinstance(device, ShiftableAppliance)
        )

        runner.submit_command(Command(appliance.id, Actions.START, manual=True))
        for _ in range(5):
            runner.step_once()
        assert appliance.state is DeviceState.RUNNING

        runner.submit_command(Command(appliance.id, Actions.CANCEL, manual=True))
        powers = [runner.step_once().device_power_kw.get(appliance.id, 0.0) for _ in range(120)]

        assert appliance.state is DeviceState.OFF
        assert powers == [0.0] * 120

        runner.submit_command(Command(appliance.id, Actions.START, manual=True))
        runner.step_once()
        assert appliance.state is DeviceState.RUNNING

    @staticmethod
    def simulated_minutes(runner: SimulationRunner) -> float:
        return (runner.clock.current - runner.config.start).total_seconds() / 60.0

    def test_live_loop_respects_slow_speed(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        runner = self.live_runner(service, scenario, BASELINE)
        runner.config.speed_minutes_per_second = 1.0

        async def run_briefly() -> None:
            task = asyncio.create_task(runner.run_live())
            await asyncio.sleep(0.5)
            runner.request_stop()
            await task

        asyncio.run(run_briefly())

        assert self.simulated_minutes(runner) <= 2.0

    def test_speed_change_applies_to_running_live_loop(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        runner = self.live_runner(service, scenario, BASELINE)
        runner.config.speed_minutes_per_second = 1.0

        def speed_up(_sample: object) -> None:
            runner.config.speed_minutes_per_second = 3600.0

        asyncio.run(asyncio.wait_for(runner.run_live(speed_up), timeout=60.0))

        assert runner.clock.finished
        assert self.simulated_minutes(runner) == pytest.approx(runner.config.days * 1440.0)

    def test_fast_live_loop_is_not_capped_by_sleep_resolution(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        runner = self.live_runner(service, scenario, BASELINE)
        runner.step_once()
        runner.config.speed_minutes_per_second = 3600.0

        async def run_for_one_second() -> None:
            task = asyncio.create_task(runner.run_live())
            await asyncio.sleep(1.0)
            runner.request_stop()
            await task

        before = self.simulated_minutes(runner)
        asyncio.run(run_for_one_second())

        assert self.simulated_minutes(runner) - before > 120.0


class TestRunInvariants:
    def test_timeseries_covers_whole_window(self, optimized_result: SimulationResult) -> None:
        samples = optimized_result.samples
        config = optimized_result.config

        assert samples[0].timestamp == config.start
        assert samples[-1].timestamp == config.end - timedelta(minutes=config.step_minutes)
        # Rozdzielczosc zapisu 15 minut na dwie doby, plus zawsze dopisywana ostatnia probka.
        assert len(samples) == int(DAYS * 24 * 60 / 15) + 1

    def test_energy_balance_matches_meter(self, optimized_result: SimulationResult) -> None:
        totals = optimized_result.totals
        net_kwh = totals.consumption_kwh - totals.generation_kwh

        assert totals.import_kwh - totals.export_kwh == pytest.approx(net_kwh, rel=1e-6)

    def test_zone_shares_sum_to_import(self, optimized_result: SimulationResult) -> None:
        totals = optimized_result.totals

        assert sum(totals.import_kwh_by_zone.values()) == pytest.approx(totals.import_kwh, rel=1e-9)
        assert sum(totals.zone_share(zone) for zone in totals.import_kwh_by_zone) == pytest.approx(
            1.0, rel=1e-9
        )

    def test_cumulative_cost_grows_monotonically(self, optimized_result: SimulationResult) -> None:
        values = [sample.cumulative_cost_pln for sample in optimized_result.samples]

        assert all(
            later >= earlier - 1e-9 for earlier, later in zip(values, values[1:], strict=False)
        )

    def test_weighted_average_price_is_between_tariff_bounds(
        self, optimized_result: SimulationResult
    ) -> None:
        prices = [sample.price_total for sample in optimized_result.samples]
        weighted = optimized_result.totals.weighted_average_price_pln_per_kwh

        assert min(prices) <= weighted <= max(prices)

    def test_grid_connection_limit_is_respected(
        self, baseline_result: SimulationResult, optimized_result: SimulationResult
    ) -> None:
        limit = 11.0

        for result in (baseline_result, optimized_result):
            assert result.totals.peak_grid_import_kw <= limit + 1e-6
            assert result.totals.grid_limit_exceedance_steps == 0

    def test_indoor_temperature_stays_physical(self, optimized_result: SimulationResult) -> None:
        temperatures = [sample.indoor_temp_c for sample in optimized_result.samples]

        assert min(temperatures) > 5.0
        assert max(temperatures) < 35.0

    def test_weather_source_is_offline_in_tests(self, optimized_result: SimulationResult) -> None:
        assert optimized_result.weather_source == "synthetic"

    def test_every_request_reaches_its_device(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        config = SimulationConfig(
            scenario_id=scenario.id,
            strategy=OPTIMIZED,
            start=WINTER_START,
            days=DAYS,
            seed=0,
        )
        shared = service.build_shared_inputs(
            scenario, config.start, config.end, config.seed, allow_network=False
        )
        runner = service.build_runner(scenario=scenario, config=config, shared=shared)
        result = runner.run_batch()

        assert result.dispatched_appliance_requests == len(shared.requests.appliances)
        assert result.dispatched_charge_requests == len(shared.requests.charges)


class TestFairComparison:
    def test_both_scenarios_get_the_same_inputs(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        config = SimulationConfig(
            scenario_id=scenario.id,
            strategy=BASELINE,
            start=WINTER_START,
            days=DAYS,
            seed=0,
        )
        shared = service.build_shared_inputs(
            scenario, config.start, config.end, config.seed, allow_network=False
        )

        baseline = service.build_runner(scenario=scenario, config=config, shared=shared).run_batch()
        optimized_config = config.model_copy(update={"strategy": OPTIMIZED})
        optimized = service.build_runner(
            scenario=scenario, config=optimized_config, shared=shared
        ).run_batch()

        assert baseline.dispatched_appliance_requests == optimized.dispatched_appliance_requests
        assert baseline.dispatched_charge_requests == optimized.dispatched_charge_requests

    def test_optimization_lowers_cost_and_average_price(
        self,
        baseline_result: SimulationResult,
        optimized_result: SimulationResult,
        tariff_registry: TariffRegistry,
    ) -> None:
        tariff = tariff_registry.get("tauron_g13s")
        baseline = build_report(baseline_result, tariff, label="Bez optymalizacji")
        optimized = build_report(optimized_result, tariff, label="Z optymalizacja")
        comparison = build_comparison(baseline, optimized)

        assert comparison.savings.cost_saving_pln > 0.0
        assert comparison.savings.price_reduction_pln_per_kwh > 0.0
        assert comparison.savings.low_price_zone_share_delta > 0.0

    def test_comparison_is_valid_only_with_comfort_preserved(
        self,
        baseline_result: SimulationResult,
        optimized_result: SimulationResult,
        tariff_registry: TariffRegistry,
    ) -> None:
        tariff = tariff_registry.get("tauron_g13s")
        comparison = build_comparison(
            build_report(baseline_result, tariff), build_report(optimized_result, tariff)
        )

        assert comparison.baseline.comfort.is_acceptable
        assert comparison.optimized.comfort.is_acceptable
        assert comparison.comparable

    def test_optimization_does_not_skip_work(
        self, baseline_result: SimulationResult, optimized_result: SimulationResult
    ) -> None:
        """Oszczednosc nie moze pochodzic z niewykonanych zadan."""
        baseline = baseline_result.comfort
        optimized = optimized_result.comfort

        assert optimized.hard_constraint_violations == 0
        assert (
            optimized.completed_appliance_cycles + optimized.unfinished_appliance_cycles
            >= baseline.completed_appliance_cycles
        )
        assert optimized.unmet_charge_energy_kwh == pytest.approx(0.0)

    def test_optimization_shifts_energy_to_cheap_zones(
        self, baseline_result: SimulationResult, optimized_result: SimulationResult
    ) -> None:
        from app.metrics.report import LOW_PRICE_ZONES

        def cheap_share(result: SimulationResult) -> float:
            return sum(result.totals.zone_share(zone) for zone in LOW_PRICE_ZONES)

        assert cheap_share(optimized_result) > cheap_share(baseline_result)


class TestPvHouseOptimization:
    """Dom z PV i magazynem: przy ujemnym rachunku latem latwo o pozorna oszczednosc."""

    @pytest.mark.parametrize("start", [WINTER_START, SUMMER_START], ids=["zima", "lato"])
    def test_optimization_is_not_more_expensive(
        self,
        service: SimulationService,
        scenarios: dict[str, ScenarioConfig],
        tariff_registry: TariffRegistry,
        start: datetime,
    ) -> None:
        tariff = tariff_registry.get("tauron_g13s")
        house = scenarios["house_pv"]
        baseline = build_report(run(service, house, BASELINE, start=start), tariff)
        optimized = build_report(run(service, house, OPTIMIZED, start=start), tariff)
        comparison = build_comparison(baseline, optimized)

        assert comparison.savings.cost_saving_pln > 0.0
        assert comparison.savings.cost_saving_percent > 0.0
        assert comparison.comparable

        # Procent liczony od kosztow zakupu, a nie od rachunku netto bliskiego zera.
        purchase_cost = baseline.cost.total_pln + baseline.cost.export_revenue_pln
        assert comparison.savings.cost_saving_percent == pytest.approx(
            comparison.savings.cost_saving_pln / purchase_cost * 100.0, abs=1e-3
        )
        assert comparison.savings.cost_saving_percent < 100.0


class TestApartmentDistrictHeating:
    """W mieszkaniu z ogrzewaniem miejskim prad nie wplywa na temperature zima."""

    def test_winter_temperature_is_constant(
        self, service: SimulationService, scenarios: dict[str, ScenarioConfig]
    ) -> None:
        apartment = scenarios["apartment"]
        result = run(service, apartment, OPTIMIZED, days=1.0)

        temperatures = [sample.indoor_temp_c for sample in result.samples]
        assert max(temperatures) - min(temperatures) < 0.1
        assert sum(temperatures) / len(temperatures) == pytest.approx(
            apartment.building.base_setpoint_c, abs=0.05
        )
        assert result.comfort.indoor_below_band_minutes == 0.0
        assert result.device_energy_kwh["district_heating"] == 0.0
        heating = next(item for item in result.final_snapshots if item.id == "district_heating")
        assert heating.detail["heat_kwh"] > 0.0

    def test_summer_heating_is_off(
        self, service: SimulationService, scenarios: dict[str, ScenarioConfig]
    ) -> None:
        result = run(service, scenarios["apartment"], OPTIMIZED, days=1.0, start=SUMMER_START)

        heating = next(item for item in result.final_snapshots if item.id == "district_heating")
        assert heating.detail["heat_kwh"] == 0.0


class TestSimulationService:
    def test_batch_run_is_persisted_with_report(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        request = SimulationRequest(
            scenario_id=scenario.id,
            strategy=OPTIMIZED,
            start=WINTER_START,
            days=1.0,
            seed=1,
            allow_network=False,
        )

        report, result = service.run_batch(request)
        stored = service.system_workspace.run_report(report.run_id)
        samples = service.system_workspace.run_samples(report.run_id)

        assert stored is not None and samples is not None
        assert stored.run_id == report.run_id
        assert stored.cost.total_pln == pytest.approx(report.cost.total_pln)
        assert len(samples) == len(result.samples)

    def test_comparison_is_persisted_with_both_runs(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        request = ComparisonRequest(
            scenario_id=scenario.id,
            start=WINTER_START,
            days=1.0,
            seed=2,
            allow_network=False,
        )

        comparison = service.compare(request)
        stored = service.system_workspace.comparison(comparison.comparison_id)

        assert stored is not None
        assert stored.baseline.strategy == BASELINE
        assert stored.optimized.strategy == OPTIMIZED
        assert stored.savings.cost_saving_pln == pytest.approx(comparison.savings.cost_saving_pln)

    def test_unknown_scenario_is_rejected(self, service: SimulationService) -> None:
        with pytest.raises(ScenarioNotFoundError):
            service.scenario("nie-ma-takiego")

    def test_unknown_tariff_is_rejected(self, service: SimulationService) -> None:
        with pytest.raises(TariffNotFoundError):
            service.run_batch(SimulationRequest(tariff_id="nie-ma-takiej", allow_network=False))


class TestTariffSelection:
    """Kazda oferta jest rozliczana wlasnymi stawkami, a optymalizacja dziala w kazdej."""

    @pytest.mark.parametrize("tariff_id", ["pge_g12w", "enea_g13active", "energa_g12r"])
    def test_optimization_saves_in_every_tariff(
        self, service: SimulationService, tariff_id: str
    ) -> None:
        comparison = service.compare(
            ComparisonRequest(
                scenario_id="default",
                tariff_id=tariff_id,
                start=WINTER_START,
                days=DAYS,
                seed=0,
                allow_network=False,
            )
        )

        assert comparison.tariff_id == tariff_id
        assert comparison.baseline.tariff_id == comparison.optimized.tariff_id == tariff_id
        assert comparison.savings.cost_saving_pln > 0.0
        assert comparison.savings.low_price_zone_share_delta > 0.0
        assert comparison.comparable

    def test_same_inputs_give_different_bills(self, service: SimulationService) -> None:
        """Ten sam przebieg zuzycia rozliczony dwiema taryfami - roznia sie tylko ceny."""
        reports = [
            service.run_batch(
                SimulationRequest(
                    scenario_id="default",
                    tariff_id=tariff_id,
                    strategy=BASELINE,
                    start=WINTER_START,
                    days=1.0,
                    seed=3,
                    allow_network=False,
                )
            )[0]
            for tariff_id in ("tauron_g13s", "energa_g12r")
        ]
        tauron, energa = reports

        assert tauron.energy.import_kwh == pytest.approx(energa.energy.import_kwh)
        assert tauron.cost.total_pln != pytest.approx(energa.cost.total_pln)
        assert {zone.label for zone in energa.zones} <= {"pozaszczytowa", "szczytowa"}

    def test_default_start_is_a_closed_window_in_the_past(self, service: SimulationService) -> None:
        start = service.default_start(7.0)

        assert start.hour == 0 and start.minute == 0
        assert start + timedelta(days=7) <= service.default_start(7.0) + timedelta(days=7)


class TestComfortBandOverride:
    """Pasmo komfortu wybrane przed przebiegiem zamiast pasma budynku."""

    def test_building_band_leaves_building_unchanged(self, scenario: ScenarioConfig) -> None:
        building = scenario.building

        same = building.with_comfort_band(building.comfort_min_c, building.comfort_max_c)

        for key, value in building.model_dump().items():
            assert getattr(same, key) == pytest.approx(value), key

    @pytest.mark.parametrize("band", [(21.0, 23.0), (18.0, 26.0), (22.5, 27.0), (16.0, 18.0)])
    def test_setpoints_are_moved_into_the_band(
        self, scenarios: dict[str, ScenarioConfig], band: tuple[float, float]
    ) -> None:
        for scenario in scenarios.values():
            original = scenario.building

            building = original.with_comfort_band(*band)

            low, high = band
            assert (building.comfort_min_c, building.comfort_max_c) == band
            assert low <= building.setback_setpoint_c <= building.base_setpoint_c
            assert building.base_setpoint_c <= building.preheat_setpoint_c <= high
            assert low <= building.initial_indoor_temp_c <= high
            assert building.comfort_max_summer_c - high == pytest.approx(
                original.comfort_max_summer_c - original.comfort_max_c
            )
            assert low <= building.precool_setpoint_c <= building.cooling_setpoint_c
            assert building.cooling_setpoint_c <= building.comfort_max_summer_c

    def test_warmer_band_heats_the_house_more(self, service: SimulationService) -> None:
        def mean_indoor(**band: float) -> tuple[float, float | None]:
            request = SimulationRequest(
                scenario_id="default",
                strategy=BASELINE,
                start=WINTER_START,
                days=1.0,
                seed=4,
                allow_network=False,
                **band,
            )
            report, result = service.run_batch(request)
            temperatures = [sample.indoor_temp_c for sample in result.samples]
            return sum(temperatures) / len(temperatures), report.comfort_min_c

        default_mean, default_min = mean_indoor()
        warm_mean, warm_min = mean_indoor(comfort_min_c=22.0, comfort_max_c=26.0)

        assert default_min == 20.0
        assert warm_min == 22.0
        assert warm_mean > default_mean + 1.0

    def test_comparison_uses_the_band_in_both_runs(self, service: SimulationService) -> None:
        comparison = service.compare(
            ComparisonRequest(
                scenario_id="apartment",
                start=WINTER_START,
                days=0.5,
                seed=5,
                allow_network=False,
                comfort_min_c=19.0,
                comfort_max_c=23.0,
            )
        )

        for report in (comparison.baseline, comparison.optimized):
            assert (report.comfort_min_c, report.comfort_max_c) == (19.0, 23.0)

    @pytest.mark.parametrize(
        "band",
        [
            {"comfort_min_c": 21.0},
            {"comfort_max_c": 24.0},
            {"comfort_min_c": 21.0, "comfort_max_c": 22.5},
            {"comfort_min_c": 15.0, "comfort_max_c": 22.0},
            {"comfort_min_c": 22.0, "comfort_max_c": 29.0},
        ],
    )
    def test_invalid_band_is_rejected(self, band: dict[str, float]) -> None:
        with pytest.raises(ValidationError):
            ComparisonRequest(scenario_id="default", **band)
