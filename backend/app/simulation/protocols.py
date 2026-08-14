"""Porty (interfejsy) wystawiane przez silnik symulacji.

Silnik nie zna konkretnych klas urzadzen - komunikuje sie z nimi przez ponizsze
protokoly. Dzieki temu ``SimulationRunner`` moze doreczac zgloszenia uzytkownika
i odczytywac temperature CWU, nie importujac modulow, ktore powstaja pozniej.

Protokoly celowo skladaja sie wylacznie z metod: pozwala to bezpiecznie uzywac
``isinstance`` dzieki dekoratorowi ``runtime_checkable``.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.simulation.environment.events import ApplianceRequest, ChargeRequest


@runtime_checkable
class ApplianceRequestReceiver(Protocol):
    """Urzadzenie przesuwalne przyjmujace zgloszenie cyklu (pralka, zmywarka, Roomba)."""

    def request_cycle(self, request: ApplianceRequest) -> None: ...


@runtime_checkable
class ChargeRequestReceiver(Protocol):
    """Odbiornik przerywalny przyjmujacy zgloszenie ladowania (wallbox, gniazdko)."""

    def request_charge(self, request: ChargeRequest) -> None: ...


@runtime_checkable
class WaterTemperatureSource(Protocol):
    """Urzadzenie znajace temperature cieplej wody uzytkowej (zasobnik CWU)."""

    def water_temperature_c(self) -> float: ...
