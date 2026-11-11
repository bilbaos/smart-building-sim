"""Konta i sesje: rejestracja, logowanie, wylogowanie, sesja goscia."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.api.deps import (
    get_auth_service,
    get_principal,
    get_simulation_service,
    require_csrf_header,
)
from app.api.schemas import Credentials, MeResponse
from app.auth.principal import Principal
from app.core.config import get_settings
from app.services.auth_service import AuthService, IssuedSession, RegistrationError
from app.services.simulation_service import SimulationService
from app.storage.repository import LoginTakenError

router = APIRouter(prefix="/auth", tags=["konta"])
NEW_SESSION = [Depends(require_csrf_header)]


def _client(request: Request) -> str:
    return request.client.host if request.client is not None else "unknown"


def me_response(principal: Principal) -> MeResponse:
    return MeResponse(
        role=principal.role,
        login=principal.login,
        user_id=principal.user_id,
        csrf_token=principal.csrf_token,
    )


def _set_session_cookie(response: Response, issued: IssuedSession) -> None:
    settings = get_settings()
    response.set_cookie(
        settings.session_cookie_name,
        issued.token,
        max_age=issued.max_age_s,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )


def _clear_session_cookie(response: Response) -> None:
    settings = get_settings()
    response.delete_cookie(
        settings.session_cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
    )


@router.post(
    "/register",
    response_model=MeResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=NEW_SESSION,
)
def register(
    payload: Credentials,
    request: Request,
    response: Response,
    auth: AuthService = Depends(get_auth_service),
) -> MeResponse:
    """Zaklada konto uzytkownika i od razu loguje."""
    try:
        issued = auth.register(payload.login, payload.password, _client(request))
    except RegistrationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    except LoginTakenError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ten login jest juz zajety") from exc
    _set_session_cookie(response, issued)
    return me_response(issued.principal)


@router.post("/login", response_model=MeResponse, dependencies=NEW_SESSION)
def login(
    payload: Credentials,
    request: Request,
    response: Response,
    auth: AuthService = Depends(get_auth_service),
) -> MeResponse:
    issued = auth.login(payload.login, payload.password, _client(request))
    _set_session_cookie(response, issued)
    return me_response(issued.principal)


@router.post(
    "/guest",
    response_model=MeResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=NEW_SESSION,
)
def continue_as_guest(
    request: Request,
    response: Response,
    auth: AuthService = Depends(get_auth_service),
) -> MeResponse:
    """Anonimowa sesja bez konta: dane tylko w pamieci serwera, bez zapisu do bazy."""
    issued = auth.start_guest(_client(request))
    _set_session_cookie(response, issued)
    return me_response(issued.principal)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, response_class=Response)
async def logout(
    principal: Principal = Depends(get_principal),
    auth: AuthService = Depends(get_auth_service),
    service: SimulationService = Depends(get_simulation_service),
) -> Response:
    """Uniewaznia sesje; dane goscia (takze trwajace przebiegi) przepadaja."""
    if principal.is_guest:
        await service.discard_live_runs(principal.owner_key)
    auth.logout(principal)
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_session_cookie(response)
    return response


@router.get("/me", response_model=MeResponse)
def current_session(principal: Principal = Depends(get_principal)) -> MeResponse:
    return me_response(principal)
