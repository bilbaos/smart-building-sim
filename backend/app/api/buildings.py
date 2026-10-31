"""Katalog urzadzen i kreator budynkow.

Opis pol kategorii pochodzi z modeli katalogu, wiec formularz w interfejsie i
walidacja po stronie serwera korzystaja z tych samych zakresow. Budynki zapisane
w kreatorze sa od razu dostepne jako scenariusze symulacji i porownan.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import ValidationError

from app.api.catalog import summarize_scenario
from app.api.deps import get_simulation_service
from app.api.schemas import (
    BuildingDraft,
    BuildingPreview,
    BuildingView,
    CatalogDeviceCreate,
    CatalogDeviceView,
    ScenarioSummary,
)
from app.catalog.composer import BuildingSpec, describe_scenario
from app.catalog.errors import (
    CatalogConflictError,
    CatalogError,
    CatalogNotFoundError,
    CatalogReadOnlyError,
)
from app.catalog.models import (
    COMMON_FIELDS,
    CatalogDevice,
    CategoryDescription,
    describe_categories,
    parse_device,
)
from app.services.simulation_service import SimulationService

catalog_router = APIRouter(prefix="/catalog", tags=["katalog urzadzen"])
buildings_router = APIRouter(prefix="/buildings", tags=["budynki"])

PREVIEW_ID = "podglad"


ERROR_STATUS: tuple[tuple[type[CatalogError], int], ...] = (
    (CatalogNotFoundError, status.HTTP_404_NOT_FOUND),
    (CatalogConflictError, status.HTTP_409_CONFLICT),
    (CatalogReadOnlyError, status.HTTP_403_FORBIDDEN),
)


def _http_error(exc: CatalogError) -> HTTPException:
    """Bledny dobor urzadzen (BuildingCompositionError) i pozostale bledy to 400."""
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


def _device_view(device: CatalogDevice) -> CatalogDeviceView:
    values: dict[str, Any] = device.model_dump(exclude=set(COMMON_FIELDS))
    return CatalogDeviceView(
        id=device.id,
        category=device.category,
        name=device.name,
        eprel=device.eprel,
        source=device.source,
        built_in=device.built_in,
        values=values,
    )


def _spec_from_draft(draft: BuildingDraft, building_id: str) -> BuildingSpec:
    return BuildingSpec.model_validate({**draft.model_dump(exclude={"id"}), "id": building_id})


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
) -> list[CatalogDeviceView]:
    """Urzadzenia wbudowane i dodane przez uzytkownika, w kolejnosci kategorii."""
    return [_device_view(device) for device in service.catalog.catalog.devices()]


@catalog_router.post(
    "/devices", response_model=CatalogDeviceView, status_code=status.HTTP_201_CREATED
)
def create_device(
    payload: CatalogDeviceCreate,
    service: SimulationService = Depends(get_simulation_service),
) -> CatalogDeviceView:
    """Dodaje urzadzenie; wartosci sa sprawdzane wzgledem pol kategorii."""
    raw: dict[str, Any] = {
        **payload.values,
        "category": payload.category,
        "id": payload.id or service.catalog.new_device_id(payload.name),
        "name": payload.name,
        "eprel": payload.eprel or None,
        "source": payload.source,
    }
    try:
        device = parse_device(raw)
    except ValidationError as exc:
        raise _validation_error(exc) from exc
    try:
        return _device_view(service.catalog.add_device(device))
    except CatalogError as exc:
        raise _http_error(exc) from exc


@catalog_router.delete(
    "/devices/{device_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response
)
def delete_device(
    device_id: str,
    service: SimulationService = Depends(get_simulation_service),
) -> Response:
    """Usuwa urzadzenie uzytkownika, jesli nie jest uzywane w zadnym budynku."""
    try:
        service.catalog.delete_device(device_id)
    except CatalogError as exc:
        raise _http_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ----------------------------------------------------------------------
# Budynki
# ----------------------------------------------------------------------
@buildings_router.get("", response_model=list[BuildingView])
def list_buildings(
    service: SimulationService = Depends(get_simulation_service),
) -> list[BuildingView]:
    """Opisy budynkow: wbudowane i utworzone w kreatorze."""
    return [BuildingView(spec=spec, custom=custom) for spec, custom in service.catalog.specs()]


@buildings_router.post("/preview", response_model=BuildingPreview)
def preview_building(
    draft: BuildingDraft,
    service: SimulationService = Depends(get_simulation_service),
) -> BuildingPreview:
    """Sklada scenariusz bez zapisu i zwraca wyliczone parametry."""
    try:
        scenario = service.catalog.preview(_spec_from_draft(draft, draft.id or PREVIEW_ID))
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
) -> ScenarioSummary:
    """Zapisuje budynek; od razu jest dostepny jako scenariusz symulacji."""
    building_id = draft.id or service.catalog.new_building_id(draft.name)
    try:
        scenario = service.catalog.add_building(_spec_from_draft(draft, building_id))
    except CatalogError as exc:
        raise _http_error(exc) from exc
    return summarize_scenario(scenario, custom=True)


@buildings_router.delete(
    "/{building_id}", status_code=status.HTTP_204_NO_CONTENT, response_class=Response
)
def delete_building(
    building_id: str,
    service: SimulationService = Depends(get_simulation_service),
) -> Response:
    """Usuwa budynek uzytkownika; wbudowanych nie mozna usunac."""
    try:
        service.catalog.delete_building(building_id)
    except CatalogError as exc:
        raise _http_error(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
