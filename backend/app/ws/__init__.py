"""Telemetria przebiegow na zywo (WebSocket)."""

from app.ws.manager import ConnectionManager, connection_manager
from app.ws.routes import router as websocket_router

__all__ = ["ConnectionManager", "connection_manager", "websocket_router"]
