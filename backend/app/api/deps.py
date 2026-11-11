"""Zaleznosci wspoldzielone przez routery API.

``get_principal`` jest jedynym punktem wejscia uwierzytelniania: odczytuje sesje
z ciasteczka i dla operacji zmieniajacych stan sprawdza token CSRF. Wszystkie
routery poza ``/auth`` sa dolaczane z ta zaleznoscia (``app.api.__init__``),
wiec zaden endpoint nie moze jej pominac.
"""

from __future__ import annotations

from functools import lru_cache

from fastapi import Depends, Request

from app.auth.errors import CsrfError, NotAuthenticatedError
from app.auth.principal import Principal
from app.core.config import get_settings
from app.services.admin_service import AdminService
from app.services.auth_service import AuthService, tokens_match
from app.services.simulation_service import SimulationService
from app.services.tariff_service import TariffService
from app.services.workspace import Workspace, workspace_for
from app.tariff.registry import TariffRegistry

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@lru_cache(maxsize=1)
def get_tariff_service() -> TariffService:
    """Jeden rejestr cennikow na proces - nowa wersja od razu trafia do symulacji."""
    return TariffService()


@lru_cache(maxsize=1)
def get_simulation_service() -> SimulationService:
    """Serwis symulacji zyje przez caly czas dzialania aplikacji.

    Trzyma rejestr przebiegow uruchomionych na zywo, wiec musi byc pojedyncza
    instancja wspolna dla wszystkich zapytan.
    """
    return SimulationService(tariffs=get_tariff_service().registry)


@lru_cache(maxsize=1)
def get_auth_service() -> AuthService:
    """Wspolny magazyn sesji gosci i licznikow limitu prob."""
    return AuthService(get_settings())


@lru_cache(maxsize=1)
def get_admin_service() -> AdminService:
    return AdminService()


def reset_services() -> None:
    """Zapomina serwisy (testy podmieniaja baze miedzy modulami)."""
    for factory in (
        get_tariff_service,
        get_simulation_service,
        get_auth_service,
        get_admin_service,
    ):
        factory.cache_clear()


def get_tariffs() -> TariffRegistry:
    return get_tariff_service().registry


def session_token(request: Request) -> str | None:
    return request.cookies.get(get_settings().session_cookie_name)


def get_optional_principal(
    request: Request, auth: AuthService = Depends(get_auth_service)
) -> Principal | None:
    return auth.resolve(session_token(request))


def require_csrf_header(request: Request) -> None:
    """Zadania zakladajace sesje musza miec naglowek CSRF (dowolna niepusta wartosc).

    Sesji jeszcze nie ma, wiec nie ma z czym porownac tokenu, ale obca strona nie
    ustawi wlasnego naglowka bez zgody CORS - nie podmieni wiec sesji ofiary
    (np. na konto napastnika albo na sesje goscia).
    """
    if not request.headers.get(get_settings().csrf_header_name):
        raise CsrfError("Brak naglowka CSRF - odswiez strone")


def get_principal(
    request: Request, principal: Principal | None = Depends(get_optional_principal)
) -> Principal:
    """Wymaga sesji (konto albo gosc); operacje zmieniajace stan wymagaja tokenu CSRF."""
    if principal is None:
        raise NotAuthenticatedError("Zaloguj sie albo kontynuuj jako gosc")
    if request.method in UNSAFE_METHODS:
        provided = request.headers.get(get_settings().csrf_header_name)
        if not tokens_match(principal.csrf_token, provided):
            raise CsrfError("Brak lub niepoprawny token CSRF - odswiez strone")
    return principal


def get_workspace(principal: Principal = Depends(get_principal)) -> Workspace:
    return workspace_for(principal)
