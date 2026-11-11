"""Przestrzen robocza wywolujacego: jego urzadzenia, konfiguracje i przebiegi.

Jeden interfejs ma dwie implementacje:

* ``DatabaseWorkspace`` - konto (uzytkownik, administrator) albo skrypt CLI
  (``system``); kazde zapytanie niesie zakres wlasciciela z ``app.auth.policy``,
* ``GuestWorkspace`` - sesja goscia w pamieci; z bazy tylko CZYTA zasoby globalne
  (urzadzenia zatwierdzone, konfiguracje domyslne, cenniki) i nigdy do niej nie pisze.
"""

from __future__ import annotations

from typing import Any, Protocol

from app.auth import policy
from app.auth.principal import SYSTEM_OWNER_KEY, Principal
from app.catalog.composer import BuildingSpec
from app.catalog.errors import CatalogConflictError, CatalogNotFoundError
from app.catalog.models import CatalogDevice
from app.metrics.comparison import ComparisonReport
from app.metrics.report import RunReport
from app.services.guest_store import GuestComparison, GuestRun, GuestSession
from app.services.records import (
    ComparisonEntry,
    ConfigurationEntry,
    DeviceEntry,
    RunEntry,
    RunPayload,
)
from app.storage.codec import decode_samples, encode_samples
from app.storage.models import DeviceStatus, now
from app.storage.repository import (
    ConfigurationRepository,
    DeviceRepository,
    RunInputs,
    RunRepository,
    TariffRepository,
)


class Workspace(Protocol):
    #: None - skrypt CLI (zasoby systemowe).
    principal: Principal | None

    @property
    def owner_key(self) -> str: ...

    @property
    def persistent(self) -> bool: ...

    # Urzadzenia
    def own_devices(self) -> list[DeviceEntry]: ...
    def find_device(self, slug: str) -> DeviceEntry | None: ...
    def device_slug_taken(self, slug: str) -> bool: ...
    def add_device(self, device: CatalogDevice, status: DeviceStatus) -> DeviceEntry: ...
    def update_device(
        self, slug: str, device: CatalogDevice, status: DeviceStatus
    ) -> DeviceEntry: ...
    def set_device_status(self, slug: str, status: DeviceStatus) -> DeviceEntry: ...
    def delete_device(self, slug: str) -> bool: ...
    def device_usage(self, slug: str) -> list[tuple[str, str | None]]: ...

    # Konfiguracje
    def own_configurations(self) -> list[ConfigurationEntry]: ...
    def find_configuration(self, slug: str) -> ConfigurationEntry | None: ...
    def configuration_slug_taken(self, slug: str) -> bool: ...
    def add_configuration(self, spec: BuildingSpec) -> ConfigurationEntry: ...
    def update_configuration(self, spec: BuildingSpec) -> ConfigurationEntry: ...
    def delete_configuration(self, slug: str) -> bool: ...

    # Przebiegi i porownania
    def save_run(self, payload: RunPayload) -> None: ...
    def save_comparison(
        self, comparison: ComparisonReport, baseline_strategy: str, optimized_strategy: str
    ) -> None: ...
    def run_entry(self, run_id: str) -> RunEntry | None: ...
    def run_report(self, run_id: str) -> RunReport | None: ...
    def run_samples(self, run_id: str) -> list[dict[str, Any]] | None: ...
    def run_inputs(self, run_id: str) -> RunInputs | None: ...
    def delete_run(self, run_id: str) -> bool: ...
    def comparison(self, comparison_id: str) -> ComparisonReport | None: ...
    def history_runs(self, limit: int) -> list[RunEntry]: ...
    def history_comparisons(self, limit: int) -> list[ComparisonEntry]: ...


