"""Polityka dostepu - jedyne miejsce, ktore decyduje, kto co widzi i zmienia.

Zasady:

* Zasob niewidoczny dla wywolujacego (cudzy albo nieistniejacy) daje zawsze
  ``ResourceNotFoundError`` (404) z tym samym komunikatem - odpowiedz nie zdradza,
  czy zgadniety identyfikator istnieje.
* Zasob widoczny, ale tylko do odczytu (globalne urzadzenie, konfiguracja domyslna,
  funkcja wymagajaca innej roli) daje ``AccessDeniedError`` (403).
* Gosc i uzytkownik widza zasoby globalne oraz wlasne. Administrator dodatkowo
  widzi wszystkie urzadzenia i przebiegi, ale w konfiguracjach moze uzywac tylko
  urzadzen globalnych i wlasnych - jak kazdy.

Repozytoria bazy zawsze filtruja po wlascicielu (wartosci z funkcji ``*_scope``),
a sesja goscia jest odizolowana konstrukcyjnie - kazdy gosc ma wlasny magazyn.
"""

from __future__ import annotations

from typing import Final

from app.auth.errors import AccessDeniedError, ResourceNotFoundError
from app.auth.principal import Principal
from app.services.records import ConfigurationEntry, DeviceEntry
from app.storage.models import DeviceStatus

#: Znacznik "bez filtra wlasciciela" (tylko administrator).
ALL_OWNERS: Final = "*"
OwnerScope = int | str | None


def not_found(kind: str, identifier: str) -> ResourceNotFoundError:
    return ResourceNotFoundError(f"Nie znaleziono: {kind} {identifier!r}")


# ----------------------------------------------------------------------
# Role
# ----------------------------------------------------------------------
def require_account(principal: Principal) -> None:
    if principal.is_guest:
        raise AccessDeniedError("Funkcja dostepna po zalogowaniu na konto")


def require_admin(principal: Principal) -> None:
    if not principal.is_admin:
        raise AccessDeniedError("Funkcja dostepna tylko dla administratora")


# ----------------------------------------------------------------------
# Przebiegi i porownania (baza danych)
# ----------------------------------------------------------------------
def history_scope(principal: Principal) -> OwnerScope:
    """Historia to zawsze wlasne przebiegi - takze dla administratora."""
    require_account(principal)
    return principal.user_id


def run_read_scope(principal: Principal) -> OwnerScope:
    """Odczyt i usuwanie po id: wlasne, a administrator - dowolne."""
    return ALL_OWNERS if principal.is_admin else principal.user_id


# ----------------------------------------------------------------------
# Urzadzenia
# ----------------------------------------------------------------------
def owns(principal: Principal, owner_key: str | None) -> bool:
    return owner_key is not None and owner_key == principal.owner_key


def can_read_device(principal: Principal, entry: DeviceEntry) -> bool:
    return entry.is_global or owns(principal, entry.owner_key) or principal.is_admin


def can_use_device(principal: Principal, entry: DeviceEntry) -> bool:
    """Czy urzadzenie moze trafic do konfiguracji wywolujacego."""
    return entry.is_global or owns(principal, entry.owner_key)


def check_device_edit(principal: Principal, entry: DeviceEntry) -> None:
    """Edycja i usuniecie: wlasne niezatwierdzone; globalne - tylko administrator."""
    if not can_read_device(principal, entry):
        raise not_found("urzadzenie", entry.slug)
    if entry.is_global:
        if not principal.is_admin:
            raise AccessDeniedError(
                f"Urzadzenie {entry.slug!r} jest globalne - zmienia je tylko administrator"
            )
        return
    if not owns(principal, entry.owner_key):
        raise AccessDeniedError(f"Urzadzenie {entry.slug!r} nalezy do innego uzytkownika")


def status_for_new_device(principal: Principal) -> DeviceStatus:
    """Urzadzenie administratora jest od razu globalne, pozostale - prywatne."""
    return DeviceStatus.APPROVED if principal.is_admin else DeviceStatus.PRIVATE


def check_submit(principal: Principal, entry: DeviceEntry) -> None:
    require_account(principal)
    check_device_edit(principal, entry)
    if entry.status not in (DeviceStatus.PRIVATE, DeviceStatus.REJECTED):
        raise AccessDeniedError(f"Urzadzenia w stanie {entry.status.value!r} nie mozna zglosic")


def check_withdraw(principal: Principal, entry: DeviceEntry) -> None:
    require_account(principal)
    check_device_edit(principal, entry)
    if entry.status is not DeviceStatus.PENDING:
        raise AccessDeniedError("Wycofac mozna tylko zgloszenie oczekujace na decyzje")


#: Dozwolone przejscia decyzji administratora: akcja -> (stany wejsciowe, stan wynikowy).
REVIEW_TRANSITIONS: Final[dict[str, tuple[frozenset[DeviceStatus], DeviceStatus]]] = {
    "approve": (frozenset({DeviceStatus.PENDING}), DeviceStatus.APPROVED),
    "reject": (frozenset({DeviceStatus.PENDING}), DeviceStatus.REJECTED),
    "revoke": (frozenset({DeviceStatus.APPROVED}), DeviceStatus.PRIVATE),
}


def check_review(principal: Principal, entry: DeviceEntry, action: str) -> DeviceStatus:
    require_admin(principal)
    sources, target = REVIEW_TRANSITIONS[action]
    if entry.status not in sources:
        allowed = ", ".join(sorted(item.value for item in sources))
        raise AccessDeniedError(
            f"Akcja {action!r} wymaga stanu: {allowed} (urzadzenie jest {entry.status.value!r})"
        )
    return target


# ----------------------------------------------------------------------
# Konfiguracje
# ----------------------------------------------------------------------
def can_read_configuration(principal: Principal, entry: ConfigurationEntry) -> bool:
    return entry.is_default or owns(principal, entry.owner_key)


def check_configuration_edit(principal: Principal, entry: ConfigurationEntry) -> None:
    if not can_read_configuration(principal, entry):
        raise not_found("konfiguracja", entry.slug)
    if entry.is_default:
        raise AccessDeniedError(f"Konfiguracja {entry.slug!r} jest domyslna - tylko do odczytu")


# ----------------------------------------------------------------------
# Przebiegi na zywo (pamiec procesu)
# ----------------------------------------------------------------------
def can_access_live(principal: Principal, owner_key: str) -> bool:
    return principal.is_admin or owner_key == principal.owner_key


# ----------------------------------------------------------------------
# Uzytkownicy
# ----------------------------------------------------------------------
def check_user_delete(principal: Principal, user_id: int) -> None:
    require_admin(principal)
    if principal.user_id == user_id:
        raise AccessDeniedError("Administrator nie moze usunac wlasnego konta")
