"""Operacje administratora: przeglad urzadzen, konta, wszystkie przebiegi."""

from __future__ import annotations

from app.auth import policy
from app.auth.errors import AccessDeniedError
from app.auth.principal import Principal
from app.catalog.errors import CatalogConflictError
from app.services.records import ComparisonEntry, DeviceEntry, RunEntry
from app.storage.models import DeviceStatus
from app.storage.repository import (
    DeviceRepository,
    RunRepository,
    SessionRepository,
    UserDeletion,
    UserRepository,
    UserStats,
)


class AdminService:
    def __init__(
        self,
        users: UserRepository | None = None,
        sessions: SessionRepository | None = None,
        devices: DeviceRepository | None = None,
        runs: RunRepository | None = None,
    ) -> None:
        self.users = users or UserRepository()
        self.sessions = sessions or SessionRepository()
        self.devices = devices or DeviceRepository()
        self.runs = runs or RunRepository()

    # ------------------------------------------------------------------
    # Urzadzenia
    # ------------------------------------------------------------------
    def devices_for_review(
        self, principal: Principal, status: DeviceStatus | None = None
    ) -> list[DeviceEntry]:
        policy.require_admin(principal)
        return self.devices.list_all(status)

    def review_device(
        self, principal: Principal, slug: str, action: str, note: str = ""
    ) -> DeviceEntry:
        """Zatwierdzenie, odrzucenie albo cofniecie zatwierdzenia.

        * ``approve``: pending -> approved; urzadzenie traci wlasciciela (staje sie
          globalne), autor zostaje zapisany w ``author_id``.
        * ``reject``: pending -> rejected z uzasadnieniem; autor moze je poprawic
          i zglosic ponownie.
        * ``revoke``: approved -> private u autora. Niedozwolone, gdy urzadzenie jest
          systemowe/bez autora albo uzywaja go konfiguracje innych uzytkownikow -
          ich budynki przestalyby sie skladac.
        """
        policy.require_admin(principal)
        entry = self.devices.get(slug, policy.ALL_OWNERS)
        if entry is None:
            raise policy.not_found("urzadzenie", slug)
        target = policy.check_review(principal, entry, action)

        owner_id: int | None = entry.owner_id
        if target is DeviceStatus.APPROVED:
            owner_id = None
        elif action == "revoke":
            if entry.author_id is None:
                raise AccessDeniedError(
                    f"Urzadzenie {slug!r} nie ma autora (systemowe albo konto usunieto) -"
                    " zatwierdzenia nie mozna cofnac"
                )
            foreign = [
                configuration
                for configuration, owner in self.devices.usage(slug)
                if owner != entry.author_id
            ]
            if foreign:
                raise CatalogConflictError(
                    f"Urzadzenie {slug!r} jest uzywane w konfiguracjach innych uzytkownikow: "
                    + ", ".join(foreign)
                )
            owner_id = entry.author_id
        return self.devices.set_status(
            slug,
            target,
            owner_id=owner_id,
            scope=policy.ALL_OWNERS,
            reviewer_id=principal.user_id,
            note=note,
        )

    # ------------------------------------------------------------------
    # Konta
    # ------------------------------------------------------------------
    def list_users(self, principal: Principal) -> list[UserStats]:
        policy.require_admin(principal)
        return self.users.list_with_stats()

    def delete_user(self, principal: Principal, user_id: int) -> UserDeletion:
        policy.check_user_delete(principal, user_id)
        result = self.users.delete(user_id)
        if result is None:
            raise policy.not_found("uzytkownik", str(user_id))
        return result

    # ------------------------------------------------------------------
    # Przebiegi
    # ------------------------------------------------------------------
    def all_runs(self, principal: Principal, limit: int) -> list[RunEntry]:
        policy.require_admin(principal)
        return self.runs.list_runs(policy.ALL_OWNERS, limit)

    def all_comparisons(self, principal: Principal, limit: int) -> list[ComparisonEntry]:
        policy.require_admin(principal)
        return self.runs.list_comparisons(policy.ALL_OWNERS, limit)
