"""Sterowanie roletami wspolne dla obu porownywanych scenariuszy.

Rolety swiadomie nie naleza do mechanizmow optymalizacji cenowej. Decyduja o zyskach
slonecznych, czyli o zapotrzebowaniu budynku na cieplo i chlod, a nie o tym, w ktorej
godzinie energia jest kupowana. Gdyby tylko scenariusz zoptymalizowany zamykal rolety
w upalne popoludnie, roznica kosztow obejmowalaby przede wszystkim oszczednosc na pracy
klimatyzacji i nie dalaby sie przypisac przesunieciu obciazen w czasie - a to ono jest
przedmiotem badania.

Dlatego oba scenariusze korzystaja z tej samej reguly, odpowiadajacej rozsadnemu
zachowaniu mieszkancow lub prostej automatyce: w sezonie grzewczym wpuszczamy slonce,
w upale zaslaniamy okna, po zmierzchu rolety sa zamkniete.
"""

from __future__ import annotations

from app.control.strategy import ControlContext
from app.simulation.devices.base import Actions, Command
from app.simulation.devices.envelope import BlindsDevice

#: Elewacja slonca, powyzej ktorej rolety maja sens jako regulator zyskow.
SUN_UP_ELEVATION_DEG = 3.0
#: Prog reakcji na zmiane pozycji - eliminuje szum komend.
POSITION_EPSILON = 0.05
#: Co ile minut symulacji podejmowana jest decyzja o pozycji rolet.
DECISION_INTERVAL_MINUTES = 15
#: Pozycja rolet po zmierzchu (zamkniete ograniczaja straty ciepla).
NIGHT_POSITION = 0.0
#: Pozycja w upale - waskie szczeliny zostawiaja doswietlenie wnetrza.
SHADING_POSITION = 0.1
#: Pozycja w sezonie grzewczym przy slonecznej pogodzie.
SOLAR_GAIN_POSITION = 1.0
#: Pozycja neutralna w pogodzie przejsciowej.
NEUTRAL_POSITION = 0.7


def target_blinds_position(ctx: ControlContext) -> float:
    """Pozycja rolet wynikajaca z bilansu cieplnego budynku (0 - zamkniete, 1 - otwarte)."""
    building = ctx.world.scenario.building
    weather = ctx.weather

    if weather.sun_elevation_deg <= SUN_UP_ELEVATION_DEG:
        return NIGHT_POSITION

    indoor = ctx.world.indoor_temp_c
    comfort_max = building.comfort_max_at(ctx.outdoor_running_mean_c)
    overheating = (
        indoor >= comfort_max - 0.8 or weather.temperature_c >= building.cooling_setpoint_c - 3.0
    )
    if overheating:
        return SHADING_POSITION
    if weather.temperature_c < 16.0:
        return SOLAR_GAIN_POSITION
    return NEUTRAL_POSITION


def blinds_commands(ctx: ControlContext, previous: float | None) -> tuple[list[Command], float]:
    """Komendy dla rolet oraz pozycja, ktora nalezy zapamietac do nastepnej decyzji."""
    devices = [device for device in ctx.world.all_devices() if isinstance(device, BlindsDevice)]
    if not devices:
        return [], previous if previous is not None else NIGHT_POSITION

    position = target_blinds_position(ctx)
    if previous is not None and abs(previous - position) < POSITION_EPSILON:
        return [], previous

    commands = [
        Command(device.id, Actions.SET_POSITION, {"position": position}) for device in devices
    ]
    return commands, position
