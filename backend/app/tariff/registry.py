"""Rejestr taryf: z katalogu ``data/tariffs`` albo z dowolnego zrodla (np. bazy danych)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from app.core.config import get_settings
from app.tariff.calendar import HolidayCalendar, PolishHolidayCalendar
from app.tariff.models import TariffDefinition
from app.tariff.provider import TariffProvider

#: Taryfa domyslna - TAURON G13s "Tanie Godziny", punkt odniesienia porownan.
DEFAULT_TARIFF_ID = "tauron_g13s"

#: Zrodlo dostawcow cen; dostaje kalendarz swiat wspolny dla calego rejestru.
ProviderLoader = Callable[[HolidayCalendar], list[TariffProvider]]


class TariffNotFoundError(KeyError):
    """Zgloszany, gdy zadana taryfa nie istnieje w rejestrze."""


class TariffRegistry:
    """Taryfy dostepne po ``id``; ``reload`` podmienia caly zestaw atomowo.

    Bez ``loader`` czyta pliki ``*.json`` z ``directory``. Przebieg pobiera dostawce
    raz i trzyma go do konca, wiec przeladowanie (nowa wersja cennika) nie zmienia
    cen przebiegu, ktory juz trwa.
    """

    def __init__(
        self,
        directory: Path | None = None,
        holiday_calendar: HolidayCalendar | None = None,
        *,
        loader: ProviderLoader | None = None,
    ) -> None:
        if directory is None and loader is None:
            raise ValueError("Rejestr taryf wymaga katalogu albo funkcji wczytujacej")
        self.directory = Path(directory) if directory is not None else None
        self.calendar: HolidayCalendar = holiday_calendar or PolishHolidayCalendar()
        self._loader = loader
        self._providers: dict[str, TariffProvider] = {}
        self._lock = threading.Lock()
        self.reload()

    def _load(self) -> list[TariffProvider]:
        if self._loader is not None:
            return self._loader(self.calendar)
        assert self.directory is not None
        if not self.directory.is_dir():
            return []
        return [
            TariffProvider.from_file(path, self.calendar)
            for path in sorted(self.directory.glob("*.json"))
        ]

    def reload(self) -> None:
        providers = {provider.id: provider for provider in self._load()}
        with self._lock:
            self._providers = providers

    def get(self, tariff_id: str) -> TariffProvider:
        providers = self._providers
        try:
            return providers[tariff_id]
        except KeyError as exc:
            available = ", ".join(sorted(providers)) or "(brak)"
            raise TariffNotFoundError(
                f"Nie znaleziono taryfy {tariff_id!r}. Dostepne: {available}"
            ) from exc

    def default(self) -> TariffProvider:
        return self.get(DEFAULT_TARIFF_ID)

    def has(self, tariff_id: str) -> bool:
        return tariff_id in self._providers

    def ids(self) -> list[str]:
        return sorted(self._providers)

    def providers(self) -> list[TariffProvider]:
        providers = self._providers
        return [providers[key] for key in sorted(providers)]

    def definitions(self) -> list[TariffDefinition]:
        return [provider.definition for provider in self.providers()]

    def __len__(self) -> int:
        return len(self._providers)


@lru_cache(maxsize=1)
def get_tariff_registry() -> TariffRegistry:
    """Taryfy z plikow - zrodlo zasiewu bazy i testow modelu taryf."""
    settings = get_settings()
    return TariffRegistry(settings.tariffs_dir)
