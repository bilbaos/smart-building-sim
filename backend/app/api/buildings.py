"""Katalog urzadzen i kreator budynkow.

Opis pol kategorii pochodzi z modeli katalogu, wiec formularz w interfejsie i
walidacja po stronie serwera korzystaja z tych samych zakresow. Katalog i budynki
sa zawsze widziane przez przestrzen robocza wywolujacego: globalne + wlasne.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import ValidationError

from app.api.catalog import summarize_scenario
from app.api.deps import get_principal, get_simulation_service, get_workspace
from app.api.schemas import (
    BuildingDraft,
    BuildingPreview,
    BuildingView,
    CatalogDeviceCreate,
    CatalogDeviceUpdate,
    CatalogDeviceView,
    ScenarioSummary,
)
from app.auth import policy
from app.auth.errors import AccessDeniedError, ResourceNotFoundError
from app.auth.principal import Principal
from app.catalog.composer import BuildingSpec, describe_scenario
from app.catalog.errors import (
    CatalogConflictError,
    CatalogError,
    CatalogNotFoundError,
    CatalogReadOnlyError,
)
from app.catalog.models import (
    COMMON_FIELDS,
    CategoryDescription,
    describe_categories,
    parse_device,
)
from app.services.catalog_service import CatalogService
from app.services.guest_store import GuestLimitError
from app.services.records import DeviceEntry
from app.services.simulation_service import SimulationService
from app.services.workspace import Workspace

catalog_router = APIRouter(prefix="/catalog", tags=["katalog urzadzen"])
buildings_router = APIRouter(prefix="/buildings", tags=["budynki"])

PREVIEW_ID = "podglad"


ERROR_STATUS: tuple[tuple[type[CatalogError], int], ...] = (
    (CatalogNotFoundError, status.HTTP_404_NOT_FOUND),
    (CatalogConflictError, status.HTTP_409_CONFLICT),
    (CatalogReadOnlyError, status.HTTP_403_FORBIDDEN),
)


def _http_error(exc: CatalogError | GuestLimitError) -> HTTPException:
    """Bledny dobor urzadzen (BuildingCompositionError) i pozostale bledy to 400."""
    if isinstance(exc, GuestLimitError):
        return HTTPException(status.HTTP_409_CONFLICT, str(exc))
    code = next(
        (code for kind, code in ERROR_STATUS if isinstance(exc, kind)),
        status.HTTP_400_BAD_REQUEST,
    )
    return HTTPException(code, str(exc))


def _validation_error(exc: ValidationError) -> HTTPException:
    """Bledy walidacji jako jeden czytelny komunikat dla formularza."""
    messages = []
    for error in exc.errors(include_url=False):
        location = ".".join(str(part) for part in error["loc"])
        messages.append(f"{location}: {error['msg']}" if location else error["msg"])
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "; ".join(messages))


def _catalog(service: SimulationService) -> CatalogService:
    return service.catalog


def device_view(entry: DeviceEntry, principal: Principal | None) -> CatalogDeviceView:
    device = entry.device
    values: dict[str, Any] = device.model_dump(exclude=set(COMMON_FIELDS))
    editable = principal is not None and _can_edit(principal, entry)
    show_owner = principal is not None and principal.is_admin
    return CatalogDeviceView(
        id=device.id,
        category=device.category,
        name=device.name,
        eprel=device.eprel,
        source=device.source,
        built_in=entry.is_global,
        values=values,
        status=entry.status,
        editable=editable,
        review_note=entry.review_note,
        owner_login=entry.owner_login if show_owner else None,
        author_login=entry.author_login if show_owner else None,
        updated_at=entry.updated_at,
    )


def _can_edit(principal: Principal, entry: DeviceEntry) -> bool:
    try:
        policy.check_device_edit(principal, entry)
    except (AccessDeniedError, ResourceNotFoundError):
        return False
    return True


def _spec_from_draft(draft: BuildingDraft, building_id: str) -> BuildingSpec:
    return BuildingSpec.model_validate({**draft.model_dump(exclude={"id"}), "id": building_id})


def _parse(raw: dict[str, Any]) -> Any:
    try:
        return parse_device(raw)
    except ValidationError as exc:
        raise _validation_error(exc) from exc


# ----------------------------------------------------------------------
# Katalog urzadzen
# ----------------------------------------------------------------------
@catalog_router.get("/categories", response_model=list[CategoryDescription])
def list_categories() -> list[CategoryDescription]:
    """Pola formularza kazdej kategorii: etykieta, jednostka, zrodlo i zakres."""
    return describe_categories()


@catalog_router.get("/devices", response_model=list[CatalogDeviceView])
def list_devices(
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
    principal: Principal = Depends(get_principal),
) -> list[CatalogDeviceView]:
    """Urzadzenia globalne i wlasne, w kolejnosci kategorii."""
    return [device_view(entry, principal) for entry in _catalog(service).ordered_entries(workspace)]


@catalog_router.post(
    "/devices", response_model=CatalogDeviceView, status_code=status.HTTP_201_CREATED
)
def create_device(
    payload: CatalogDeviceCreate,
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
    principal: Principal = Depends(get_principal),
) -> CatalogDeviceView:
    """Dodaje urzadzenie: u administratora od razu globalne, u pozostalych prywatne."""
    catalog = _catalog(service)
    device = _parse(
        {
            **payload.values,
            "category": payload.category,
            "id": catalog.new_device_id(workspace, payload.name, payload.id),
            "name": payload.name,
            "eprel": payload.eprel or None,
            "source": payload.source,
        }
    )
    try:
        return device_view(catalog.add_device(workspace, device), principal)
    except (CatalogError, GuestLimitError) as exc:
        raise _http_error(exc) from exc


@catalog_router.put("/devices/{device_id}", response_model=CatalogDeviceView)
def update_device(
    device_id: str,
    payload: CatalogDeviceUpdate,
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
    principal: Principal = Depends(get_principal),
) -> CatalogDeviceView:
    """Zmienia parametry wlasnego urzadzenia; zgloszenie trzeba wtedy ponowic."""
    catalog = _catalog(service)
    current = catalog.find_device(workspace, device_id)
    device = _parse(
        {
            **payload.values,
            "category": current.device.category,
            "id": device_id,
            "name": payload.name,
            "eprel": payload.eprel or None,
            "source": payload.source,
        }
    )
    try:
        return device_view(catalog.update_device(workspace, device_id, device), principal)
    except CatalogError as exc:
        raise _http_error(exc) from exc


@catalog_router.post("/devices/{device_id}/submit", response_model=CatalogDeviceView)
def submit_device(
    device_id: str,
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
    principal: Principal = Depends(get_principal),
) -> CatalogDeviceView:
    """Zglasza wlasne urzadzenie do zatwierdzenia jako globalne (private/rejected -> pending)."""
    try:
        return device_view(_catalog(service).submit_device(workspace, device_id), principal)
    except CatalogError as exc:
        raise _http_error(exc) from exc


@catalog_router.post("/devices/{device_id}/withdraw", response_model=CatalogDeviceView)
def withdraw_device(
    device_id: str,
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
    principal: Principal = Depends(get_principal),
) -> CatalogDeviceView:
    """Wycofuje zgloszenie (pending -> private)."""
    try:
        return device_view(_catalog(service).withdraw_device(workspace, device_id), principal)
    except CatalogError as exc:
        raise _http_error(exc) from exc


@catalog_router.delete(
    "/devices/{device_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response
)
def delete_device(
    device_id: str,
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
) -> Response:
    """Usuwa wlasne urzadzenie, jesli nie jest uzywane w zadnym budynku."""
    try:
        _catalog(service).delete_device(workspace, device_id)
    except CatalogError as exc:
        raise _http_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ----------------------------------------------------------------------
# Budynki
# ----------------------------------------------------------------------
@buildings_router.get("", response_model=list[BuildingView])
def list_buildings(
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
) -> list[BuildingView]:
    """Opisy budynkow: trzy domyslne i wlasne."""
    return [
        BuildingView(spec=entry.spec, custom=not entry.is_default)
        for entry in _catalog(service).configuration_entries(workspace)
    ]


@buildings_router.post("/preview", response_model=BuildingPreview)
def preview_building(
    draft: BuildingDraft,
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
) -> BuildingPreview:
    """Sklada scenariusz bez zapisu i zwraca wyliczone parametry."""
    try:
        scenario = _catalog(service).preview(
            workspace, _spec_from_draft(draft, draft.id or PREVIEW_ID)
        )
    except CatalogError as exc:
        raise _http_error(exc) from exc
    return BuildingPreview(
        summary=summarize_scenario(scenario, custom=True),
        parameters=describe_scenario(scenario),
    )


@buildings_router.post("", response_model=ScenarioSummary, status_code=status.HTTP_201_CREATED)
def create_building(
    draft: BuildingDraft,
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
) -> ScenarioSummary:
    """Zapisuje budynek; od razu jest dostepny jako scenariusz symulacji."""
    catalog = _catalog(service)
    building_id = catalog.new_building_id(workspace, draft.name, draft.id)
    try:
        scenario = catalog.add_building(workspace, _spec_from_draft(draft, building_id))
    except (CatalogError, GuestLimitError) as exc:
        raise _http_error(exc) from exc
    return summarize_scenario(scenario, custom=True)


@buildings_router.put("/{building_id}", response_model=ScenarioSummary)
def update_building(
    building_id: str,
    draft: BuildingDraft,
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
) -> ScenarioSummary:
    """Zmienia wlasny budynek (domyslnych nie mozna zmieniac - 403)."""
    try:
        scenario = _catalog(service).update_building(
            workspace, _spec_from_draft(draft, building_id)
        )
    except CatalogError as exc:
        raise _http_error(exc) from exc
    return summarize_scenario(scenario, custom=True)


@buildings_router.delete(
    "/{building_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response
)
def delete_building(
    building_id: str,
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
) -> Response:
    """Usuwa wlasny budynek; domyslnych nie mozna usunac."""
    try:
        _catalog(service).delete_building(workspace, building_id)
    except CatalogError as exc:
        raise _http_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
