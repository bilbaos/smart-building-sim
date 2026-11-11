"""Tozsamosc wywolujacego: gosc, uzytkownik albo administrator."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from app.services.guest_store import GuestSession
from app.services.records import guest_owner_key, user_owner_key


class Role(StrEnum):
    GUEST = "guest"
    USER = "user"
    ADMIN = "admin"


#: Wlasciciel przebiegow uruchamianych poza API (skrypty CLI).
SYSTEM_OWNER_KEY = "system"


@dataclass(frozen=True)
class Principal:
    role: Role
    #: Skrot tokenu sesji (w bazie dla kont, w pamieci dla gosci).
    session_id: str
    csrf_token: str
    user_id: int | None = None
    login: str | None = None
    guest: GuestSession | None = None

    @property
    def is_guest(self) -> bool:
        return self.role is Role.GUEST

    @property
    def is_admin(self) -> bool:
        return self.role is Role.ADMIN

    @property
    def owner_key(self) -> str:
        if self.user_id is not None:
            return user_owner_key(self.user_id) or ""
        return guest_owner_key(self.session_id)
