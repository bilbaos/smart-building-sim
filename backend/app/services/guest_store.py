"""Sesje gosci: dane trzymane wylacznie w pamieci procesu serwera.

Gosc ma pelna funkcjonalnosc (urzadzenia, konfiguracje, przebiegi, porownania),
ale nic z tego nie trafia do bazy. Sesja znika po wylogowaniu, po okresie
bezczynnosci albo po restarcie serwera. Limity chronia pamiec przed jedna sesja
i przed masowym zakladaniem sesji.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Sized
from dataclasses import dataclass, field
from typing import Any

from app.metrics.comparison import ComparisonReport
from app.metrics.report import RunReport
from app.services.records import ComparisonEntry, ConfigurationEntry, DeviceEntry, RunEntry


class GuestLimitError(ValueError):
    """Sesja goscia osiagnela limit elementow danego rodzaju."""


@dataclass
class GuestRun:
    entry: RunEntry
    report: RunReport
    #: Szereg czasowy zakodowany jak w bazie (``app.storage.codec``).
    samples: bytes
    snapshot: dict[str, Any] | None = None
    parameters: dict[str, Any] = field(default_factory=dict)
    tariff_version_id: int | None = None


@dataclass
class GuestComparison:
    entry: ComparisonEntry
    report: ComparisonReport


@dataclass
class GuestSession:
    id: str
    csrf_token: str
    max_runs: int
    max_items: int
    last_seen: float = 0.0
    devices: dict[str, DeviceEntry] = field(default_factory=dict)
    configurations: dict[str, ConfigurationEntry] = field(default_factory=dict)
    runs: OrderedDict[str, GuestRun] = field(default_factory=OrderedDict)
    comparisons: OrderedDict[str, GuestComparison] = field(default_factory=OrderedDict)
    # Przebiegi koncza sie w watkach roboczych i w petli zdarzen jednoczesnie.
    lock: threading.RLock = field(default_factory=threading.RLock)

    def ensure_capacity(self, items: Sized, kind: str) -> None:
        if len(items) >= self.max_items:
            raise GuestLimitError(
                f"Sesja goscia moze miec najwyzej {self.max_items} pozycji typu: {kind}."
                " Zaloz konto, aby zapisywac wiecej."
            )

    def add_run(self, run: GuestRun) -> None:
        with self.lock:
            self.runs[run.entry.id] = run
            while len(self.runs) > self.max_runs:
                evicted, _ = self.runs.popitem(last=False)
                for key in [
                    key
                    for key, item in self.comparisons.items()
                    if evicted in (item.entry.baseline_run_id, item.entry.optimized_run_id)
                ]:
                    del self.comparisons[key]

    def add_comparison(self, comparison: GuestComparison) -> None:
        with self.lock:
            self.comparisons[comparison.entry.id] = comparison
            while len(self.comparisons) > self.max_items:
                self.comparisons.popitem(last=False)

    def delete_run(self, run_id: str) -> bool:
        with self.lock:
            if self.runs.pop(run_id, None) is None:
                return False
            for key in [
                key
                for key, item in self.comparisons.items()
                if run_id in (item.entry.baseline_run_id, item.entry.optimized_run_id)
            ]:
                del self.comparisons[key]
            return True


class GuestStore:
    """Rejestr sesji gosci indeksowany skrotem tokenu z ciasteczka."""

    def __init__(
        self,
        idle_s: float,
        max_sessions: int,
        max_runs: int,
        max_items: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.idle_s = idle_s
        self.max_sessions = max_sessions
        self.max_runs = max_runs
        self.max_items = max_items
        self._clock = clock
        self._sessions: OrderedDict[str, GuestSession] = OrderedDict()
        self._lock = threading.Lock()

    def create(self, session_id: str, csrf_token: str) -> GuestSession:
        session = GuestSession(
            id=session_id,
            csrf_token=csrf_token,
            max_runs=self.max_runs,
            max_items=self.max_items,
            last_seen=self._clock(),
        )
        with self._lock:
            self._purge_locked()
            while len(self._sessions) >= self.max_sessions:
                self._sessions.popitem(last=False)
            self._sessions[session_id] = session
        return session

    def get(self, session_id: str) -> GuestSession | None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return None
            moment = self._clock()
            if moment - session.last_seen > self.idle_s:
                del self._sessions[session_id]
                return None
            session.last_seen = moment
            self._sessions.move_to_end(session_id)
            return session

    def drop(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)

    def clear(self) -> None:
        with self._lock:
            self._sessions.clear()

    def __len__(self) -> int:
        with self._lock:
            self._purge_locked()
            return len(self._sessions)

    def _purge_locked(self) -> None:
        moment = self._clock()
        # Sesje sa uporzadkowane od najdawniej uzywanej, wiec wystarczy sprawdzac poczatek.
        while self._sessions:
            oldest = next(iter(self._sessions.values()))
            if moment - oldest.last_seen <= self.idle_s:
                break
            self._sessions.popitem(last=False)
