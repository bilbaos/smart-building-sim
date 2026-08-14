"""Endpointy porownania scenariusza bazowego z zoptymalizowanym."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.api.deps import get_repository, get_simulation_service
from app.api.schemas import ComparisonSummary
from app.metrics.comparison import ComparisonReport
from app.metrics.export import comparison_to_csv
from app.services.simulation_service import (
    ComparisonRequest,
    ScenarioNotFoundError,
    SimulationService,
)
from app.storage.repository import ComparisonNotFoundError, SimulationRepository
from app.tariff.registry import TariffNotFoundError

router = APIRouter(prefix="/comparisons", tags=["porownania"])


@router.post("", response_model=ComparisonReport, status_code=status.HTTP_201_CREATED)
async def create_comparison(
    request: ComparisonRequest,
    service: SimulationService = Depends(get_simulation_service),
) -> ComparisonReport:
    """Uruchamia oba przebiegi na wspolnych danych wejsciowych i zwraca raport roznicowy."""
    try:
        return await asyncio.to_thread(service.compare, request)
    except ScenarioNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except TariffNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@router.get("", response_model=list[ComparisonSummary])
def list_comparisons(
    limit: int = Query(default=50, ge=1, le=500),
    repository: SimulationRepository = Depends(get_repository),
) -> list[ComparisonSummary]:
    """Historia zapisanych porownan."""
    return [
        ComparisonSummary.model_validate(record, from_attributes=True)
        for record in repository.list_comparisons(limit)
    ]


@router.get("/{comparison_id}", response_model=ComparisonReport)
def get_comparison(
    comparison_id: str,
    repository: SimulationRepository = Depends(get_repository),
) -> ComparisonReport:
    """Pelny raport porownawczy."""
    try:
        return repository.get_comparison(comparison_id)
    except ComparisonNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@router.get("/{comparison_id}/export")
def export_comparison(
    comparison_id: str,
    repository: SimulationRepository = Depends(get_repository),
) -> Response:
    """Zestawienie wskaznikow obu przebiegow w formacie CSV."""
    try:
        comparison = repository.get_comparison(comparison_id)
    except ComparisonNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc

    return Response(
        content=comparison_to_csv(comparison),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="porownanie_{comparison_id}.csv"'},
    )
