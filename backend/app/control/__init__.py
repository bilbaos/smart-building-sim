"""Warstwa sterowania - jedyne miejsce, w ktorym rozni sie scenariusz bazowy i zoptymalizowany.

Silnik symulacji zna wylacznie kontrakt ``ControlStrategy``, dzieki czemu strategie
mozna wymieniac bez zmian w reszcie systemu.
"""

from app.control.naive import NaiveStrategy
from app.control.registry import (
    BASELINE,
    OPTIMIZED,
    StrategyInfo,
    available_strategies,
    build_strategy,
    is_optimizing,
)
from app.control.rule_based import PriceAwareRuleStrategy
from app.control.strategy import ControlContext, ControlStrategy

__all__ = [
    "BASELINE",
    "OPTIMIZED",
    "ControlContext",
    "ControlStrategy",
    "NaiveStrategy",
    "PriceAwareRuleStrategy",
    "StrategyInfo",
    "available_strategies",
    "build_strategy",
    "is_optimizing",
]
