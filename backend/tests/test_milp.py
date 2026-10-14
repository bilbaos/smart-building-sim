"""Testy optymalizacji MILP.

Model jest sprawdzany na dwoch poziomach. Najpierw same rozwiazanie zadania
programowania calkowitoliczbowego na danych zbudowanych w tescie - tak widac, czy
ograniczenia (termin, zaleznosc urzadzen, moc przylacza) rzeczywiscie dzialaja i czy
decyzje sa podejmowane wspolnie, a nie po kolei. Potem cala strategia w przebiegu
symulacji: musi byc tansza od scenariusza bazowego, powtarzalna i odporna na brak
solvera.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from conftest import WINTER_START  # katalog testow jest w sciezce importu pytest

from app.control import milp
from app.control.milp import (
    SLOT_MINUTES,
    ApplianceTask,
    ChargeTask,
    MilpStrategy,
    _solve_model,
)
from app.control.registry import BASELINE, OPTIMIZED_MILP, build_strategy
from app.metrics.comparison import build_comparison
from app.metrics.report import build_report
from app.services.simulation_service import SimulationService
from app.simulation.devices.charger import InterruptibleCharger
from app.simulation.devices.shiftable import ShiftableAppliance
from app.simulation.runner import SimulationConfig, SimulationResult
from app.simulation.scenario import (
    ChargerConfig,
    PhaseConfig,
    ScenarioConfig,
    ShiftableApplianceConfig,
)
from app.tariff.registry import TariffRegistry

CURVE_START = datetime(2026, 1, 12, 0, 0)
SLOTS = 8
DAYS = 1.0


# ----------------------------------------------------------------------
# Pomocnicze konstruktory zadan modelu
# ----------------------------------------------------------------------
def appliance(device_id: str, minutes: int, power_kw: float) -> ShiftableAppliance:
    return ShiftableAppliance(
        ShiftableApplianceConfig.model_validate(
            {
                "id": device_id,
                "name": device_id,
                "phases": [PhaseConfig(name="cykl", minutes=minutes, power_kw=power_kw)],
            }
        )
    )


def charger(device_id: str, power_kw: float, min_power_kw: float = 0.0) -> InterruptibleCharger:
    return InterruptibleCharger(
        ChargerConfig.model_validate(
            {
                "id": device_id,
                "name": device_id,
                "capacity_kwh": 60.0,
                "max_power_kw": power_kw,
                "min_power_kw": min_power_kw,
                "efficiency": 1.0,
            }
        )
    )


def appliance_task(
    device: ShiftableAppliance,
    *,
    slot_costs: dict[int, float],
    power_kw: float,
    duration_slots: int = 1,
    parent_id: str | None = None,
) -> ApplianceTask:
    """Zadanie AGD o kandydatach startu rownych poczatkom kwadransow.

    Koszt i profil mocy podawane sa wprost, dzieki czemu test opisuje sam model
    optymalizacji, a nie taryfe ani profil fazowy urzadzenia.
    """
    task = ApplianceTask(
        device=device,
        duration_minutes=duration_slots * SLOT_MINUTES,
        curve_start=CURVE_START,
        offsets=[slot * SLOT_MINUTES for slot in sorted(slot_costs)],
        parent_id=parent_id,
    )
    for slot, cost in slot_costs.items():
        offset = slot * SLOT_MINUTES
        task.cost[offset] = cost
        peaks = [0.0] * SLOTS
        for occupied in range(slot, min(slot + duration_slots, SLOTS)):
            peaks[occupied] = power_kw
        task.slot_peak[offset] = peaks
    return task


def charge_task(
    device: InterruptibleCharger,
    *,
    minutes_needed: float,
    slot_prices: dict[int, float],
) -> ChargeTask:
    task = ChargeTask(device=device, minutes_needed=minutes_needed, slots=sorted(slot_prices))
    for slot, price in slot_prices.items():
        start = CURVE_START + timedelta(minutes=slot * SLOT_MINUTES)
        task.available_minutes[slot] = float(SLOT_MINUTES)
        task.cost[slot] = price * device.config.max_power_kw * SLOT_MINUTES / 60.0
        task.window[slot] = (start, start + timedelta(minutes=SLOT_MINUTES))
    return task


def solve(
    *,
    appliance_tasks: list[ApplianceTask] | None = None,
    charge_tasks: list[ChargeTask] | None = None,
    limit_kw: float = 100.0,
    reserved_kw: list[float] | None = None,
) -> milp.Schedule:
    schedule = _solve_model(
        appliance_tasks=appliance_tasks or [],
        charge_tasks=charge_tasks or [],
        reserved_peak_kw=reserved_kw if reserved_kw is not None else [0.0] * SLOTS,
        limit_kw=limit_kw,
        time_limit_s=10.0,
    )
    assert schedule is not None, "solver nie znalazl rozwiazania"
    return schedule


def slot_of(moment: datetime) -> int:
    return int((moment - CURVE_START).total_seconds() // 60) // SLOT_MINUTES


# ----------------------------------------------------------------------
# Model optymalizacji
# ----------------------------------------------------------------------
class TestScheduleModel:
    def test_picks_the_cheapest_start(self) -> None:
        task = appliance_task(
            appliance("pralka", SLOT_MINUTES, 2.0),
            slot_costs={0: 1.0, 3: 0.4, 6: 0.9},
            power_kw=2.0,
        )

        schedule = solve(appliance_tasks=[task])

        assert slot_of(schedule.appliance_starts["pralka"]) == 3

    def test_power_limit_separates_two_appliances(self) -> None:
        """Oba urzadzenia sa najtansze w tym samym kwadransie, ale nie zmieszcza sie razem."""
        first = appliance_task(
            appliance("pralka", SLOT_MINUTES, 2.0),
            slot_costs={2: 0.4, 5: 0.5},
            power_kw=2.0,
        )
        second = appliance_task(
            appliance("zmywarka", SLOT_MINUTES, 2.0),
            slot_costs={2: 0.4, 5: 0.6},
            power_kw=2.0,
        )

        schedule = solve(appliance_tasks=[first, second], limit_kw=3.0)
        slots = {
            device_id: slot_of(start) for device_id, start in schedule.appliance_starts.items()
        }

        assert slots["pralka"] != slots["zmywarka"]
        # Model przenosi urzadzenie o mniejszej roznicy kosztu - decyzja jest wspolna,
        # a nie podejmowana w kolejnosci zgloszen.
        assert slots["pralka"] == 5
        assert slots["zmywarka"] == 2

    def test_dependency_starts_child_after_parent(self) -> None:
        parent = appliance_task(
            appliance("pralka", 2 * SLOT_MINUTES, 1.0),
            slot_costs={0: 0.2, 4: 0.5},
            power_kw=1.0,
            duration_slots=2,
        )
        child = appliance_task(
            appliance("suszarka", SLOT_MINUTES, 1.0),
            slot_costs={0: 0.1, 2: 0.3, 5: 0.4},
            power_kw=1.0,
            parent_id="pralka",
        )

        schedule = solve(appliance_tasks=[parent, child])
        washer = schedule.appliance_starts["pralka"]
        dryer = schedule.appliance_starts["suszarka"]

        assert dryer >= washer + timedelta(minutes=2 * SLOT_MINUTES)

    def test_charger_gets_the_cheapest_slots(self) -> None:
        device = charger("wallbox", 7.4)
        task = charge_task(
            device,
            minutes_needed=30.0,
            slot_prices={0: 1.0, 1: 0.9, 2: 0.2, 3: 0.3, 4: 1.2},
        )

        schedule = solve(charge_tasks=[task])
        windows = schedule.charge_windows["wallbox"]
        covered = sum((end - start).total_seconds() / 60.0 for start, end in windows)

        assert covered >= 30.0
        assert [slot_of(start) for start, _ in windows] == [2]
        assert windows[0][1] - windows[0][0] == timedelta(minutes=30)

    def test_charging_yields_the_slot_to_an_appliance(self) -> None:
        """Przy ciasnym limicie mocy tanszy kwadrans dostaje odbiornik, ktory zyska wiecej.

        Po starcie cyklu zostaje 5 kW, a ladowarka nie moze pracowac ponizej 6 kW, wiec
        ladowanie w tym kwadransie jest niemozliwe.
        """
        device = charger("wallbox", 7.0, min_power_kw=6.0)
        charge = charge_task(device, minutes_needed=15.0, slot_prices={1: 0.2, 4: 0.25})
        cycle = appliance_task(
            appliance("piekarnik", SLOT_MINUTES, 3.0),
            slot_costs={1: 0.2, 4: 2.0},
            power_kw=3.0,
        )

        schedule = solve(appliance_tasks=[cycle], charge_tasks=[charge], limit_kw=8.0)

        assert slot_of(schedule.appliance_starts["piekarnik"]) == 1
        assert [slot_of(start) for start, _ in schedule.charge_windows["wallbox"]] == [4]

    def test_charging_uses_the_power_left_by_an_appliance(self) -> None:
        """Bez dolnego limitu mocy ladowarka bierze w tanszym kwadransie moc pozostala."""
        device = charger("wallbox", 7.0)
        charge = charge_task(device, minutes_needed=15.0, slot_prices={1: 0.2, 4: 0.25})
        cycle = appliance_task(
            appliance("piekarnik", SLOT_MINUTES, 3.0),
            slot_costs={1: 0.2, 4: 2.0},
            power_kw=3.0,
        )

        schedule = solve(appliance_tasks=[cycle], charge_tasks=[charge], limit_kw=8.0)
        power_by_slot = {
            slot_of(start): power_kw for start, _, power_kw in schedule.charge_power["wallbox"]
        }
        delivered_kwh = sum(power_kw * SLOT_MINUTES / 60.0 for power_kw in power_by_slot.values())

        assert slot_of(schedule.appliance_starts["piekarnik"]) == 1
        assert power_by_slot[1] == pytest.approx(5.0)
        assert delivered_kwh == pytest.approx(7.0 * 15.0 / 60.0)

    def test_full_power_charger_shares_a_partially_occupied_connection(self) -> None:
        """Wallbox o mocy rownej przylaczu laduje moca pozostala, zamiast przekraczac limit."""
        device = charger("wallbox", 11.0, min_power_kw=4.14)
        task = charge_task(device, minutes_needed=30.0, slot_prices={0: 0.5, 1: 0.5, 2: 0.5})
        reserved = [3.0] * SLOTS

        schedule = solve(charge_tasks=[task], limit_kw=11.0, reserved_kw=reserved)
        delivered_kwh = sum(
            power_kw * (end - start).total_seconds() / 3600.0
            for start, end, power_kw in schedule.charge_power["wallbox"]
        )

        assert all(power_kw <= 8.0 + 1e-6 for _, _, power_kw in schedule.charge_power["wallbox"])
        assert delivered_kwh == pytest.approx(11.0 * 30.0 / 60.0)

    def test_reserved_load_is_deducted_from_the_limit(self) -> None:
        reserved = [0.0] * SLOTS
        reserved[2] = 9.0
        task = appliance_task(
            appliance("pralka", SLOT_MINUTES, 2.0),
            slot_costs={2: 0.1, 6: 0.5},
            power_kw=2.0,
        )

        schedule = solve(appliance_tasks=[task], limit_kw=10.0, reserved_kw=reserved)

        assert slot_of(schedule.appliance_starts["pralka"]) == 6

    def test_work_is_scheduled_even_when_the_limit_is_already_exceeded(self) -> None:
        """Ograniczenie mocy jest miekkie: zadania nie wolno zgubic.

        Prognoza obciazenia nieprzesuwalnego moze sama wyczerpac moc przylacza. Model
        dopuszcza wtedy przekroczenie z kara, bo w rzeczywistej instalacji zadziala uklad
        zarzadzania moca, a niewykonany cykl AGD bylby naruszeniem komfortu.
        """
        task = appliance_task(
            appliance("pralka", SLOT_MINUTES, 2.0),
            slot_costs={1: 0.3},
            power_kw=2.0,
        )

        schedule = solve(appliance_tasks=[task], limit_kw=1.0, reserved_kw=[2.0] * SLOTS)

        assert slot_of(schedule.appliance_starts["pralka"]) == 1

    def test_shortfall_is_accepted_when_the_horizon_is_too_short(self) -> None:
        device = charger("wallbox", 7.4)
        task = charge_task(device, minutes_needed=120.0, slot_prices={0: 0.5, 1: 0.5})

        schedule = solve(charge_tasks=[task])
        covered = sum(
            (end - start).total_seconds() / 60.0
            for start, end in schedule.charge_windows["wallbox"]
        )

        assert covered == pytest.approx(30.0)


# ----------------------------------------------------------------------
# Strategia w przebiegu symulacji
# ----------------------------------------------------------------------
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
) -> tuple[SimulationResult, object]:
    config = SimulationConfig(
        scenario_id=scenario.id,
        tariff_id=scenario.default_tariff_id,
        strategy=strategy,
        start=WINTER_START,
        days=days,
        seed=seed,
    )
    shared = service.build_shared_inputs(
        scenario, config.start, config.end, config.seed, allow_network=False
    )
    runner = service.build_runner(scenario=scenario, config=config, shared=shared)
    return runner.run_batch(), runner.strategy


class TestMilpStrategy:
    def test_registry_builds_the_strategy(self) -> None:
        strategy = build_strategy(OPTIMIZED_MILP)

        assert isinstance(strategy, MilpStrategy)
        assert strategy.name == OPTIMIZED_MILP

    def test_run_is_cheaper_than_baseline(
        self,
        service: SimulationService,
        scenario: ScenarioConfig,
        tariff_registry: TariffRegistry,
    ) -> None:
        tariff = tariff_registry.get(scenario.default_tariff_id)
        baseline, _ = run(service, scenario, BASELINE)
        optimized, _ = run(service, scenario, OPTIMIZED_MILP)

        comparison = build_comparison(
            build_report(baseline, tariff), build_report(optimized, tariff)
        )

        assert comparison.savings.cost_saving_pln > 0.0
        assert comparison.optimized.comfort.is_acceptable
        assert comparison.optimized.comfort.hard_constraint_violations == 0

    def test_solver_handles_every_plan(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        _, strategy = run(service, scenario, OPTIMIZED_MILP)

        assert isinstance(strategy, MilpStrategy)
        assert strategy.solved_count > 0
        assert strategy.fallback_count == 0

    def test_same_seed_gives_identical_run(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        first, _ = run(service, scenario, OPTIMIZED_MILP)
        second, _ = run(service, scenario, OPTIMIZED_MILP)

        assert first.totals.model_dump() == second.totals.model_dump()

    def test_grid_limit_is_respected(
        self, service: SimulationService, scenario: ScenarioConfig
    ) -> None:
        result, _ = run(service, scenario, OPTIMIZED_MILP)

        assert result.totals.grid_limit_exceedance_steps == 0
        assert result.totals.peak_grid_import_kw <= scenario.grid.connection_limit_kw + 1e-6

    def test_falls_back_to_rules_without_a_solver(
        self,
        service: SimulationService,
        scenario: ScenarioConfig,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Brak solvera nie moze przerwac przebiegu ani zgubic zadania uzytkownika."""

        def unavailable(**_: object) -> None:
            raise RuntimeError("solver niedostepny")

        monkeypatch.setattr(milp, "_solve_model", unavailable)
        result, strategy = run(service, scenario, OPTIMIZED_MILP)

        assert isinstance(strategy, MilpStrategy)
        assert strategy.fallback_count > 0
        assert strategy.solved_count == 0
        assert result.comfort.hard_constraint_violations == 0
        # Kazde zgloszenie ma plan: albo cykl sie zakonczyl, albo trwa na koncu horyzontu.
        assert (
            result.comfort.completed_appliance_cycles + result.comfort.unfinished_appliance_cycles
            == result.dispatched_appliance_requests
        )
