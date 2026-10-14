"""Urzadzenia przesuwalne o nieprzerywalnym cyklu.

Pralka, suszarka, zmywarka i odkurzacz automatyczny sa modelowane jednym typem
urzadzenia opisanym profilem faz (czas trwania i moc kazdej fazy). Cyklu nie mozna
przerwac - raz uruchomiony musi dobiec do konca, co jest kluczowym ograniczeniem
dla optymalizatora.

Urzadzenie samo pilnuje momentu startu oraz zaleznosci od urzadzenia nadrzednego
(suszarka nie ruszy przed koncem prania), dzieki czemu strategia sterowania moze
ograniczyc sie do wskazania godziny rozpoczecia.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from app.simulation.devices.base import (
    Actions,
    Command,
    Device,
    DeviceCategory,
    DeviceContext,
    DeviceState,
)
from app.simulation.environment.events import ApplianceRequest
from app.simulation.scenario import PhaseConfig, ShiftableApplianceConfig

BUSY_STATES = (DeviceState.PENDING, DeviceState.SCHEDULED, DeviceState.RUNNING)


class ShiftableAppliance(Device):
    """Urzadzenie AGD o nieprzerywalnym cyklu, ktore mozna przesunac w czasie."""

    category = DeviceCategory.SHIFTABLE

    def __init__(self, config: ShiftableApplianceConfig) -> None:
        super().__init__(
            device_id=config.id,
            name=config.name,
            room=config.room,
            icon=config.icon,
            enabled=config.enabled,
        )
        self.config = config
        self.parent: ShiftableAppliance | None = None
        self._phases = _phase_bounds(config.phases)

        self.pending_request: ApplianceRequest | None = None
        self.current_deadline: datetime | None = None
        self.planned_start: datetime | None = None
        self.completed_cycles = 0
        self.deadline_misses = 0
        self.total_late_minutes = 0.0
        self.last_completed_at: datetime | None = None
        self._queue: list[ApplianceRequest] = []
        self._asap = False
        self._elapsed_minutes = 0.0

    # ------------------------------------------------------------------
    # Cykl zycia
    # ------------------------------------------------------------------
    def reset(self) -> None:
        super().reset()
        self.pending_request = None
        self.current_deadline = None
        self.planned_start = None
        self.completed_cycles = 0
        self.deadline_misses = 0
        self.total_late_minutes = 0.0
        self.last_completed_at = None
        self._queue = []
        self._asap = False
        self._elapsed_minutes = 0.0

    def set_parent(self, parent: ShiftableAppliance) -> None:
        """Ustawia urzadzenie nadrzedne, ktorego cykl musi sie zakonczyc przed startem."""
        self.parent = parent

    @property
    def duration_minutes(self) -> int:
        return self.config.duration_minutes

    @property
    def cycle_energy_kwh(self) -> float:
        return self.config.cycle_energy_kwh

    @property
    def is_busy(self) -> bool:
        """Urzadzenie ma zgloszenie w toku (oczekuje, jest zaplanowane lub pracuje)."""
        return self.state in BUSY_STATES

    @property
    def remaining_minutes(self) -> float:
        if self.state is not DeviceState.RUNNING:
            return float(self.duration_minutes)
        return max(0.0, self.duration_minutes - self._elapsed_minutes)

    # ------------------------------------------------------------------
    # Zgloszenia i komendy
    # ------------------------------------------------------------------
    def request_cycle(self, request: ApplianceRequest) -> None:
        """Przyjmuje zgloszenie uzytkownika (spelnia ``ApplianceRequestReceiver``)."""
        if self.is_busy:
            self._queue.append(request)
            return
        self._activate(request)

    def _activate(self, request: ApplianceRequest) -> None:
        self.pending_request = request
        self.current_deadline = request.deadline
        self.planned_start = None
        self._asap = False
        self._elapsed_minutes = 0.0
        self.state = DeviceState.PENDING

    def apply(self, command: Command) -> None:
        if command.action == Actions.SCHEDULE:
            self._schedule(command.payload.get("start"))
        elif command.action == Actions.START:
            self._schedule(None)
        elif command.action == Actions.CANCEL:
            self._cancel()

    def _schedule(self, start: Any) -> None:
        """Planuje start cyklu; ``start`` rowne ``None`` oznacza najwczesniej jak sie da."""
        if self.state not in (DeviceState.PENDING, DeviceState.SCHEDULED):
            return
        if isinstance(start, datetime):
            self.planned_start = start
            self._asap = False
        else:
            self.planned_start = None
            self._asap = True
        self.state = DeviceState.SCHEDULED

    def _cancel(self) -> None:
        if self.state is DeviceState.RUNNING:
            return
        self.planned_start = None
        self._asap = False
        if self.pending_request is not None:
            self.state = DeviceState.PENDING

    # ------------------------------------------------------------------
    # Krok symulacji
    # ------------------------------------------------------------------
    def _dependency_satisfied(self) -> bool:
        return self.parent is None or not self.parent.is_busy

    def _ready_to_start(self, now: datetime) -> bool:
        if not self._dependency_satisfied():
            return False
        if self._asap:
            return True
        return self.planned_start is not None and now >= self.planned_start

    def compute_power_kw(self, ctx: DeviceContext) -> float:
        if self.state is DeviceState.SCHEDULED and self._ready_to_start(ctx.now):
            self.state = DeviceState.RUNNING
            self._elapsed_minutes = 0.0
        if self.state is not DeviceState.RUNNING:
            power = self._waiting_power_kw()
            ctx.bus.internal_gain_kw += power * self.config.internal_gain_ratio
            return power

        start_minute = self._elapsed_minutes
        end_minute = min(start_minute + ctx.step_minutes, float(self.duration_minutes))
        active_minutes = max(0.0, end_minute - start_minute)
        # Srednia moc odniesiona do calego kroku - ostatni krok cyklu bywa krotszy.
        power = _average_power(self._phases, start_minute, end_minute) * (
            active_minutes / ctx.step_minutes
        )

        self._elapsed_minutes += ctx.step_minutes
        ctx.bus.internal_gain_kw += power * self.config.internal_gain_ratio

        if self._elapsed_minutes >= self.duration_minutes:
            self._complete(ctx.now + timedelta(minutes=ctx.step_minutes))
        return power

    def _waiting_power_kw(self) -> float:
        """Pobor poza cyklem: opozniony start po zaplanowaniu, w pozostalych stanach czuwanie."""
        if self.state is DeviceState.SCHEDULED:
            return self.config.delay_start_kw
        return self.config.standby_kw

    def _complete(self, finished_at: datetime) -> None:
        self.completed_cycles += 1
        self.last_completed_at = finished_at
        if self.current_deadline is not None and finished_at > self.current_deadline:
            self.deadline_misses += 1
            self.total_late_minutes += (finished_at - self.current_deadline).total_seconds() / 60.0

        self.pending_request = None
        self.current_deadline = None
        self.planned_start = None
        self._asap = False
        self._elapsed_minutes = 0.0
        self.state = DeviceState.IDLE

        if self._queue:
            self._activate(self._queue.pop(0))

    # ------------------------------------------------------------------
    # Prezentacja
    # ------------------------------------------------------------------
    def current_phase(self) -> str | None:
        if self.state is not DeviceState.RUNNING:
            return None
        for start, end, _, name in self._phases:
            if start <= self._elapsed_minutes < end:
                return name
        return None

    def scheduled_start(self) -> datetime | None:
        return self.planned_start

    def deadline(self) -> datetime | None:
        return self.current_deadline

    def progress(self) -> float | None:
        if self.state is not DeviceState.RUNNING:
            return None
        return round(min(1.0, self._elapsed_minutes / max(1, self.duration_minutes)), 4)

    def detail(self) -> dict[str, Any]:
        return {
            "phase": self.current_phase(),
            "duration_minutes": self.duration_minutes,
            "remaining_minutes": round(self.remaining_minutes, 1),
            "cycle_energy_kwh": round(self.cycle_energy_kwh, 3),
            "completed_cycles": self.completed_cycles,
            "deadline_misses": self.deadline_misses,
            "late_minutes": round(self.total_late_minutes, 1),
            "queued_requests": len(self._queue),
            "prefer_absent": self.config.prefer_absent,
            "depends_on": self.config.depends_on,
        }


def _phase_bounds(phases: list[PhaseConfig]) -> list[tuple[float, float, float, str]]:
    """Zamienia liste faz na przedzialy minutowe ``(start, koniec, moc, nazwa)``."""
    bounds: list[tuple[float, float, float, str]] = []
    cursor = 0.0
    for phase in phases:
        bounds.append((cursor, cursor + phase.minutes, phase.power_kw, phase.name))
        cursor += phase.minutes
    return bounds


def _average_power(
    phases: list[tuple[float, float, float, str]],
    start_minute: float,
    end_minute: float,
) -> float:
    """Srednia moc profilu w przedziale minut cyklu ``[start, end)``."""
    span = end_minute - start_minute
    if span <= 0.0:
        return 0.0
    energy_kw_minutes = 0.0
    for phase_start, phase_end, power_kw, _ in phases:
        overlap = min(end_minute, phase_end) - max(start_minute, phase_start)
        if overlap > 0.0:
            energy_kw_minutes += power_kw * overlap
    return energy_kw_minutes / span


def profile_energy_kwh(phases: list[PhaseConfig]) -> float:
    return sum(phase.power_kw * phase.minutes / 60.0 for phase in phases)
