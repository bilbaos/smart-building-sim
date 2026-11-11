"""Taryfy z bazy danych z historia wersji cennikow.

Kazda zmiana cennika dopisuje nowa, niezmienna wersje (``tariff_versions``);
istniejacych wersji nie da sie zmienic ani usunac. Symulacja zawsze liczy wedlug
najnowszej wersji, a przebieg zapisuje identyfikator wersji, z ktorej korzystal -
dzieki temu stare wyniki pozostaja zgodne z cenami obowiazujacymi w chwili
uruchomienia i mozna je odtworzyc (``GET /api/simulations/{id}/inputs``).
"""

from __future__ import annotations

from datetime import date

from app.storage.repository import TariffRepository, TariffVersionView
from app.tariff.calendar import HolidayCalendar
from app.tariff.models import TariffDefinition
from app.tariff.provider import TariffProvider
from app.tariff.registry import TariffNotFoundError, TariffRegistry


class TariffVersionError(ValueError):
    """Nowa wersja cennika jest niepoprawna albo niczego nie zmienia."""


def definition_document(definition: TariffDefinition) -> dict[str, object]:
    """Definicja w formacie pliku ``data/tariffs/*.json`` (tak tez trafia do bazy)."""
    document: dict[str, object] = definition.model_dump(mode="json", by_alias=True)
    return document


class TariffService:
    def __init__(
        self,
        repository: TariffRepository | None = None,
        holiday_calendar: HolidayCalendar | None = None,
    ) -> None:
        self.repository = repository or TariffRepository()
        self.registry = TariffRegistry(loader=self._load, holiday_calendar=holiday_calendar)

    def _load(self, calendar: HolidayCalendar) -> list[TariffProvider]:
        return [
            TariffProvider(
                TariffDefinition.model_validate(view.definition),
                calendar,
                version_id=view.id,
                version=view.version,
            )
            for view in self.repository.current_versions()
        ]

    def reload(self) -> None:
        self.registry.reload()

    def versions(self, tariff_id: str) -> list[TariffVersionView]:
        versions = self.repository.versions(tariff_id)
        if not versions:
            raise TariffNotFoundError(f"Nie znaleziono taryfy {tariff_id!r}")
        return versions

    def version(self, tariff_id: str, version: int) -> TariffVersionView:
        view = self.repository.get_version(tariff_id, version)
        if view is None:
            raise TariffNotFoundError(f"Taryfa {tariff_id!r} nie ma wersji {version}")
        return view

    def publish(
        self,
        tariff_id: str,
        definition: TariffDefinition,
        *,
        note: str = "",
        author_id: int | None = None,
    ) -> TariffVersionView:
        """Dopisuje nowa wersje cennika istniejacej taryfy i odswieza rejestr."""
        current = self.registry.get(tariff_id)
        if definition.id != tariff_id:
            raise TariffVersionError(
                f"Identyfikator w definicji ({definition.id!r}) musi byc rowny {tariff_id!r}"
            )
        document = definition_document(definition)
        if document == definition_document(current.definition):
            raise TariffVersionError("Nowa wersja nie rozni sie od obowiazujacej")
        view = self.repository.add_version(
            tariff_id,
            definition.name,
            definition.valid_from or date.today(),
            document,
            note=note,
            created_by_id=author_id,
        )
        self.registry.reload()
        return view