class DatabaseWorkspace:
    """Zasoby konta w bazie; ``principal=None`` - przebiegi systemowe skryptow CLI."""

    persistent = True

    def __init__(
        self,
        principal: Principal | None = None,
        *,
        devices: DeviceRepository | None = None,
        configurations: ConfigurationRepository | None = None,
        runs: RunRepository | None = None,
    ) -> None:
        if principal is not None and principal.user_id is None:
            raise ValueError("Przestrzen bazodanowa wymaga konta - gosc korzysta z GuestWorkspace")
        self.principal = principal
        self.user_id = principal.user_id if principal is not None else None
        self.devices = devices or DeviceRepository()
        self.configurations = configurations or ConfigurationRepository()
        self.runs = runs or RunRepository()

    @property
    def owner_key(self) -> str:
        return self.principal.owner_key if self.principal is not None else SYSTEM_OWNER_KEY

    def _read_scope(self) -> policy.OwnerScope:
        return policy.run_read_scope(self.principal) if self.principal else None

    # Urzadzenia --------------------------------------------------------
    def own_devices(self) -> list[DeviceEntry]:
        return [] if self.user_id is None else self.devices.list_owned(self.user_id)

    def _device_scope(self) -> policy.OwnerScope:
        """Administrator zmienia takze urzadzenia globalne; pozostali - tylko wlasne."""
        if self.principal is not None and self.principal.is_admin:
            return policy.ALL_OWNERS
        return self.user_id

    def find_device(self, slug: str) -> DeviceEntry | None:
        return self.devices.get(slug, self._device_scope())

    def device_slug_taken(self, slug: str) -> bool:
        return self.devices.slug_exists(slug)

    def add_device(self, device: CatalogDevice, status: DeviceStatus) -> DeviceEntry:
        owner = None if status is DeviceStatus.APPROVED else self.user_id
        return self.devices.add(device, status, owner_id=owner, author_id=self.user_id)

    def update_device(self, slug: str, device: CatalogDevice, status: DeviceStatus) -> DeviceEntry:
        return self.devices.update(slug, device, status, self._device_scope())

    def set_device_status(self, slug: str, status: DeviceStatus) -> DeviceEntry:
        return self.devices.set_status(slug, status, owner_id=self.user_id, scope=self.user_id)

    def delete_device(self, slug: str) -> bool:
        return self.devices.delete(slug, self._device_scope())

    def device_usage(self, slug: str) -> list[tuple[str, str | None]]:
        return [
            (configuration, None if owner is None else f"user:{owner}")
            for configuration, owner in self.devices.usage(slug)
        ]

    # Konfiguracje ------------------------------------------------------
    def own_configurations(self) -> list[ConfigurationEntry]:
        return [] if self.user_id is None else self.configurations.list_owned(self.user_id)

    def find_configuration(self, slug: str) -> ConfigurationEntry | None:
        return self.configurations.get(slug, self.user_id)

    def configuration_slug_taken(self, slug: str) -> bool:
        return self.configurations.slug_exists(slug)

    def add_configuration(self, spec: BuildingSpec) -> ConfigurationEntry:
        return self.configurations.add(spec, self._require_user())

    def update_configuration(self, spec: BuildingSpec) -> ConfigurationEntry:
        return self.configurations.update(spec, self._require_user())

    def delete_configuration(self, slug: str) -> bool:
        return self.configurations.delete(slug, self._require_user())

    def _require_user(self) -> int:
        if self.user_id is None:
            raise CatalogConflictError("Konfiguracje zapisuje sie tylko na koncie uzytkownika")
        return self.user_id

    # Przebiegi ---------------------------------------------------------
    def save_run(self, payload: RunPayload) -> None:
        self.runs.save_run(payload, self.user_id)

    def save_comparison(
        self, comparison: ComparisonReport, baseline_strategy: str, optimized_strategy: str
    ) -> None:
        self.runs.save_comparison(comparison, baseline_strategy, optimized_strategy, self.user_id)

    def run_entry(self, run_id: str) -> RunEntry | None:
        return self.runs.get_run(run_id, self._read_scope())

    def run_report(self, run_id: str) -> RunReport | None:
        return self.runs.get_run_report(run_id, self._read_scope())

    def run_samples(self, run_id: str) -> list[dict[str, Any]] | None:
        return self.runs.get_run_samples(run_id, self._read_scope())

    def run_inputs(self, run_id: str) -> RunInputs | None:
        return self.runs.get_run_inputs(run_id, self._read_scope())

    def delete_run(self, run_id: str) -> bool:
        return self.runs.delete_run(run_id, self._read_scope())

    def comparison(self, comparison_id: str) -> ComparisonReport | None:
        return self.runs.get_comparison(comparison_id, self._read_scope())

    def history_runs(self, limit: int) -> list[RunEntry]:
        scope = policy.history_scope(self.principal) if self.principal else None
        return self.runs.list_runs(scope, limit)

    def history_comparisons(self, limit: int) -> list[ComparisonEntry]:
        scope = policy.history_scope(self.principal) if self.principal else None
        return self.runs.list_comparisons(scope, limit)


