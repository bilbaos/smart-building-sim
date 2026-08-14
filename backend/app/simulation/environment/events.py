"""Strumien zgloszen uzytkownika.

Plan zgloszen generowany jest raz, na podstawie ziarna, i przekazywany obu
przebiegom. To fundament uczciwego porownania: scenariusz bazowy i zoptymalizowany
dostaja identyczne zadania do wykonania, a roznia sie wylacznie momentem ich realizacji.
"""

from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app.simulation.scenario import ScenarioConfig

DAY_SEED_MULTIPLIER = 7919


@dataclass(frozen=True)
class ApplianceRequest:
    """Zgloszenie cyklu urzadzenia przesuwalnego (np. zaladowana pralka)."""

    device_id: str
    requested_at: datetime
    deadline: datetime
    label: str

    @property
    def flexibility_minutes(self) -> int:
        return int((self.deadline - self.requested_at).total_seconds() // 60)


@dataclass(frozen=True)
class ChargeRequest:
    """Zgloszenie ladowania odbiornika przerywalnego (auto, hulajnoga, laptop)."""

    device_id: str
    plugged_in_at: datetime
    deadline: datetime
    energy_kwh: float
    label: str

    @property
    def flexibility_minutes(self) -> int:
        return int((self.deadline - self.plugged_in_at).total_seconds() // 60)


class RequestPlan:
    """Zbior zgloszen z indeksem minutowym pozwalajacym szybko odpytywac go w petli."""

    def __init__(
        self,
        appliances: list[ApplianceRequest] | None = None,
        charges: list[ChargeRequest] | None = None,
    ) -> None:
        self.appliances: list[ApplianceRequest] = sorted(
            appliances or [], key=lambda item: item.requested_at
        )
        self.charges: list[ChargeRequest] = sorted(
            charges or [], key=lambda item: item.plugged_in_at
        )
        self._appliance_index: dict[datetime, list[ApplianceRequest]] = defaultdict(list)
        self._charge_index: dict[datetime, list[ChargeRequest]] = defaultdict(list)
        for request in self.appliances:
            self._appliance_index[_truncate_to_minute(request.requested_at)].append(request)
        for charge in self.charges:
            self._charge_index[_truncate_to_minute(charge.plugged_in_at)].append(charge)

    def appliances_at(self, moment: datetime) -> list[ApplianceRequest]:
        return self._appliance_index.get(_truncate_to_minute(moment), [])

    def charges_at(self, moment: datetime) -> list[ChargeRequest]:
        return self._charge_index.get(_truncate_to_minute(moment), [])

    def __len__(self) -> int:
        return len(self.appliances) + len(self.charges)

    def total_requested_energy_kwh(self) -> float:
        return sum(charge.energy_kwh for charge in self.charges)


def _truncate_to_minute(moment: datetime) -> datetime:
    return moment.replace(second=0, microsecond=0)


def _at_hour(day: date, hour: float) -> datetime:
    minutes = int(round(hour * 60.0))
    return datetime(day.year, day.month, day.day) + timedelta(minutes=minutes)


def generate_request_plan(
    scenario: ScenarioConfig,
    start: datetime,
    end: datetime,
    seed: int = 0,
) -> RequestPlan:
    """Buduje deterministyczny plan zgloszen dla calego okresu symulacji."""
    appliances: list[ApplianceRequest] = []
    charges: list[ChargeRequest] = []

    enabled_shiftables = {item.id for item in scenario.devices.shiftables if item.enabled}
    enabled_chargers = {item.id for item in scenario.devices.chargers if item.enabled}

    primary_rules = [rule for rule in scenario.requests.appliances if rule.linked_to is None]
    linked_rules = [rule for rule in scenario.requests.appliances if rule.linked_to is not None]

    day = start.date()
    last_day = end.date()
    while day <= last_day:
        rng = random.Random(seed * DAY_SEED_MULTIPLIER + day.toordinal())
        fired_at: dict[str, datetime] = {}

        for rule in primary_rules:
            if rule.device_id not in enabled_shiftables:
                continue
            if rule.weekdays is not None and day.weekday() not in rule.weekdays:
                continue
            if rng.random() >= min(1.0, rule.runs_per_week / 7.0):
                continue
            hour = rng.uniform(rule.request_hour_min, rule.request_hour_max)
            requested_at = _truncate_to_minute(_at_hour(day, hour))
            deadline = requested_at + timedelta(hours=rule.deadline_hours)
            appliances.append(
                ApplianceRequest(
                    device_id=rule.device_id,
                    requested_at=requested_at,
                    deadline=deadline,
                    label=_label_for(scenario, rule.device_id),
                )
            )
            fired_at[rule.device_id] = requested_at

        for rule in linked_rules:
            if rule.device_id not in enabled_shiftables:
                continue
            parent = rule.linked_to
            if parent is None or parent not in fired_at:
                continue
            requested_at = fired_at[parent]
            deadline = requested_at + timedelta(hours=rule.deadline_hours)
            appliances.append(
                ApplianceRequest(
                    device_id=rule.device_id,
                    requested_at=requested_at,
                    deadline=deadline,
                    label=_label_for(scenario, rule.device_id),
                )
            )
            fired_at[rule.device_id] = requested_at

        for charge_rule in scenario.requests.chargers:
            if charge_rule.device_id not in enabled_chargers:
                continue
            if charge_rule.weekdays is not None and day.weekday() not in charge_rule.weekdays:
                continue
            if rng.random() >= charge_rule.probability:
                continue
            jitter = rng.randint(-charge_rule.jitter_minutes, charge_rule.jitter_minutes)
            plugged_in_at = _truncate_to_minute(
                _at_hour(day, charge_rule.plug_in_hour) + timedelta(minutes=jitter)
            )
            deadline_day = day + timedelta(days=1) if charge_rule.deadline_next_day else day
            deadline = _truncate_to_minute(_at_hour(deadline_day, charge_rule.deadline_hour))
            if deadline <= plugged_in_at:
                deadline = plugged_in_at + timedelta(hours=1)
            energy = charge_rule.energy_kwh * rng.uniform(0.75, 1.15)
            charges.append(
                ChargeRequest(
                    device_id=charge_rule.device_id,
                    plugged_in_at=plugged_in_at,
                    deadline=deadline,
                    energy_kwh=round(energy, 3),
                    label=_charger_label(scenario, charge_rule.device_id),
                )
            )

        day += timedelta(days=1)

    appliances = [item for item in appliances if start <= item.requested_at < end]
    charges = [item for item in charges if start <= item.plugged_in_at < end]
    return RequestPlan(appliances, charges)


def _label_for(scenario: ScenarioConfig, device_id: str) -> str:
    try:
        return scenario.shiftable(device_id).name
    except KeyError:
        return device_id


def _charger_label(scenario: ScenarioConfig, device_id: str) -> str:
    try:
        return scenario.charger(device_id).name
    except KeyError:
        return device_id
