"""Endpointy porownania scenariusza bazowego z zoptymalizowanym."""

from __future__ import annotations

import asyncio
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.api.deps import get_simulation_service, get_workspace
from app.api.schemas import ComparisonSummary
from app.metrics.comparison import ComparisonReport
from app.metrics.export import comparison_to_csv
from app.services.simulation_service import (
    ComparisonRequest,
    ScenarioNotFoundError,
    SimulationService,
)
from app.services.workspace import Workspace
from app.tariff.registry import TariffNotFoundError

router = APIRouter(prefix="/comparisons", tags=["porownania"])


@router.post("", response_model=ComparisonReport, status_code=status.HTTP_201_CREATED)
async def create_comparison(
    request: ComparisonRequest,
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
) -> ComparisonReport:
    """Uruchamia oba przebiegi na wspolnych danych wejsciowych i zwraca raport roznicowy."""
    try:
        return await asyncio.to_thread(service.compare, request, workspace)
    except ScenarioNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except TariffNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@router.get("", response_model=list[ComparisonSummary])
def list_comparisons(
    limit: int = Query(default=50, ge=1, le=500),
    workspace: Workspace = Depends(get_workspace),
) -> list[ComparisonSummary]:
    """Historia wlasnych porownan (gosc nie ma historii - 403)."""
    return [
        ComparisonSummary.model_validate(entry, from_attributes=True)
        for entry in workspace.history_comparisons(limit)
    ]


def _comparison_or_404(workspace: Workspace, comparison_id: str) -> ComparisonReport:
    comparison = workspace.comparison(comparison_id)
    if comparison is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"Nie znaleziono porownania {comparison_id!r}"
        )
    return comparison


@router.get("/{comparison_id}", response_model=ComparisonReport)
def get_comparison(
    comparison_id: str, workspace: Workspace = Depends(get_workspace)
) -> ComparisonReport:
    """Pelny raport porownawczy."""
    return _comparison_or_404(workspace, comparison_id)


@router.get("/{comparison_id}/export")
def export_comparison(
    comparison_id: str,
    format: Literal["csv", "json"] = Query(default="csv"),
    workspace: Workspace = Depends(get_workspace),
) -> Response:
    """Zestawienie obu przebiegow jako CSV albo pelny raport JSON (takze dla goscia)."""
    comparison = _comparison_or_404(workspace, comparison_id)
    if format == "json":
        content = comparison.model_dump_json(indent=2)
        media_type = "application/json; charset=utf-8"
    else:
        content = comparison_to_csv(comparison)
        media_type = "text/csv; charset=utf-8"
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="porownanie_{comparison_id}.{format}"'
        },
    )
