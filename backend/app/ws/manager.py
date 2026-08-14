"""Rozglaszanie telemetrii przebiegow na zywo przez WebSocket.

Kazdy przebieg ma wlasny kanal identyfikowany przez ``run_id``. Menedzer jest
odporny na zerwane polaczenia - klient, ktory sie rozlaczyl, jest po cichu usuwany
z listy odbiorcow, zeby awaria przegladarki nie zatrzymala symulacji.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any

from fastapi import WebSocket


class ConnectionManager:
    """Rejestr aktywnych polaczen WebSocket pogrupowanych po przebiegu."""

    def __init__(self) -> None:
        self._connections: dict[str, set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()

    async def connect(self, run_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections[run_id].add(websocket)

    async def disconnect(self, run_id: str, websocket: WebSocket) -> None:
        async with self._lock:
            self._connections[run_id].discard(websocket)
            if not self._connections[run_id]:
                self._connections.pop(run_id, None)

    def connection_count(self, run_id: str) -> int:
        return len(self._connections.get(run_id, ()))

    async def broadcast(self, run_id: str, message: dict[str, Any]) -> None:
        """Wysyla ramke do wszystkich odbiorcow danego przebiegu."""
        targets = list(self._connections.get(run_id, ()))
        if not targets:
            return

        stale: list[WebSocket] = []
        for websocket in targets:
            try:
                await websocket.send_json(message)
            except Exception:
                stale.append(websocket)

        if stale:
            async with self._lock:
                for websocket in stale:
                    self._connections[run_id].discard(websocket)


connection_manager = ConnectionManager()
