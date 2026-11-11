"""Panel administratora: przeglad urzadzen, cenniki, konta, wszystkie przebiegi.

Kazdy endpoint wymaga roli administratora (``require_admin`` jako zaleznosc
routera); pozostali dostaja 403.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.buildings import device_view
from app.api.catalog import version_summary
from app.api.deps import (
    get_admin_service,
    get_principal,
    get_simulation_service,
    get_tariff_service,
)
from app.api.schemas import (
    CatalogDeviceView,
    ComparisonSummary,
    ReviewRequest,
    RunSummary,
    TariffVersionCreate,
    TariffVersionSummary,
    UserDeletionSummary,
    UserSummary,
)
from app.auth import policy
from app.auth.principal import Principal
from app.catalog.errors import CatalogConflictError
from app.services.admin_service import AdminService
from app.services.records import user_owner_key
from app.services.simulation_service import SimulationService
from app.services.tariff_service import TariffService, TariffVersionError
from app.storage.models import DeviceStatus
from app.tariff.registry import TariffNotFoundError


def require_admin(principal: Principal = Depends(get_principal)) -> Principal:
    policy.require_admin(principal)
    return principal


router = APIRouter(prefix="/admin", tags=["administracja"], dependencies=[Depends(require_admin)])


# ----------------------------------------------------------------------
# Urzadzenia
# ----------------------------------------------------------------------
@router.get("/devices", response_model=list[CatalogDeviceView])
def list_all_devices(
    status_filter: DeviceStatus | None = Query(default=None, alias="status"),
    admin: AdminService = Depends(get_admin_service),
    principal: Principal = Depends(require_admin),
) -> list[CatalogDeviceView]:
    """Wszystkie urzadzenia, takze prywatne; ``?status=pending`` - do zatwierdzenia."""
    return [
        device_view(entry, principal)
        for entry in admin.devices_for_review(principal, status_filter)
    ]


@router.post("/devices/{device_id}/{action}", response_model=CatalogDeviceView)
def review_device(
    device_id: str,
    action: Literal["approve", "reject", "revoke"],
    payload: ReviewRequest | None = None,
    admin: AdminService = Depends(get_admin_service),
    principal: Principal = Depends(require_admin),
) -> CatalogDeviceView:
    """Zatwierdza (globalne), odrzuca z uzasadnieniem albo cofa zatwierdzenie."""
    note = payload.note if payload is not None else ""
    try:
        entry = admin.review_device(principal, device_id, action, note)
    except CatalogConflictError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return device_view(entry, principal)


# ----------------------------------------------------------------------
# Cenniki
# ----------------------------------------------------------------------
@router.post(
    "/tariffs/{tariff_id}/versions",
    response_model=TariffVersionSummary,
    status_code=status.HTTP_201_CREATED,
)
def publish_tariff_version(
    tariff_id: str,
    payload: TariffVersionCreate,
    tariffs: TariffService = Depends(get_tariff_service),
    principal: Principal = Depends(require_admin),
) -> TariffVersionSummary:
    """Nowa wersja cennika; poprzednie zostaja bez zmian dla zapisanych przebiegow."""
    try:
        view = tariffs.publish(
            tariff_id, payload.definition, note=payload.note, author_id=principal.user_id
        )
    except TariffNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except TariffVersionError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    return version_summary(view)


# ----------------------------------------------------------------------
# Konta
# ----------------------------------------------------------------------
@router.get("/users", response_model=list[UserSummary])
def list_users(
    admin: AdminService = Depends(get_admin_service),
    principal: Principal = Depends(require_admin),
) -> list[UserSummary]:
    return [
        UserSummary.model_validate(item, from_attributes=True)
        for item in admin.list_users(principal)
    ]


@router.delete("/users/{user_id}", response_model=UserDeletionSummary)
async def delete_user(
    user_id: int,
    admin: AdminService = Depends(get_admin_service),
    service: SimulationService = Depends(get_simulation_service),
    principal: Principal = Depends(require_admin),
) -> UserDeletionSummary:
    """Usuwa konto z prywatnymi zasobami i przebiegami; urzadzenia globalne zostaja."""
    result = admin.delete_user(principal, user_id)
    await service.discard_live_runs(user_owner_key(user_id) or "")
    return UserDeletionSummary.model_validate(result, from_attributes=True)


# ----------------------------------------------------------------------
# Przebiegi
# ----------------------------------------------------------------------
@router.get("/runs", response_model=list[RunSummary])
def list_all_runs(
    limit: int = Query(default=100, ge=1, le=1000),
    admin: AdminService = Depends(get_admin_service),
    principal: Principal = Depends(require_admin),
) -> list[RunSummary]:
    """Przebiegi wszystkich uzytkownikow (i systemowe), od najnowszego."""
    return [
        RunSummary.model_validate(entry, from_attributes=True)
        for entry in admin.all_runs(principal, limit)
    ]


@router.get("/comparisons", response_model=list[ComparisonSummary])
def list_all_comparisons(
    limit: int = Query(default=100, ge=1, le=1000),
    admin: AdminService = Depends(get_admin_service),
    principal: Principal = Depends(require_admin),
) -> list[ComparisonSummary]:
    return [
        ComparisonSummary.model_validate(entry, from_attributes=True)
        for entry in admin.all_comparisons(principal, limit)
    ]
