"""Endpointy przebiegow symulacji."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.api.deps import get_repository, get_simulation_service
from app.api.schemas import (
    DeviceCommandRequest,
    LiveRunView,
    RunSummary,
    SimulationResponse,
    SpeedRequest,
)
from app.metrics.export import samples_to_csv
from app.metrics.report import RunReport
from app.services.simulation_service import (
    LiveRun,
    LiveRunNotFoundError,
    ScenarioNotFoundError,
    SimulationRequest,
    SimulationService,
)
from app.simulation.runner import SimulationMode, TickSample
from app.storage.repository import RunNotFoundError, SimulationRepository
from app.tariff.registry import TariffNotFoundError
from app.ws.manager import connection_manager

router = APIRouter(prefix="/simulations", tags=["symulacje"])


async def broadcast_tick(run_id: str, sample: TickSample) -> None:
    """Rozglasza migawke kroku wraz ze stanem urzadzen do klientow WebSocket."""
    service = get_simulation_service()
    try:
        live = service.live_run(run_id)
    except LiveRunNotFoundError:
        return

    await connection_manager.broadcast(
        run_id,
        {
            "type": "tick",
            "run_id": run_id,
            "progress": live.progress(),
            "status": live.status.value,
            "sample": sample.model_dump(mode="json"),
            "devices": [item.model_dump(mode="json") for item in live.runner.world.snapshots()],
        },
    )


@router.post("", response_model=SimulationResponse, status_code=status.HTTP_201_CREATED)
async def create_simulation(
    request: SimulationRequest,
    service: SimulationService = Depends(get_simulation_service),
) -> SimulationResponse:
    """Uruchamia przebieg wsadowy (zwraca gotowy raport) albo przebieg na zywo."""
    try:
        if request.mode is SimulationMode.LIVE:
            live = service.start_live(request, listener=broadcast_tick)
            return SimulationResponse(
                run_id=live.run_id,
                mode=SimulationMode.LIVE,
                status=live.status.value,
                websocket_url=f"/ws/simulations/{live.run_id}",
            )

        # Przeliczenie wsadowe jest kosztowne obliczeniowo - wykonujemy je poza
        # petla zdarzen, zeby serwer pozostal responsywny.
        report, _ = await asyncio.to_thread(service.run_batch, request)
    except ScenarioNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except TariffNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    return SimulationResponse(
        run_id=report.run_id,
        mode=SimulationMode.BATCH,
        status="finished",
        report=report,
    )


@router.get("", response_model=list[RunSummary])
def list_simulations(
    limit: int = Query(default=50, ge=1, le=500),
    repository: SimulationRepository = Depends(get_repository),
) -> list[RunSummary]:
    """Historia zapisanych przebiegow, od najnowszego."""
    return [
        RunSummary.model_validate(record, from_attributes=True)
        for record in repository.list_runs(limit)
    ]


@router.get("/live", response_model=list[LiveRunView])
def list_live_simulations(
    service: SimulationService = Depends(get_simulation_service),
) -> list[LiveRunView]:
    """Przebiegi aktualnie uruchomione w trybie na zywo."""
    return [_live_view(live) for live in service.live_runs()]


@router.get("/{run_id}", response_model=RunReport)
def get_simulation(
    run_id: str,
    service: SimulationService = Depends(get_simulation_service),
    repository: SimulationRepository = Depends(get_repository),
) -> RunReport:
    """Raport przebiegu - z bazy albo z zakonczonego przebiegu na zywo."""
    try:
        return repository.get_run_report(run_id)
    except RunNotFoundError:
        pass

    try:
        live = service.live_run(run_id)
    except LiveRunNotFoundError as exc:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"Nie znaleziono przebiegu {run_id!r}"
        ) from exc

    if live.report is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Przebieg jeszcze trwa - raport bedzie dostepny po jego zakonczeniu.",
        )
    return live.report


@router.get("/{run_id}/status", response_model=LiveRunView)
def get_simulation_status(
    run_id: str,
    service: SimulationService = Depends(get_simulation_service),
) -> LiveRunView:
    """Postep i ostatnia migawka przebiegu na zywo."""
    try:
        return _live_view(service.live_run(run_id))
    except LiveRunNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@router.get("/{run_id}/timeseries")
def get_timeseries(
    run_id: str,
    service: SimulationService = Depends(get_simulation_service),
    repository: SimulationRepository = Depends(get_repository),
) -> list[dict[str, Any]]:
    """Szereg czasowy przebiegu w rozdzielczosci zapisu."""
    try:
        return repository.get_run_samples(run_id)
    except RunNotFoundError:
        pass

    try:
        live = service.live_run(run_id)
    except LiveRunNotFoundError as exc:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"Nie znaleziono przebiegu {run_id!r}"
        ) from exc
    return [sample.model_dump(mode="json") for sample in live.runner.samples]


@router.get("/{run_id}/export")
def export_timeseries(
    run_id: str,
    service: SimulationService = Depends(get_simulation_service),
) -> Response:
    """Szereg czasowy w formacie CSV - do wykresow i analiz w pracy."""
    try:
        live = service.live_run(run_id)
        samples = live.runner.samples
    except LiveRunNotFoundError:
        samples = _samples_from_storage(run_id)

    content = samples_to_csv(samples)
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="przebieg_{run_id}.csv"'},
    )


@router.post("/{run_id}/stop", response_model=LiveRunView)
def stop_simulation(
    run_id: str,
    service: SimulationService = Depends(get_simulation_service),
) -> LiveRunView:
    """Zatrzymuje przebieg na zywo po biezacym kroku."""
    try:
        return _live_view(service.stop_live(run_id))
    except LiveRunNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@router.post("/{run_id}/speed", response_model=LiveRunView)
def set_simulation_speed(
    run_id: str,
    request: SpeedRequest,
    service: SimulationService = Depends(get_simulation_service),
) -> LiveRunView:
    """Zmienia tempo symulacji (ile minut symulacji przypada na sekunde rzeczywista)."""
    try:
        return _live_view(service.set_speed(run_id, request.minutes_per_second))
    except LiveRunNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@router.post("/{run_id}/commands", status_code=status.HTTP_204_NO_CONTENT)
def send_command(
    run_id: str,
    request: DeviceCommandRequest,
    service: SimulationService = Depends(get_simulation_service),
) -> Response:
    """Reczne polecenie uzytkownika (np. otwarcie rolet, natychmiastowy start pralki)."""
    try:
        service.send_command(run_id, request.device_id, request.action, request.payload)
    except LiveRunNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_simulation(
    run_id: str,
    repository: SimulationRepository = Depends(get_repository),
) -> Response:
    """Usuwa zapisany przebieg z historii."""
    if not repository.delete_run(run_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Nie znaleziono przebiegu {run_id!r}")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _samples_from_storage(run_id: str) -> list[TickSample]:
    repository = get_repository()
    try:
        raw = repository.get_run_samples(run_id)
    except RunNotFoundError as exc:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"Nie znaleziono przebiegu {run_id!r}"
        ) from exc
    return [TickSample.model_validate(item) for item in raw]


def _live_view(live: LiveRun) -> LiveRunView:
    config = live.runner.config
    return LiveRunView(
        run_id=live.run_id,
        status=live.status.value,
        progress=live.progress(),
        current_time=live.runner.clock.current,
        start=config.start,
        end=config.end,
        scenario_id=config.scenario_id,
        tariff_id=config.tariff_id,
        strategy=config.strategy,
        speed_minutes_per_second=config.speed_minutes_per_second,
        comfort_min_c=config.comfort_min_c,
        comfort_max_c=config.comfort_max_c,
        error=live.error,
        last_sample=live.last_sample,
        report=live.report,
    )
