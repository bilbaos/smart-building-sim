"""Limity prob w przesuwanym oknie czasowym, trzymane w pamieci procesu.

Wystarczaja dla jednego procesu serwera. Przy kilku procesach licznik trzeba
przeniesc do wspolnego magazynu (np. Redis) - interfejs pozostaje ten sam.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable


class SlidingWindowLimiter:
    """Najwyzej ``limit`` zdarzen na klucz w ciagu ``window_s`` sekund."""

    def __init__(
        self, limit: int, window_s: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit = limit
        self.window_s = window_s
        self._clock = clock
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, moment: float) -> deque[float]:
        events = self._events.setdefault(key, deque())
        while events and moment - events[0] >= self.window_s:
            events.popleft()
        return events

    def retry_after(self, key: str) -> int:
        """0 - mozna probowac; w przeciwnym razie liczba sekund do zwolnienia limitu."""
        with self._lock:
            moment = self._clock()
            events = self._prune(key, moment)
            if not events:
                del self._events[key]
            if len(events) < self.limit:
                return 0
            return max(1, math.ceil(self.window_s - (moment - events[0])))

    def hit(self, key: str) -> None:
        with self._lock:
            moment = self._clock()
            self._prune(key, moment).append(moment)

    def reset(self, key: str) -> None:
        with self._lock:
            self._events.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._events.clear()
