"""Odbiorniki przerywalne: wallbox samochodu elektrycznego i inteligentne gniazdka.

W przeciwienstwie do urzadzen AGD ladowanie mozna dowolnie dzielic na kawalki -
liczy sie wylacznie dostarczenie zadanej energii przed terminem. To czyni te grupe
najbardziej elastycznym i najbardziej oplacalnym celem optymalizacji.

Urzadzenie ma wbudowany mechanizm awaryjny: jesli czasu do terminu wystarcza juz
tylko na naladowanie brakujacej energii, ladowanie rusza niezaleznie od okien
wyznaczonych przez strategie. Dzieki temu oba porownywane scenariusze zawsze
dostarczaja te sama energie i porownanie kosztow pozostaje uczciwe.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.simulation.devices.base import (
    Actions,
    Command,
    Device,
    DeviceCategory,
    DeviceContext,
    DeviceState,
)
from app.simulation.environment.events import ChargeRequest
from app.simulation.scenario import ChargerConfig

#: Zapas bezpieczenstwa doliczany do czasu potrzebnego na doladowanie.
SAFETY_MARGIN_MINUTES = 10.0
ENERGY_EPSILON_KWH = 1e-6


class InterruptibleCharger(Device):
    """Ladowarka o dowolnie przerywanym poborze mocy."""

    category = DeviceCategory.CHARGER
    curtailable = True

    def __init__(self, config: ChargerConfig) -> None:
        super().__init__(
            device_id=config.id,
            name=config.name,
            room=config.room,
            icon=config.icon,
            enabled=config.enabled,
        )
        self.config = config
        self.soc_kwh = config.capacity_kwh * config.initial_soc_ratio
        self.target_kwh = self.soc_kwh
        self.connected = False
        self.current_deadline: datetime | None = None
        self.windows: list[tuple[datetime, datetime]] = []
        self.free_charging = False
        self.completed_sessions = 0
        self.deadline_misses = 0
        self.unmet_energy_kwh = 0.0
        self.forced_minutes = 0.0
        self.curtailed_kwh = 0.0
        self.curtailed_minutes = 0.0
        self._forced_now = False
        self._missed_current = False
        self.manual_hold = False

    def reset(self) -> None:
        super().reset()
        self.soc_kwh = self.config.capacity_kwh * self.config.initial_soc_ratio
        self.target_kwh = self.soc_kwh
        self.connected = False
        self.current_deadline = None
        self.windows = []
        self.free_charging = False
        self.completed_sessions = 0
        self.deadline_misses = 0
        self.unmet_energy_kwh = 0.0
        self.forced_minutes = 0.0
        self.curtailed_kwh = 0.0
        self.curtailed_minutes = 0.0
        self._forced_now = False
        self._missed_current = False
        self.manual_hold = False

    # ------------------------------------------------------------------
    # Zgloszenia i komendy
    # ------------------------------------------------------------------
    def request_charge(self, request: ChargeRequest) -> None:
        """Przyjmuje zgloszenie ladowania (spelnia ``ChargeRequestReceiver``)."""
        self.connected = True
        self.current_deadline = request.deadline
        self.target_kwh = min(self.config.capacity_kwh, self.soc_kwh + request.energy_kwh)
        self.windows = []
        self.free_charging = False
        self._missed_current = False
        self.state = DeviceState.PENDING

    def apply(self, command: Command) -> None:
        if command.manual and command.action == Actions.START:
            self._manual_start()
            return
        if command.manual and command.action == Actions.CANCEL:
            self.manual_hold = True
            self.free_charging = False
            return
        # Okna strategii sa zapamietywane takze podczas blokady recznej, zeby po wznowieniu
        # ladowanie wrocilo do planu; sama blokada wstrzymuje pobor w compute_power_kw.
        if command.action == Actions.SET_CHARGE_WINDOWS:
            raw = command.payload.get("windows") or []
            self.windows = [
                (start, end)
                for start, end in raw
                if isinstance(start, datetime) and isinstance(end, datetime)
            ]
            self.free_charging = False
        elif command.action == Actions.START:
            self.free_charging = True
            self.windows = []
        elif command.action == Actions.CANCEL:
            self.free_charging = False
            self.windows = []

    def _manual_start(self) -> None:
        """Ladowanie od razu na zadanie mieszkanca; bez zgloszenia - do pelna, bez terminu."""
        self.manual_hold = False
        self.free_charging = True
        if not self.connected:
            self.connected = True
            self.current_deadline = None
            self.target_kwh = self.config.capacity_kwh
            self.windows = []
            self._missed_current = False
            self.state = DeviceState.PENDING

    # ------------------------------------------------------------------
    # Stan energetyczny
    # ------------------------------------------------------------------
    @property
    def remaining_kwh(self) -> float:
        return max(0.0, self.target_kwh - self.soc_kwh)

    @property
    def soc_ratio(self) -> float:
        return min(1.0, self.soc_kwh / max(self.config.capacity_kwh, 1e-9))

    def minutes_needed(self) -> float:
        """Czas ladowania pelna moca potrzebny do dostarczenia brakujacej energii."""
        effective_kw = self.config.max_power_kw * self.config.efficiency
        if effective_kw <= 0.0:
            return 0.0
        return self.remaining_kwh / effective_kw * 60.0

    def _within_window(self, now: datetime) -> bool:
        return any(start <= now < end for start, end in self.windows)

    def _must_charge_now(self, now: datetime) -> bool:
        """Mechanizm awaryjny gwarantujacy dotrzymanie terminu."""
        if self.current_deadline is None:
            return False
        minutes_left = (self.current_deadline - now).total_seconds() / 60.0
        return minutes_left <= self.minutes_needed() + SAFETY_MARGIN_MINUTES

    # ------------------------------------------------------------------
    # Krok symulacji
    # ------------------------------------------------------------------
    def compute_power_kw(self, ctx: DeviceContext) -> float:
        self._forced_now = False
        if not self.connected:
            self.state = DeviceState.IDLE
            return 0.0

        if self.remaining_kwh <= ENERGY_EPSILON_KWH:
            self._finish()
            return 0.0

        self._check_deadline(ctx.now)

        # Mieszkaniec wylaczyl ladowanie - ma pierwszenstwo nawet przed ladowaniem awaryjnym.
        if self.manual_hold:
            self.state = DeviceState.OFF
            return 0.0

        forced = self._must_charge_now(ctx.now)
        self._forced_now = forced
        allowed = self.free_charging or self._within_window(ctx.now) or forced
        if not allowed:
            self.state = DeviceState.SCHEDULED
            return 0.0

        # Moc ograniczona zarowno charakterystyka ladowarki, jak i brakujaca energia.
        max_by_energy = self.remaining_kwh / (self.config.efficiency * ctx.step_hours)
        power = min(self.config.max_power_kw, max_by_energy)
        if power <= 0.0:
            self._finish()
            return 0.0

        self.soc_kwh = min(
            self.config.capacity_kwh,
            self.soc_kwh + power * self.config.efficiency * ctx.step_hours,
        )
        if forced:
            self.forced_minutes += ctx.step_minutes
        self.state = DeviceState.CHARGING
        ctx.bus.internal_gain_kw += power * self.config.internal_gain_ratio
        return power

    def curtail(self, target_kw: float, ctx: DeviceContext) -> float:
        """Obniza moc ladowania w biezacym kroku, wycofujac nadmiar dostarczonej energii.

        Uklad zarzadzania moca dziala na poziomie instalacji, wiec ograniczenie dotyczy
        takze ladowania awaryjnego - bezpiecznik jest nadrzedny wobec terminu. Skutek
        takiego ograniczenia widac potem w metryce niedostarczonej energii.

        Ladowarka nie schodzi ponizej ``min_power_kw``: jesli dopuszczalna moc jest
        mniejsza, ladowanie zostaje w tym kroku wstrzymane.
        """
        previous = self.last_power_kw
        target = max(0.0, min(previous, target_kw))
        if target < self.config.min_power_kw:
            target = 0.0
        shed = previous - target
        if shed <= 1e-9:
            return previous

        self.soc_kwh = max(0.0, self.soc_kwh - shed * self.config.efficiency * ctx.step_hours)
        self.energy_kwh = max(0.0, self.energy_kwh - shed * ctx.step_hours)
        ctx.bus.internal_gain_kw -= shed * self.config.internal_gain_ratio
        self.curtailed_kwh += shed * ctx.step_hours
        self.curtailed_minutes += ctx.step_minutes
        self.last_power_kw = target
        self.state = DeviceState.CHARGING if target > 0.0 else DeviceState.SCHEDULED
        return target

    def curtailment_rank(self) -> int:
        """Ladowanie awaryjne ograniczamy dopiero, gdy nie ma innego wyjscia."""
        return 1 if self._forced_now else 0

    def _check_deadline(self, now: datetime) -> None:
        if self._missed_current or self.current_deadline is None:
            return
        if now >= self.current_deadline and self.remaining_kwh > ENERGY_EPSILON_KWH:
            self.deadline_misses += 1
            self.unmet_energy_kwh += self.remaining_kwh
            self._missed_current = True

    def _finish(self) -> None:
        if self.connected:
            self.completed_sessions += 1
        self.connected = False
        self.free_charging = False
        self.windows = []
        self.current_deadline = None
        self.state = DeviceState.IDLE

    # ------------------------------------------------------------------
    # Prezentacja
    # ------------------------------------------------------------------
    def deadline(self) -> datetime | None:
        return self.current_deadline

    def scheduled_start(self) -> datetime | None:
        if not self.windows:
            return None
        return min(start for start, _ in self.windows)

    def progress(self) -> float | None:
        if not self.connected or self.target_kwh <= 0.0:
            return None
        delivered = self.target_kwh - self.remaining_kwh
        span = max(self.target_kwh, 1e-9)
        return round(min(1.0, delivered / span), 4)

    def detail(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "soc_kwh": round(self.soc_kwh, 3),
            "soc_ratio": round(self.soc_ratio, 4),
            "target_kwh": round(self.target_kwh, 3),
            "remaining_kwh": round(self.remaining_kwh, 3),
            "max_power_kw": self.config.max_power_kw,
            "min_power_kw": self.config.min_power_kw,
            "capacity_kwh": self.config.capacity_kwh,
            "windows": [{"start": start, "end": end} for start, end in sorted(self.windows)],
            "free_charging": self.free_charging,
            "completed_sessions": self.completed_sessions,
            "deadline_misses": self.deadline_misses,
            "unmet_energy_kwh": round(self.unmet_energy_kwh, 3),
            "forced_minutes": round(self.forced_minutes, 1),
            "curtailed_kwh": round(self.curtailed_kwh, 3),
            "curtailed_minutes": round(self.curtailed_minutes, 1),
            "manual_hold": self.manual_hold,
        }
