"""Strategia bazowa - odwzorowanie zachowania budynku bez optymalizacji cenowej.

Kazde zadanie rusza natychmiast po zgloszeniu, a termostaty pracuja na stalej nastawie:
scenariusz bazowy nie reaguje na cene energii w zaden sposob. Rolety pozostaja pod
wspolna regula bilansu cieplnego (patrz ``app.control.blinds``), bo zarzadzanie zyskami
slonecznymi nie jest przedmiotem badania i musi byc identyczne w obu przebiegach.
"""

from __future__ import annotations

from app.control.blinds import DECISION_INTERVAL_MINUTES, blinds_commands
from app.control.strategy import ControlContext
from app.simulation.devices.base import Actions, Command, DeviceState
from app.simulation.devices.charger import InterruptibleCharger
from app.simulation.devices.generation import BatteryDevice, BatteryMode
from app.simulation.devices.shiftable import ShiftableAppliance
from app.simulation.devices.thermal import AirConditionerDevice, DHWTankDevice, HeatPumpDevice
from app.simulation.world import WorldState


class NaiveStrategy:
    """Sterowanie reaktywne: rob wszystko od razu, nastawy pozostaja stale."""

    name = "baseline"

    def __init__(self) -> None:
        self._initialised = False
        self._blinds_position: float | None = None

    def reset(self, world: WorldState) -> None:
        self._initialised = False
        self._blinds_position = None

    def on_tick(self, ctx: ControlContext) -> list[Command]:
        commands: list[Command] = []
        if not self._initialised:
            commands.extend(self._fixed_setpoints(ctx))
            self._initialised = True
        commands.extend(self._start_everything_now(ctx))
        if ctx.now.minute % DECISION_INTERVAL_MINUTES == 0:
            blinds, self._blinds_position = blinds_commands(ctx, self._blinds_position)
            commands.extend(blinds)
        return commands

    def _fixed_setpoints(self, ctx: ControlContext) -> list[Command]:
        """Nastawy sa ustalane raz i nigdy nie reaguja na cene energii."""
        building = ctx.world.scenario.building
        commands: list[Command] = []
        for device in ctx.world.all_devices():
            if isinstance(device, HeatPumpDevice):
                commands.append(
                    Command(
                        device.id,
                        Actions.SET_SETPOINT,
                        {"setpoint_c": building.base_setpoint_c},
                    )
                )
            elif isinstance(device, DHWTankDevice):
                commands.append(
                    Command(
                        device.id,
                        Actions.SET_SETPOINT,
                        {"setpoint_c": device.config.setpoint_c},
                    )
                )
            elif isinstance(device, AirConditionerDevice):
                commands.append(
                    Command(
                        device.id,
                        Actions.SET_SETPOINT,
                        {"cooling_setpoint_c": building.cooling_setpoint_c},
                    )
                )
            elif isinstance(device, BatteryDevice):
                # Bez optymalizacji magazyn sluzy wylacznie autokonsumpcji energii z PV.
                commands.append(
                    Command(
                        device.id,
                        Actions.SET_BATTERY_MODE,
                        {"mode": BatteryMode.SELF_CONSUMPTION.value},
                    )
                )
        return commands

    def _start_everything_now(self, ctx: ControlContext) -> list[Command]:
        commands: list[Command] = []
        for device in ctx.world.all_devices():
            if device.state is not DeviceState.PENDING:
                continue
            appliance_ready = isinstance(device, ShiftableAppliance)
            charger_ready = isinstance(device, InterruptibleCharger) and device.connected
            if appliance_ready or charger_ready:
                commands.append(Command(device.id, Actions.START))
        return commands
