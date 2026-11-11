"""Endpointy przebiegow symulacji.

Przebieg cudzy albo nieistniejacy daje zawsze 404 z tym samym komunikatem.
Zapisane przebiegi pochodza z przestrzeni roboczej wywolujacego (baza dla kont,
pamiec sesji dla goscia), a przebiegi na zywo sa filtrowane po wlascicielu.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.api.deps import get_principal, get_simulation_service, get_workspace
from app.api.schemas import (
    DeviceCommandRequest,
    LiveRunView,
    RunInputs,
    RunSummary,
    SimulationResponse,
    SpeedRequest,
)
from app.auth.principal import Principal
from app.metrics.export import samples_to_csv
from app.metrics.report import RunReport
from app.services.simulation_service import (
    LiveRun,
    LiveRunNotFoundError,
    ScenarioNotFoundError,
    SimulationRequest,
    SimulationService,
)
from app.services.workspace import Workspace
from app.simulation.runner import SimulationMode, TickSample
from app.tariff.registry import TariffNotFoundError
from app.ws.manager import connection_manager

router = APIRouter(prefix="/simulations", tags=["symulacje"])

ExportFormat = Literal["csv", "json"]


def run_not_found(run_id: str) -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, f"Nie znaleziono przebiegu {run_id!r}")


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
    workspace: Workspace = Depends(get_workspace),
) -> SimulationResponse:
    """Uruchamia przebieg wsadowy (zwraca gotowy raport) albo przebieg na zywo."""
    try:
        if request.mode is SimulationMode.LIVE:
            live = service.start_live(request, listener=broadcast_tick, workspace=workspace)
            return SimulationResponse(
                run_id=live.run_id,
                mode=SimulationMode.LIVE,
                status=live.status.value,
                websocket_url=f"/ws/simulations/{live.run_id}",
            )

        # Przeliczenie wsadowe jest kosztowne obliczeniowo - wykonujemy je poza
        # petla zdarzen, zeby serwer pozostal responsywny.
        report, _ = await asyncio.to_thread(service.run_batch, request, workspace)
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
    workspace: Workspace = Depends(get_workspace),
) -> list[RunSummary]:
    """Historia wlasnych przebiegow, od najnowszego (gosc nie ma historii - 403)."""
    return [
        RunSummary.model_validate(entry, from_attributes=True)
        for entry in workspace.history_runs(limit)
    ]


@router.get("/live", response_model=list[LiveRunView])
def list_live_simulations(
    service: SimulationService = Depends(get_simulation_service),
    principal: Principal = Depends(get_principal),
) -> list[LiveRunView]:
    """Wlasne przebiegi uruchomione w trybie na zywo (administrator widzi wszystkie)."""
    return [_live_view(live) for live in service.live_runs(principal)]


@router.get("/{run_id}", response_model=RunReport)
def get_simulation(
    run_id: str,
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
    principal: Principal = Depends(get_principal),
) -> RunReport:
    """Raport przebiegu - zapisany albo z zakonczonego przebiegu na zywo."""
    report = workspace.run_report(run_id)
    if report is not None:
        return report

    live = _live_or_404(service, run_id, principal)
    if live.report is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Przebieg jeszcze trwa - raport bedzie dostepny po jego zakonczeniu.",
        )
    return live.report


@router.get("/{run_id}/inputs", response_model=RunInputs)
def get_simulation_inputs(run_id: str, workspace: Workspace = Depends(get_workspace)) -> RunInputs:
    """Migawka konfiguracji, parametry i wersja cennika, z ktora policzono przebieg."""
    inputs = workspace.run_inputs(run_id)
    if inputs is None:
        raise run_not_found(run_id)
    return RunInputs.model_validate(inputs, from_attributes=True)


@router.get("/{run_id}/status", response_model=LiveRunView)
def get_simulation_status(
    run_id: str,
    service: SimulationService = Depends(get_simulation_service),
    principal: Principal = Depends(get_principal),
) -> LiveRunView:
    """Postep i ostatnia migawka przebiegu na zywo."""
    return _live_view(_live_or_404(service, run_id, principal))


@router.get("/{run_id}/timeseries")
def get_timeseries(
    run_id: str,
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
    principal: Principal = Depends(get_principal),
) -> list[dict[str, Any]]:
    """Szereg czasowy przebiegu w rozdzielczosci zapisu."""
    samples = workspace.run_samples(run_id)
    if samples is not None:
        return samples
    live = _live_or_404(service, run_id, principal)
    return [sample.model_dump(mode="json") for sample in live.runner.samples]


@router.get("/{run_id}/export")
def export_timeseries(
    run_id: str,
    format: ExportFormat = Query(default="csv"),
    service: SimulationService = Depends(get_simulation_service),
    workspace: Workspace = Depends(get_workspace),
    principal: Principal = Depends(get_principal),
) -> Response:
    """Szereg czasowy jako plik CSV albo JSON - dziala takze dla goscia (z pamieci sesji)."""
    try:
        samples = list(service.live_run(run_id, principal).runner.samples)
    except LiveRunNotFoundError:
        stored = workspace.run_samples(run_id)
        if stored is None:
            raise run_not_found(run_id) from None
        samples = [TickSample.model_validate(item) for item in stored]

    if format == "json":
        content = json.dumps([sample.model_dump(mode="json") for sample in samples], indent=1)
        media_type = "application/json; charset=utf-8"
    else:
        content = samples_to_csv(samples)
        media_type = "text/csv; charset=utf-8"
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="przebieg_{run_id}.{format}"'},
    )


@router.post("/{run_id}/stop", response_model=LiveRunView)
def stop_simulation(
    run_id: str,
    service: SimulationService = Depends(get_simulation_service),
    principal: Principal = Depends(get_principal),
) -> LiveRunView:
    """Zatrzymuje przebieg na zywo po biezacym kroku."""
    try:
        return _live_view(service.stop_live(run_id, principal))
    except LiveRunNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@router.post("/{run_id}/speed", response_model=LiveRunView)
def set_simulation_speed(
    run_id: str,
    request: SpeedRequest,
    service: SimulationService = Depends(get_simulation_service),
    principal: Principal = Depends(get_principal),
) -> LiveRunView:
    """Zmienia tempo symulacji (ile minut symulacji przypada na sekunde rzeczywista)."""
    try:
        return _live_view(service.set_speed(run_id, request.minutes_per_second, principal))
    except LiveRunNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@router.post("/{run_id}/commands", status_code=status.HTTP_204_NO_CONTENT)
def send_command(
    run_id: str,
    request: DeviceCommandRequest,
    service: SimulationService = Depends(get_simulation_service),
    principal: Principal = Depends(get_principal),
) -> Response:
    """Reczne polecenie uzytkownika (np. otwarcie rolet, natychmiastowy start pralki)."""
    try:
        service.send_command(run_id, request.device_id, request.action, request.payload, principal)
    except LiveRunNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_simulation(run_id: str, workspace: Workspace = Depends(get_workspace)) -> Response:
    """Usuwa zapisany przebieg (wraz z porownaniami, w ktorych wystepuje)."""
    if not workspace.delete_run(run_id):
        raise run_not_found(run_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _live_or_404(service: SimulationService, run_id: str, principal: Principal) -> LiveRun:
    try:
        return service.live_run(run_id, principal)
    except LiveRunNotFoundError as exc:
        raise run_not_found(run_id) from exc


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
