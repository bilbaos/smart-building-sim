"""Kanal WebSocket z telemetria przebiegu na zywo.

Protokol jest dwukierunkowy: serwer wysyla ramki ``tick`` po kazdym kroku
symulacji, a klient moze odsylac polecenia sterujace (reczny start urzadzenia,
zmiana tempa, zatrzymanie). Dzieki temu panel na zywo dziala bez odpytywania
serwera zapytaniami HTTP.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api.deps import get_auth_service, get_simulation_service
from app.auth.principal import Principal
from app.core.config import get_settings
from app.services.simulation_service import LiveRunNotFoundError, SimulationService
from app.ws.manager import connection_manager

router = APIRouter(tags=["telemetria"])

WS_UNAUTHENTICATED = 4401
WS_FORBIDDEN_ORIGIN = 4403
WS_RUN_NOT_FOUND = 4404


def _origin_allowed(websocket: WebSocket) -> bool:
    """Lista dozwolonych stron (opcjonalna); bez niej chroni ciasteczko SameSite=Lax."""
    allowed = get_settings().ws_allowed_origins
    origin = websocket.headers.get("origin")
    return not allowed or origin is None or origin in allowed


@router.websocket("/ws/simulations/{run_id}")
async def simulation_telemetry(websocket: WebSocket, run_id: str) -> None:
    if not _origin_allowed(websocket):
        await websocket.close(code=WS_FORBIDDEN_ORIGIN, reason="Niedozwolone zrodlo polaczenia")
        return
    token = websocket.cookies.get(get_settings().session_cookie_name)
    principal = get_auth_service().resolve(token)
    if principal is None:
        await websocket.close(code=WS_UNAUTHENTICATED, reason="Wymagana sesja")
        return

    service = get_simulation_service()
    try:
        # Cudzy przebieg zamyka polaczenie tak samo jak nieistniejacy.
        live = service.live_run(run_id, principal)
    except LiveRunNotFoundError:
        await websocket.close(code=WS_RUN_NOT_FOUND, reason="Nie znaleziono przebiegu")
        return

    await connection_manager.connect(run_id, websocket)
    await websocket.send_json(
        {
            "type": "hello",
            "run_id": run_id,
            "status": live.status.value,
            "progress": live.progress(),
            "start": live.runner.config.start.isoformat(),
            "end": live.runner.config.end.isoformat(),
            "scenario_id": live.runner.config.scenario_id,
            "tariff_id": live.runner.config.tariff_id,
            "strategy": live.runner.config.strategy,
            "devices": [item.model_dump(mode="json") for item in live.runner.world.snapshots()],
        }
    )

    try:
        while True:
            message = await websocket.receive_json()
            response = _handle_message(service, run_id, message, principal)
            if response is not None:
                await websocket.send_json(response)
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # pragma: no cover - niepoprawna ramka nie moze ubic serwera
        await websocket.send_json({"type": "error", "message": str(exc)})
    finally:
        await connection_manager.disconnect(run_id, websocket)


def _handle_message(
    service: SimulationService, run_id: str, message: dict[str, Any], principal: Principal
) -> dict[str, Any] | None:
    """Obsluguje polecenie przyslane przez klienta; zwraca ewentualna odpowiedz."""
    kind = message.get("type")

    if kind == "ping":
        return {"type": "pong"}

    if kind == "command":
        service.send_command(
            run_id,
            message.get("device_id", ""),
            message.get("action", ""),
            message.get("payload") or {},
            principal,
        )
        return {"type": "ack", "action": message.get("action")}

    if kind == "speed":
        live = service.set_speed(run_id, float(message.get("minutes_per_second", 60.0)), principal)
        return {
            "type": "ack",
            "action": "speed",
            "minutes_per_second": live.runner.config.speed_minutes_per_second,
        }

    if kind == "stop":
        live = service.stop_live(run_id, principal)
        return {"type": "ack", "action": "stop", "status": live.status.value}

    return {"type": "error", "message": f"Nieznany typ wiadomosci: {kind!r}"}
