"""Optymalizacja harmonogramu odbiornikow elastycznych metoda MILP.

Strategia regulowa planuje urzadzenia po kolei: kazde bierze najtansze wolne okno,
ktore zostalo po poprzednich. Przy ciasnym limicie mocy przylacza taka kolejnosc
decyzji potrafi zamknac droge lepszemu rozwiazaniu - pralka zajmuje najtansza
godzine, a ladowanie samochodu, ktore skorzystalo z niej znacznie bardziej, musi
przeniesc sie do godzin drozszych.

Tutaj oba rodzaje odbiornikow planowane sa razem, jako jedno zadanie programowania
calkowitoliczbowego mieszanego:

* zmienna binarna ``x[a, t]`` wybiera minute startu nieprzerywalnego cyklu AGD,
* zmienna binarna ``y[c, s]`` wlacza ladowanie w kwadransie ``s`` horyzontu, a ciagla
  ``p[c, s]`` wybiera jego moc z przedzialu od minimalnej do znamionowej ladowarki,
* ograniczenie mocy wiaze wszystkie urzadzenia w kazdym kwadransie horyzontu,
* zaleznosci miedzy urzadzeniami (suszarka po pralce) sa ograniczeniem liniowym.

Siatka kwadransowa jest kompromisem: ceny sa stale w obrebie godziny, ale moc juz nie,
a model widzacy wylacznie godziny musialby przyjac w kazdej z nich wartosc szczytowa i
odrzucalby harmonogramy w rzeczywistosci wykonalne.

Reszta sterowania - bufory termiczne, rolety i magazyn energii - pozostaje regulowa,
bo dotyczy procesow ciaglych i modeli nieliniowych (COP pompy ciepla, stratyfikacja
zasobnika), ktorych nie da sie wiernie zapisac w tym samym modelu liniowym.

Model jest przeliczany w schemacie rolling horizon, dokladnie w tych samych chwilach
co plan strategii regulowej. Gdy solver jest niedostepny, przekroczy limit czasu albo
zwroci rozwiazanie niedopuszczalne, strategia wraca do planera regulowego - system
zawsze ma plan, a przebieg pozostaje powtarzalny.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.control.planning import (
    MINUTES_IN_HOUR,
    merge_windows,
    minute_prices,
    minute_profile,
    presence_penalty,
    profile_cost,
)
from app.control.rule_based import CHARGE_POWER_EPSILON_KW, PriceAwareRuleStrategy
from app.control.strategy import ControlContext
from app.simulation.devices.base import Actions, Command
from app.simulation.devices.charger import InterruptibleCharger
from app.simulation.devices.shiftable import ShiftableAppliance
from app.simulation.world import WorldState

#: Dlugosc kwadransu, w ktorym model bilansuje moc przylacza.
SLOT_MINUTES = 15
#: Limit czasu solvera. Plan musi byc gotowy w obrebie jednego kroku symulacji,
#: takze w trybie na zywo - lepszy plan regulowy niz zamrozony interfejs.
SOLVER_TIME_LIMIT_S = 5.0
#: Kara za kazda minute ladowania niezmieszczona w horyzoncie (ograniczenie miekkie).
SHORTFALL_PENALTY_PLN_PER_MINUTE = 5.0
#: Kara za kilowat przekroczenia mocy przylacza. Wyzsza niz jakakolwiek cena energii,
#: wiec solver siega po nia tylko wtedy, gdy inaczej nie da sie wykonac zadania.
OVERLOAD_PENALTY_PLN_PER_KW = 50.0
#: Preferencja wczesniejszego terminu przy rownym koszcie - zapewnia jednoznaczny wynik.
TIE_BREAK_PLN = 1e-6


@dataclass
class ApplianceTask:
    """Nieprzerywalny cykl AGD do wstawienia w horyzont planowania."""

    device: ShiftableAppliance
    duration_minutes: int
    #: Poczatek krzywej cen - minuty startu liczone sa wzgledem tej chwili.
    curve_start: datetime
    offsets: list[int]
    #: Koszt uruchomienia cyklu w danej minucie (energia plus kara za obecnosc domownikow).
    cost: dict[int, float] = field(default_factory=dict)
    #: Moc szczytowa cyklu w kolejnych kwadransach horyzontu dla danej minuty startu.
    slot_peak: dict[int, list[float]] = field(default_factory=dict)
    #: Identyfikator urzadzenia nadrzednego, jesli jest planowane w tym samym modelu.
    parent_id: str | None = None

    def start_at(self, offset_minutes: int) -> datetime:
        return self.curve_start + timedelta(minutes=offset_minutes)


@dataclass
class ChargeTask:
    """Zapotrzebowanie ladowarki na czas pracy pelna moca."""

    device: InterruptibleCharger
    minutes_needed: float
    slots: list[int]
    #: Liczba minut kwadransu, w ktorych ladowanie jest dopuszczalne (po terminie zero).
    available_minutes: dict[int, float] = field(default_factory=dict)
    cost: dict[int, float] = field(default_factory=dict)
    window: dict[int, tuple[datetime, datetime]] = field(default_factory=dict)


@dataclass
class Schedule:
    """Rozwiazanie modelu przetlumaczone na jezyk komend urzadzen."""

    appliance_starts: dict[str, datetime] = field(default_factory=dict)
    charge_windows: dict[str, list[tuple[datetime, datetime]]] = field(default_factory=dict)
    #: Kwadranse ladowania z moca wybrana przez model - podstawa rezerwacji mocy.
    charge_power: dict[str, list[tuple[datetime, datetime, float]]] = field(default_factory=dict)


class MilpStrategy(PriceAwareRuleStrategy):
    """Planer odbiornikow elastycznych oparty na modelu MILP."""

    name = "optimized_milp"

    def __init__(self, *, solver_time_limit_s: float = SOLVER_TIME_LIMIT_S, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.solver_time_limit_s = solver_time_limit_s
        #: Liczba planowan, w ktorych trzeba bylo skorzystac z planera regulowego.
        self.fallback_count = 0
        self.solved_count = 0

    def reset(self, world: WorldState) -> None:
        super().reset(world)
        self.fallback_count = 0
        self.solved_count = 0

    def _plan_flexible(self, ctx: ControlContext) -> list[Command]:
        appliances = self._pending_appliances(ctx)
        chargers = self._charger_candidates(ctx)
        if not appliances and not chargers:
            return []

        schedule = self._solve(ctx, appliances, chargers)
        if schedule is None:
            self.fallback_count += 1
            return super()._plan_flexible(ctx)

        self.solved_count += 1
        return self._commands_from_schedule(appliances, chargers, schedule)

    # ------------------------------------------------------------------
    # Budowa modelu
    # ------------------------------------------------------------------
    def _solve(
        self,
        ctx: ControlContext,
        appliances: list[ShiftableAppliance],
        chargers: list[InterruptibleCharger],
    ) -> Schedule | None:
        appliance_tasks = self._appliance_tasks(ctx, appliances)
        charge_tasks = self._charge_tasks(ctx, chargers)
        if not appliance_tasks and not charge_tasks:
            return Schedule()

        try:
            return _solve_model(
                appliance_tasks=appliance_tasks,
                charge_tasks=charge_tasks,
                reserved_peak_kw=self._reserved_slot_peak(ctx),
                limit_kw=ctx.grid_limit_kw,
                time_limit_s=self.solver_time_limit_s,
            )
        except Exception:  # solver moze byc niedostepny albo przerwac prace
            return None

    def _reserved_slot_peak(self, ctx: ControlContext) -> list[float]:
        """Moc juz zajeta w kolejnych kwadransach horyzontu.

        Obejmuje prognoze obciazenia nieprzesuwalnego oraz decyzje podjete wczesniej,
        ktorych planer nie cofa. W obrebie kwadransu liczy sie wartosc szczytowa: model
        nie zna rozkladu mocy w minutach, wiec w te strone musi byc zachowawczy.
        """
        slots = len(ctx.prices) * MINUTES_IN_HOUR // SLOT_MINUTES
        reserved = self._table.snapshot(ctx.prices.start, slots * SLOT_MINUTES)
        peaks = [0.0] * slots
        for index, power_kw in enumerate(reserved):
            slot = index // SLOT_MINUTES
            peaks[slot] = max(peaks[slot], power_kw)
        return peaks

    def _appliance_tasks(
        self, ctx: ControlContext, devices: list[ShiftableAppliance]
    ) -> list[ApplianceTask]:
        if not devices:
            return []

        prices = minute_prices(ctx.prices)
        horizon_minutes = len(prices)
        slots = horizon_minutes // SLOT_MINUTES
        curve_start = ctx.prices.start
        planned_ids = {device.id for device in devices}

        tasks: list[ApplianceTask] = []
        for device in devices:
            profile = minute_profile(device.config.phases)
            if not profile:
                continue
            duration = len(profile)

            parent = device.parent
            parent_id = parent.id if parent is not None and parent.id in planned_ids else None
            earliest = ctx.now
            if parent is not None and parent_id is None:
                # Rodzic jest juz zaplanowany lub pracuje - jego koniec jest danymi wejsciowymi.
                earliest = max(earliest, self._parent_release(parent, {}, ctx.now))

            deadline = device.deadline() or (curve_start + timedelta(minutes=horizon_minutes))
            latest = min(
                deadline - timedelta(minutes=duration),
                curve_start + timedelta(minutes=horizon_minutes - duration),
            )
            if latest < earliest:
                # Termin jest juz nierealny - zostaje najwczesniejszy mozliwy start.
                latest = earliest

            first = max(0, _minutes_between(curve_start, earliest))
            last = max(first, _minutes_between(curve_start, latest))
            offsets = list(range(first, last + 1, max(1, self.candidate_step_minutes)))
            if not offsets:
                continue

            penalty: dict[int, float] = {}
            if device.config.prefer_absent:
                penalty = presence_penalty(
                    curve_start=curve_start,
                    horizon_minutes=horizon_minutes,
                    duration_minutes=duration,
                    household=ctx.world.scenario.household,
                    calendar=self.calendar,
                    penalty_pln=self.absent_penalty_pln,
                    step_minutes=self.candidate_step_minutes,
                )

            task = ApplianceTask(
                device=device,
                duration_minutes=duration,
                curve_start=curve_start,
                offsets=offsets,
                parent_id=parent_id,
            )
            for offset in offsets:
                task.cost[offset] = (
                    profile_cost(profile, prices, offset)
                    + penalty.get(offset, 0.0)
                    + TIE_BREAK_PLN * offset
                )
                task.slot_peak[offset] = _slot_peak(profile, offset, slots)
            tasks.append(task)

        return tasks

    def _charge_tasks(
        self, ctx: ControlContext, devices: list[InterruptibleCharger]
    ) -> list[ChargeTask]:
        tasks: list[ChargeTask] = []
        curve = ctx.prices
        slots = len(curve) * MINUTES_IN_HOUR // SLOT_MINUTES

        for device in devices:
            minutes_needed = device.minutes_needed()
            if minutes_needed <= 0.0:
                continue

            deadline = device.current_deadline or curve.end
            power_kw = device.config.max_power_kw
            task = ChargeTask(device=device, minutes_needed=minutes_needed, slots=[])
            for index in range(slots):
                slot_start = max(curve.start + timedelta(minutes=index * SLOT_MINUTES), ctx.now)
                slot_end = min(
                    curve.start + timedelta(minutes=(index + 1) * SLOT_MINUTES), deadline
                )
                minutes = int((slot_end - slot_start).total_seconds() // 60)
                if minutes <= 0:
                    continue
                task.slots.append(index)
                task.available_minutes[index] = float(minutes)
                task.cost[index] = (
                    curve.point_at(slot_start).total * power_kw * minutes / MINUTES_IN_HOUR
                    + TIE_BREAK_PLN * index
                )
                task.window[index] = (slot_start, slot_end)
            if task.slots:
                tasks.append(task)

        return tasks

    # ------------------------------------------------------------------
    # Wykonanie planu
    # ------------------------------------------------------------------
    def _commands_from_schedule(
        self,
        appliances: list[ShiftableAppliance],
        chargers: list[InterruptibleCharger],
        schedule: Schedule,
    ) -> list[Command]:
        commands: list[Command] = []

        for device in appliances:
            start = schedule.appliance_starts.get(device.id)
            if start is None:
                continue
            self._table.reserve(device.id, start, minute_profile(device.config.phases))
            commands.append(Command(device.id, Actions.SCHEDULE, {"start": start}))

        for charger in chargers:
            windows = schedule.charge_windows.get(charger.id, [])
            # Plan zapisujemy takze wtedy, gdy model nie wskazal zadnego okna - inaczej
            # ta sama ladowarka byla by przeliczana w kazdym kroku symulacji.
            self._charger_plans[charger.id] = charger.current_deadline
            if not windows:
                continue
            self._table.release(charger.id)
            for start, end, power_kw in schedule.charge_power.get(charger.id, []):
                self._table.reserve_window(charger.id, start, end, power_kw)
            commands.append(Command(charger.id, Actions.SET_CHARGE_WINDOWS, {"windows": windows}))

        return commands


def _solve_model(
    *,
    appliance_tasks: list[ApplianceTask],
    charge_tasks: list[ChargeTask],
    reserved_peak_kw: list[float],
    limit_kw: float,
    time_limit_s: float,
) -> Schedule | None:
    """Buduje i rozwiazuje model; ``None`` oznacza brak wiarygodnego rozwiazania."""
    import pulp

    slot_count = len(reserved_peak_kw)
    problem = pulp.LpProblem("harmonogram_odbiornikow", pulp.LpMinimize)
    objective: list[pulp.LpAffineExpression] = []

    starts: dict[tuple[int, int], pulp.LpVariable] = {}
    for task_index, task in enumerate(appliance_tasks):
        for offset in task.offsets:
            variable = pulp.LpVariable(f"start_{task_index}_{offset}", cat=pulp.LpBinary)
            starts[(task_index, offset)] = variable
            objective.append(task.cost[offset] * variable)
        # Kazdy zgloszony cykl musi zostac wykonany - dlatego rownosc, nie nierownosc.
        problem += (
            pulp.lpSum(starts[(task_index, offset)] for offset in task.offsets) == 1,
            f"cykl_{task_index}",
        )

    index_by_id = {task.device.id: number for number, task in enumerate(appliance_tasks)}
    for task_index, task in enumerate(appliance_tasks):
        if task.parent_id is None:
            continue
        parent_index = index_by_id[task.parent_id]
        parent = appliance_tasks[parent_index]
        child_start = pulp.lpSum(offset * starts[(task_index, offset)] for offset in task.offsets)
        parent_finish = pulp.lpSum(
            (offset + parent.duration_minutes) * starts[(parent_index, offset)]
            for offset in parent.offsets
        )
        problem += (child_start >= parent_finish, f"zaleznosc_{task_index}")

    charge: dict[tuple[int, int], pulp.LpVariable] = {}
    charge_kw: dict[tuple[int, int], pulp.LpVariable] = {}
    for charge_index, job in enumerate(charge_tasks):
        max_kw = job.device.config.max_power_kw
        min_kw = min(job.device.config.min_power_kw, max_kw)
        for slot in job.slots:
            active = pulp.LpVariable(f"ladowanie_{charge_index}_{slot}", cat=pulp.LpBinary)
            level = pulp.LpVariable(
                f"moc_ladowania_{charge_index}_{slot}", lowBound=0.0, upBound=max_kw
            )
            charge[(charge_index, slot)] = active
            charge_kw[(charge_index, slot)] = level
            # Moc ladowania jest ciagla, ale wlaczona ladowarka nie schodzi ponizej minimum
            # (6 A dla samochodu) - stad zmienna binarna wlaczenia.
            problem += (level <= max_kw * active, f"moc_max_{charge_index}_{slot}")
            problem += (level >= min_kw * active, f"moc_min_{charge_index}_{slot}")
            objective.append(job.cost[slot] / max_kw * level + TIE_BREAK_PLN * active)
        shortfall = pulp.LpVariable(f"niedobor_{charge_index}", lowBound=0.0)
        objective.append(SHORTFALL_PENALTY_PLN_PER_MINUTE * shortfall)
        # Zapotrzebowanie jest wyrazone w minutach pracy pelna moca, wiec kwadrans
        # ladowania moca czesciowa pokrywa je proporcjonalnie. Nadwyzka jest nieszkodliwa:
        # ladowarka konczy prace po osiagnieciu celu.
        problem += (
            pulp.lpSum(
                job.available_minutes[slot] / max_kw * charge_kw[(charge_index, slot)]
                for slot in job.slots
            )
            + shortfall
            >= job.minutes_needed,
            f"energia_{charge_index}",
        )

    for slot in range(slot_count):
        contributions: list[pulp.LpAffineExpression] = []
        for task_index, task in enumerate(appliance_tasks):
            for offset in task.offsets:
                peak = task.slot_peak[offset][slot]
                if peak > 0.0:
                    contributions.append(peak * starts[(task_index, offset)])
        for charge_index, job in enumerate(charge_tasks):
            if slot in job.available_minutes:
                contributions.append(charge_kw[(charge_index, slot)])
        if not contributions:
            continue
        overload = pulp.LpVariable(f"przekroczenie_{slot}", lowBound=0.0)
        objective.append(OVERLOAD_PENALTY_PLN_PER_KW * overload)
        problem += (
            pulp.lpSum(contributions) <= limit_kw - reserved_peak_kw[slot] + overload,
            f"moc_{slot}",
        )

    problem += pulp.lpSum(objective)

    solver = pulp.PULP_CBC_CMD(msg=False, timeLimit=time_limit_s)
    status = problem.solve(solver)
    if pulp.LpStatus[status] != "Optimal":
        return None

    schedule = Schedule()
    for task_index, task in enumerate(appliance_tasks):
        chosen = [offset for offset in task.offsets if _is_set(starts[(task_index, offset)])]
        if len(chosen) != 1:
            return None
        schedule.appliance_starts[task.device.id] = task.start_at(chosen[0])

    for charge_index, job in enumerate(charge_tasks):
        reservations: list[tuple[datetime, datetime, float]] = []
        for slot in job.slots:
            level = pulp.value(charge_kw[(charge_index, slot)]) or 0.0
            if _is_set(charge[(charge_index, slot)]) and level > CHARGE_POWER_EPSILON_KW:
                start, end = job.window[slot]
                reservations.append((start, end, float(level)))
        schedule.charge_windows[job.device.id] = merge_windows(
            [(start, end) for start, end, _ in reservations]
        )
        schedule.charge_power[job.device.id] = reservations

    return schedule


def _is_set(variable: object) -> bool:
    """Czy zmienna binarna zostala wybrana (solver zwraca wartosci zmiennoprzecinkowe)."""
    import pulp

    value = pulp.value(variable)
    return value is not None and value > 0.5


def _slot_peak(profile: list[float], offset_minutes: int, slot_count: int) -> list[float]:
    """Moc szczytowa profilu w kolejnych kwadransach przy starcie w danej minucie."""
    peaks = [0.0] * slot_count
    for index, power_kw in enumerate(profile):
        slot = (offset_minutes + index) // SLOT_MINUTES
        if 0 <= slot < slot_count:
            peaks[slot] = max(peaks[slot], power_kw)
    return peaks


def _minutes_between(start: datetime, end: datetime) -> int:
    return int((end - start).total_seconds() // 60)
