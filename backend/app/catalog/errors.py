"""Bledy katalogu i kreatora - warstwa API mapuje je na kody HTTP."""

from __future__ import annotations


class CatalogError(Exception):
    """Wspolna klasa bledow katalogu urzadzen i budynkow."""


class CatalogNotFoundError(CatalogError):
    """Urzadzenie lub budynek o podanym id nie istnieje."""


class CatalogConflictError(CatalogError):
    """Id jest juz zajete albo obiekt jest uzywany przez inny."""


class CatalogReadOnlyError(CatalogError):
    """Proba zmiany urzadzenia lub budynku wbudowanego."""


class BuildingCompositionError(CatalogError, ValueError):
    """Opisu budynku nie da sie zlozyc w scenariusz (brak lub zly dobor urzadzen)."""
