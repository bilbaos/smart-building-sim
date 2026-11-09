"""Rejestr taryf wczytywanych z katalogu ``data/tariffs``."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from app.core.config import get_settings
from app.tariff.calendar import HolidayCalendar, PolishHolidayCalendar
from app.tariff.models import TariffDefinition
from app.tariff.provider import TariffProvider

#: Taryfa domyslna - TAURON G13s "Tanie Godziny", punkt odniesienia porownan.
DEFAULT_TARIFF_ID = "tauron_g13s"


class TariffNotFoundError(KeyError):
    """Zgloszany, gdy zadana taryfa nie istnieje w rejestrze."""


class TariffRegistry:
    """Laduje wszystkie pliki ``*.json`` z katalogu taryf i udostepnia je po ``id``."""

    def __init__(self, directory: Path, holiday_calendar: HolidayCalendar | None = None) -> None:
        self.directory = Path(directory)
        self.calendar: HolidayCalendar = holiday_calendar or PolishHolidayCalendar()
        self._providers: dict[str, TariffProvider] = {}
        self.reload()

    def reload(self) -> None:
        providers: dict[str, TariffProvider] = {}
        if self.directory.is_dir():
            for path in sorted(self.directory.glob("*.json")):
                provider = TariffProvider.from_file(path, self.calendar)
                providers[provider.id] = provider
        self._providers = providers

    def get(self, tariff_id: str) -> TariffProvider:
        try:
            return self._providers[tariff_id]
        except KeyError as exc:
            available = ", ".join(sorted(self._providers)) or "(brak)"
            raise TariffNotFoundError(
                f"Nie znaleziono taryfy {tariff_id!r}. Dostepne: {available}"
            ) from exc

    def default(self) -> TariffProvider:
        return self.get(DEFAULT_TARIFF_ID)

    def has(self, tariff_id: str) -> bool:
        return tariff_id in self._providers

    def ids(self) -> list[str]:
        return sorted(self._providers)

    def definitions(self) -> list[TariffDefinition]:
        return [self._providers[key].definition for key in self.ids()]

    def __len__(self) -> int:
        return len(self._providers)


@lru_cache(maxsize=1)
def get_tariff_registry() -> TariffRegistry:
    settings = get_settings()
    return TariffRegistry(settings.tariffs_dir)
