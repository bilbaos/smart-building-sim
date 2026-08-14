"""Rejestr dostepnych strategii sterowania.

Strategia jest jedynym elementem odrozniajacym porownywane przebiegi, dlatego jej
wybor jest parametrem API. Strategia MILP jest ladowana leniwie - wymaga biblioteki
``PuLP`` wraz z solverem, ktorych brak nie moze blokowac pozostalych funkcji systemu.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.control.naive import NaiveStrategy
from app.control.rule_based import PriceAwareRuleStrategy
from app.control.strategy import ControlStrategy

BASELINE = "baseline"
OPTIMIZED = "optimized"
OPTIMIZED_MILP = "optimized_milp"


@dataclass(frozen=True)
class StrategyInfo:
    """Opis strategii prezentowany w interfejsie uzytkownika."""

    id: str
    name: str
    description: str
    optimizing: bool
    available: bool


def _milp_available() -> bool:
    """Czy w tej instalacji da sie rozwiazac model MILP.

    Sama biblioteka nie wystarczy - potrzebny jest jeszcze solver. Interfejs pokazuje
    strategie jako niedostepna, zamiast pozwolic uzytkownikowi uruchomic przebieg,
    ktory zaraz przelaczylby sie na planer regulowy.
    """
    try:
        from pulp import listSolvers
    except ImportError:
        return False
    return bool(listSolvers(onlyAvailable=True))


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
            available=True,
        ),
        StrategyInfo(
            id=OPTIMIZED,
            name="Optymalizacja regulowa",
            description=(
                "Przesuwanie cykli AGD i ladowania w najtansze godziny, wykorzystanie "
                "bezwladnosci cieplnej budynku i zasobnika CWU, sterowanie roletami."
            ),
            optimizing=True,
            available=True,
        ),
        StrategyInfo(
            id=OPTIMIZED_MILP,
            name="Optymalizacja MILP",
            description=(
                "Programowanie calkowitoliczbowe mieszane: minimalizacja kosztu zakupu "
                "energii z kara za odchylenie od komfortu, przy ograniczeniach terminow "
                "i mocy przylacza."
            ),
            optimizing=True,
            available=_milp_available(),
        ),
    ]


def build_strategy(strategy_id: str) -> ControlStrategy:
    """Tworzy nowa instancje strategii - kazdy przebieg musi miec wlasna."""
    if strategy_id == BASELINE:
        return NaiveStrategy()
    if strategy_id == OPTIMIZED:
        return PriceAwareRuleStrategy()
    if strategy_id == OPTIMIZED_MILP:
        from app.control.milp import MilpStrategy

        return MilpStrategy()

    known = ", ".join(info.id for info in available_strategies())
    raise ValueError(f"Nieznana strategia {strategy_id!r}. Dostepne: {known}")


def is_optimizing(strategy_id: str) -> bool:
    return any(info.id == strategy_id and info.optimizing for info in available_strategies())
