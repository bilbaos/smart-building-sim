"""Rejestr dostepnych strategii sterowania.

Strategia jest jedynym elementem odrozniajacym porownywane przebiegi, dlatego jej
wybor jest parametrem API. Projekt porownuje dwie strategie: scenariusz bazowy bez
optymalizacji oraz optymalizacje regulowa.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.control.naive import NaiveStrategy
from app.control.rule_based import PriceAwareRuleStrategy
from app.control.strategy import ControlStrategy

BASELINE = "baseline"
OPTIMIZED = "optimized"


@dataclass(frozen=True)
class StrategyInfo:
    """Opis strategii prezentowany w interfejsie uzytkownika."""

    id: str
    name: str
    description: str
    optimizing: bool


def available_strategies() -> list[StrategyInfo]:
    return [
        StrategyInfo(
            id=BASELINE,
            name="Bez optymalizacji",
            description=(
                "Kazde zadanie rusza natychmiast po zgloszeniu, nastawy termostatow "
                "sa stale, rolety chodza wedlug sztywnego harmonogramu."
            ),
            optimizing=False,
        ),
        StrategyInfo(
            id=OPTIMIZED,
            name="Optymalizacja regulowa",
            description=(
                "Przesuwanie cykli AGD i ladowania w najtansze godziny, wykorzystanie "
                "bezwladnosci cieplnej budynku i zasobnika CWU, sterowanie roletami."
            ),
            optimizing=True,
        ),
    ]


def build_strategy(strategy_id: str) -> ControlStrategy:
    """Tworzy nowa instancje strategii - kazdy przebieg musi miec wlasna."""
    if strategy_id == BASELINE:
        return NaiveStrategy()
    if strategy_id == OPTIMIZED:
        return PriceAwareRuleStrategy()

    known = ", ".join(info.id for info in available_strategies())
    raise ValueError(f"Nieznana strategia {strategy_id!r}. Dostepne: {known}")


def is_optimizing(strategy_id: str) -> bool:
    return any(info.id == strategy_id and info.optimizing for info in available_strategies())