class GuestWorkspace:
    """Dane goscia w pamieci sesji; baza jest uzywana wylacznie do odczytu."""

    persistent = False

    def __init__(
        self,
        principal: Principal,
        *,
        devices: DeviceRepository | None = None,
        configurations: ConfigurationRepository | None = None,
        tariffs: TariffRepository | None = None,
    ) -> None:
        if principal.guest is None:
            raise ValueError("Przestrzen goscia wymaga sesji goscia")
        self.principal: Principal | None = principal
        self.session: GuestSession = principal.guest
        self._key = principal.owner_key
        self.devices = devices or DeviceRepository()
        self.configurations = configurations or ConfigurationRepository()
        self.tariffs = tariffs or TariffRepository()

    @property
    def owner_key(self) -> str:
        return self._key

    # Urzadzenia --------------------------------------------------------
    def own_devices(self) -> list[DeviceEntry]:
        with self.session.lock:
            return list(self.session.devices.values())

    def find_device(self, slug: str) -> DeviceEntry | None:
        with self.session.lock:
            entry = self.session.devices.get(slug)
        return entry if entry is not None else self.devices.get(slug, None)

    def device_slug_taken(self, slug: str) -> bool:
        with self.session.lock:
            if slug in self.session.devices:
                return True
        return self.devices.slug_exists(slug)

    def add_device(self, device: CatalogDevice, status: DeviceStatus) -> DeviceEntry:
        entry = DeviceEntry(
            device=device.model_copy(update={"built_in": False}),
            status=DeviceStatus.PRIVATE,
            owner_key=self._key,
        )
        with self.session.lock:
            self.session.ensure_capacity(self.session.devices, "urzadzenia")
            if device.id in self.session.devices:
                raise CatalogConflictError(f"Urzadzenie o id {device.id!r} juz istnieje")
            self.session.devices[device.id] = entry
        return entry

    def update_device(self, slug: str, device: CatalogDevice, status: DeviceStatus) -> DeviceEntry:
        with self.session.lock:
            current = self.session.devices.get(slug)
            if current is None:
                raise CatalogNotFoundError(f"Nie ma urzadzenia {slug!r}")
            entry = DeviceEntry(
                device=device.model_copy(update={"id": slug, "built_in": False}),
                status=DeviceStatus.PRIVATE,
                owner_key=self._key,
                created_at=current.created_at,
                updated_at=now(),
            )
            self.session.devices[slug] = entry
            return entry

    def set_device_status(self, slug: str, status: DeviceStatus) -> DeviceEntry:
        raise CatalogConflictError("Gosc nie zglasza urzadzen do zatwierdzenia - zaloz konto")

    def delete_device(self, slug: str) -> bool:
        with self.session.lock:
            return self.session.devices.pop(slug, None) is not None

    def device_usage(self, slug: str) -> list[tuple[str, str | None]]:
        with self.session.lock:
            return sorted(
                (entry.slug, self._key)
                for entry in self.session.configurations.values()
                if slug in entry.spec.devices.values()
            )

    # Konfiguracje ------------------------------------------------------
    def own_configurations(self) -> list[ConfigurationEntry]:
        with self.session.lock:
            return list(self.session.configurations.values())

    def find_configuration(self, slug: str) -> ConfigurationEntry | None:
        with self.session.lock:
            entry = self.session.configurations.get(slug)
        return entry if entry is not None else self.configurations.get(slug, None)

    def configuration_slug_taken(self, slug: str) -> bool:
        with self.session.lock:
            if slug in self.session.configurations:
                return True
        return self.configurations.slug_exists(slug)

    def add_configuration(self, spec: BuildingSpec) -> ConfigurationEntry:
        entry = ConfigurationEntry(spec=spec, owner_key=self._key)
        with self.session.lock:
            self.session.ensure_capacity(self.session.configurations, "budynki")
            if spec.id in self.session.configurations:
                raise CatalogConflictError(f"Budynek o id {spec.id!r} juz istnieje")
            self.session.configurations[spec.id] = entry
        return entry

    def update_configuration(self, spec: BuildingSpec) -> ConfigurationEntry:
        with self.session.lock:
            current = self.session.configurations.get(spec.id)
            if current is None:
                raise CatalogNotFoundError(f"Nie ma budynku {spec.id!r}")
            entry = ConfigurationEntry(
                spec=spec, owner_key=self._key, created_at=current.created_at, updated_at=now()
            )
            self.session.configurations[spec.id] = entry
            return entry

    def delete_configuration(self, slug: str) -> bool:
        with self.session.lock:
            return self.session.configurations.pop(slug, None) is not None

    # Przebiegi ---------------------------------------------------------
    def save_run(self, payload: RunPayload) -> None:
        self.session.add_run(
            GuestRun(
                entry=RunEntry.from_payload(payload),
                report=payload.report,
                samples=encode_samples(payload.samples),
                snapshot=payload.snapshot,
                parameters=payload.parameters,
                tariff_version_id=payload.tariff_version_id,
            )
        )

    def save_comparison(
        self, comparison: ComparisonReport, baseline_strategy: str, optimized_strategy: str
    ) -> None:
        with self.session.lock:
            baseline = self.session.runs.get(comparison.baseline.run_id)
        version = baseline.entry.tariff_version if baseline is not None else None
        self.session.add_comparison(
            GuestComparison(
                entry=ComparisonEntry.from_report(
                    comparison, baseline_strategy, optimized_strategy, tariff_version=version
                ),
                report=comparison,
            )
        )

    def _run(self, run_id: str) -> GuestRun | None:
        with self.session.lock:
            return self.session.runs.get(run_id)

    def run_entry(self, run_id: str) -> RunEntry | None:
        run = self._run(run_id)
        return None if run is None else run.entry

    def run_report(self, run_id: str) -> RunReport | None:
        run = self._run(run_id)
        return None if run is None else run.report

    def run_samples(self, run_id: str) -> list[dict[str, Any]] | None:
        run = self._run(run_id)
        return None if run is None else decode_samples(run.samples)

    def run_inputs(self, run_id: str) -> RunInputs | None:
        run = self._run(run_id)
        if run is None:
            return None
        version = (
            self.tariffs.get_version_by_id(run.tariff_version_id)
            if run.tariff_version_id is not None
            else None
        )
        return RunInputs(
            run_id=run_id,
            configuration_snapshot=run.snapshot,
            parameters=run.parameters,
            tariff_id=run.entry.tariff_id,
            tariff_version=version.version if version is not None else 0,
            tariff_definition=version.definition if version is not None else {},
        )

    def delete_run(self, run_id: str) -> bool:
        return self.session.delete_run(run_id)

    def comparison(self, comparison_id: str) -> ComparisonReport | None:
        with self.session.lock:
            item = self.session.comparisons.get(comparison_id)
        return None if item is None else item.report

    def history_runs(self, limit: int) -> list[RunEntry]:
        policy.require_account(self.session_principal)
        return []

    def history_comparisons(self, limit: int) -> list[ComparisonEntry]:
        policy.require_account(self.session_principal)
        return []

    @property
    def session_principal(self) -> Principal:
        assert self.principal is not None
        return self.principal


def workspace_for(principal: Principal | None) -> Workspace:
    """Przestrzen robocza dla wywolujacego; ``None`` - skrypt CLI."""
    if principal is not None and principal.is_guest:
        return GuestWorkspace(principal)
    return DatabaseWorkspace(principal)
