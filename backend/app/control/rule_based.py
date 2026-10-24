"""Strategia regulowa swiadoma cen energii.

Planowanie odbywa sie w schemacie rolling horizon: krzywa cen jest odswiezana co
godzine symulacji, a decyzje raz podjete nie sa cofane (zasada zobowiazania).
Dzieki temu koszt obliczeniowy pozostaje niski, a zachowanie systemu jest stabilne
i latwe do przesledzenia w raporcie.

Optymalizacja obejmuje piec mechanizmow:

1. przesuniecie nieprzerywalnych cykli AGD w najtansze okno spelniajace termin,
2. rozbicie ladowania na najtansze godziny doby (odbiorniki przerywalne),
3. wykorzystanie bezwladnosci cieplnej budynku i zasobnika CWU jako magazynu
   energii przez zmiane nastawy w granicach pasma komfortu,
4. sterowanie roletami pod bilans zyskow slonecznych,
5. plan magazynu energii z prognozy PV i obciazenia (programowanie dynamiczne).

Wszystkie decyzje przechodza przez wspolna tabele rezerwacji mocy, ktora pilnuje
limitu mocy przylacza.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.control.battery_plan import BatteryModel, plan_battery
from app.control.blinds import DECISION_INTERVAL_MINUTES as BLINDS_DECISION_INTERVAL_MINUTES
from app.control.blinds import blinds_commands
from app.control.planning import (
    MINUTES_IN_HOUR,
    ReservationTable,
    expand_hourly,
    find_cheapest_start,
    merge_windows,
    minute_prices,
    minute_profile,
    presence_penalty,
    pv_forecast_kw,
    uncontrolled_load_forecast,
)
from app.control.strategy import ControlContext
from app.simulation.devices.base import Actions, Command, DeviceState
from app.simulation.devices.charger import InterruptibleCharger
from app.simulation.devices.generation import BatteryDevice, BatteryMode
from app.simulation.devices.shiftable import ShiftableAppliance
from app.simulation.devices.thermal import AirConditionerDevice, DHWTankDevice, HeatPumpDevice
from app.simulation.world import WorldState
from app.tariff.calendar import HolidayCalendar, PolishHolidayCalendar

SETPOINT_EPSILON = 0.05
#: Identyfikator rezerwacji mocy dla obciazenia, ktorego planer nie moze przesunac.
UNCONTROLLED_RESERVATION_ID = "__uncontrolled__"
#: Po tylu godzinach bezczynnosci urzadzenia HVAC przestajemy magazynowac w budynku.
PRECONDITIONING_IDLE_LIMIT_HOURS = 6
#: Udzial mocy znamionowej pompy ciepla, powyzej ktorego rezygnujemy z modulacji nastawy.
CAPACITY_RESERVE_RATIO = 0.8
#: Moc, ponizej ktorej okno ladowania traktujemy jako niedostepne.
CHARGE_POWER_EPSILON_KW = 0.05


class PriceAwareRuleStrategy:
    """Planer regulowy minimalizujacy koszt zakupu energii przy zachowaniu komfortu."""

    name = "optimized"

    def __init__(
        self,
        *,
        cheap_quantile: float = 0.35,
        expensive_quantile: float = 0.70,
        lookahead_hours: int = 5,
        absent_penalty_pln: float = 0.20,
        candidate_step_minutes: int = 5,
        holiday_calendar: HolidayCalendar | None = None,
    ) -> None:
        self.cheap_quantile = cheap_quantile
        self.expensive_quantile = expensive_quantile
        self.lookahead_hours = lookahead_hours
        self.absent_penalty_pln = absent_penalty_pln
        self.candidate_step_minutes = candidate_step_minutes
        self.calendar: HolidayCalendar = holiday_calendar or PolishHolidayCalendar()

        self._table = ReservationTable(limit_kw=float("inf"))
        self._setpoints: dict[str, float] = {}
        self._charger_plans: dict[str, datetime | None] = {}
        self._blinds_position: float | None = None
        self._hvac_runtime: dict[str, float] = {}
        self._hvac_idle_hours: dict[str, int] = {}
        self._initialised = False

    # ------------------------------------------------------------------
    # Cykl zycia
    # ------------------------------------------------------------------
    def reset(self, world: WorldState) -> None:
        self._table = ReservationTable(limit_kw=world.grid_limit_kw)
        self._setpoints = {}
        self._charger_plans = {}
        self._blinds_position = None
        self._hvac_runtime = {}
        self._hvac_idle_hours = {}
        self._initialised = False

    def on_tick(self, ctx: ControlContext) -> list[Command]:
        self._table.prune(ctx.now)
        self._refresh_uncontrolled_reservation(ctx)

        commands: list[Command] = []
        commands.extend(self._plan_flexible(ctx))

        if ctx.is_hour_boundary or not self._initialised:
            commands.extend(self._thermal_commands(ctx))
            commands.extend(self._battery_commands(ctx))
            self._initialised = True

        if ctx.now.minute % BLINDS_DECISION_INTERVAL_MINUTES == 0:
            commands.extend(self._blinds_commands(ctx))
        return commands

    def _refresh_uncontrolled_reservation(self, ctx: ControlContext) -> None:
        """Blokuje w tabeli rezerwacji moc potrzebna ogrzewaniu, CWU i obciazeniu bytowemu.

        Rezerwacja jest odswiezana razem z krzywa cen, wiec plan zawsze opiera sie na
        aktualnej prognozie pogody.
        """
        if not ctx.is_hour_boundary and self._initialised:
            return
        if not ctx.forecast:
            return

        profile = expand_hourly(
            uncontrolled_load_forecast(scenario=ctx.world.scenario, forecast=ctx.forecast)
        )
        self._table.release(UNCONTROLLED_RESERVATION_ID)
        self._table.reserve(UNCONTROLLED_RESERVATION_ID, ctx.prices.start, profile)

    def _plan_flexible(self, ctx: ControlContext) -> list[Command]:
        """Planuje odbiorniki elastyczne: najpierw cykle AGD, potem ladowanie.

        Obie grupy konkuruja o te sama moc przylacza - ladowanie dostaje moc, ktora
        zostaje po zarezerwowaniu cykli AGD.
        """
        commands = self._plan_appliances(ctx)
        commands.extend(self._plan_chargers(ctx))
        return commands

    # ------------------------------------------------------------------
    # 1. Nieprzerywalne cykle AGD
    # ------------------------------------------------------------------
    def _pending_appliances(self, ctx: ControlContext) -> list[ShiftableAppliance]:
        """Urzadzenia AGD ze zgloszeniem oczekujacym na wskazanie godziny startu.

        Urzadzenia nadrzedne trafiaja na poczatek listy, a w kolejnych grupach decyduje
        termin - planer musi znac plan rodzica przed planowaniem urzadzenia zaleznego.
        """
        pending = [
            device
            for device in ctx.world.all_devices()
            if isinstance(device, ShiftableAppliance) and device.state is DeviceState.PENDING
        ]
        pending.sort(
            key=lambda device: (
                device.config.depends_on is not None,
                device.deadline() or ctx.now,
            )
        )
        return pending

    def _plan_appliances(self, ctx: ControlContext) -> list[Command]:
        pending = self._pending_appliances(ctx)
        if not pending:
            return []

        prices = minute_prices(ctx.prices)
        horizon_minutes = len(prices)
        curve_start = ctx.prices.start
        reserved = self._table.snapshot(curve_start, horizon_minutes)

        planned_finish: dict[str, datetime] = {}
        commands: list[Command] = []

        for device in pending:
            profile = minute_profile(device.config.phases)
            duration = timedelta(minutes=len(profile))

            earliest = ctx.now
            parent = device.parent
            if parent is not None:
                earliest = max(earliest, self._parent_release(parent, planned_finish, ctx.now))

            deadline = device.deadline() or (curve_start + timedelta(minutes=horizon_minutes))
            dependents_limit = self._dependents_finish_limit(device, pending)
            if dependents_limit is not None:
                deadline = min(deadline, dependents_limit)
            latest = deadline - duration
            horizon_end = curve_start + timedelta(minutes=horizon_minutes) - duration
            latest = min(latest, horizon_end)
            if latest < earliest:
                # Termin jest juz nierealny - uruchamiamy najwczesniej jak sie da.
                latest = earliest

            penalty = None
            if device.config.prefer_absent:
                penalty = presence_penalty(
                    curve_start=curve_start,
                    horizon_minutes=horizon_minutes,
                    duration_minutes=len(profile),
                    household=ctx.world.scenario.household,
                    calendar=self.calendar,
                    penalty_pln=self.absent_penalty_pln,
                    step_minutes=self.candidate_step_minutes,
                )

            candidate = find_cheapest_start(
                profile=profile,
                prices=prices,
                curve_start=curve_start,
                earliest=earliest,
                latest=latest,
                reserved=reserved,
                table=self._table,
                step_minutes=self.candidate_step_minutes,
                penalty=penalty,
            )
            if candidate is None:
                continue

            self._table.reserve(device.id, candidate.start, profile)
            _apply_to_reserved(reserved, profile, candidate.offset_minutes)
            planned_finish[device.id] = candidate.start + duration
            commands.append(Command(device.id, Actions.SCHEDULE, {"start": candidate.start}))

        return commands

    @staticmethod
    def _dependents_finish_limit(
        device: ShiftableAppliance, pending: list[ShiftableAppliance]
    ) -> datetime | None:
        """Najpozniejszy koniec cyklu, po ktorym urzadzenia zalezne zdaza przed terminem.

        Bez tego ograniczenia pralka planowana pod wlasny termin konczylaby tuz przed nim,
        a suszarka, ktora moze ruszyc dopiero po praniu, przekraczalaby swoj.
        """
        limits = [
            child_deadline - timedelta(minutes=child.duration_minutes)
            for child in pending
            if child.parent is device and (child_deadline := child.deadline()) is not None
        ]
        return min(limits, default=None)

    @staticmethod
    def _parent_release(
        parent: ShiftableAppliance,
        planned_finish: dict[str, datetime],
        now: datetime,
    ) -> datetime:
        """Moment, w ktorym urzadzenie nadrzedne zwolni zaleznosc.

        Komendy wydane w tym kroku trafiaja do urzadzen dopiero po zakonczeniu
        planowania, wiec plan rodzica trzeba odczytac z lokalnego slownika, a nie
        ze stanu urzadzenia.
        """
        if parent.id in planned_finish:
            return planned_finish[parent.id]
        if parent.state is DeviceState.RUNNING:
            return now + timedelta(minutes=parent.remaining_minutes)
        if parent.state is DeviceState.SCHEDULED and parent.planned_start is not None:
            return parent.planned_start + timedelta(minutes=parent.duration_minutes)
        if parent.is_busy:
            return now + timedelta(minutes=parent.duration_minutes)
        return now

    # ------------------------------------------------------------------
    # 2. Odbiorniki przerywalne (wallbox, gniazdka)
    # ------------------------------------------------------------------
    def _charger_candidates(self, ctx: ControlContext) -> list[InterruptibleCharger]:
        """Ladowarki wymagajace nowego planu okien ladowania.

        Przy okazji zwalnia rezerwacje mocy odlaczonych ladowarek: raz podjete decyzje
        nie sa cofane, ale odjechany samochod nie moze blokowac mocy przylacza.
        """
        candidates: list[InterruptibleCharger] = []
        for device in ctx.world.all_devices():
            if not isinstance(device, InterruptibleCharger):
                continue
            if not device.connected:
                if self._charger_plans.get(device.id) is not None:
                    self._table.release(device.id)
                self._charger_plans[device.id] = None
                continue
            if self._charger_plans.get(device.id) == device.current_deadline:
                continue
            candidates.append(device)
        return candidates

    def _plan_chargers(self, ctx: ControlContext) -> list[Command]:
        commands: list[Command] = []
        for device in self._charger_candidates(ctx):
            windows = self._select_charge_windows(ctx, device)
            self._charger_plans[device.id] = device.current_deadline
            if windows:
                self._table.release(device.id)
                for start, end, power_kw in windows:
                    self._table.reserve_window(device.id, start, end, power_kw)
                merged = merge_windows([(start, end) for start, end, _ in windows])
                commands.append(Command(device.id, Actions.SET_CHARGE_WINDOWS, {"windows": merged}))
        return commands

    def _select_charge_windows(
        self, ctx: ControlContext, device: InterruptibleCharger
    ) -> list[tuple[datetime, datetime, float]]:
        """Wybiera najtansze godziny pokrywajace zapotrzebowanie na energie.

        Zwraca okna wraz z moca, ktora ladowarka w nich dostanie. W godzinie, w ktorej
        przylacze jest czesciowo zajete, uklad zarzadzania moca i tak ograniczy ladowanie
        do pozostalej mocy - liczenie jej jako pelnej godziny ladowania prowadziloby do
        niedotrzymania terminu przy duzym wallboxie na niewielkim przylaczu.
        """
        minutes_needed = device.minutes_needed()
        if minutes_needed <= 0.0:
            return []

        curve = ctx.prices
        horizon_minutes = len(curve) * 60
        reserved = self._table.snapshot(curve.start, horizon_minutes)
        deadline = device.current_deadline or curve.end

        slots: list[tuple[float, int, datetime, datetime]] = []
        for index, point in enumerate(curve.points):
            slot_start = max(point.start, ctx.now)
            slot_end = min(point.start + timedelta(hours=1), deadline)
            if slot_end <= slot_start:
                continue
            slots.append((point.total, index, slot_start, slot_end))

        # Sortowanie po cenie; przy remisie wybieramy godzine wczesniejsza.
        slots.sort(key=lambda item: (item[0], item[1]))

        max_kw = device.config.max_power_kw
        chosen: list[tuple[datetime, datetime, float]] = []
        accumulated = 0.0

        for _, _, slot_start, slot_end in slots:
            if accumulated >= minutes_needed:
                break
            minutes = int((slot_end - slot_start).total_seconds() // 60)
            if minutes <= 0:
                continue
            offset = int((slot_start - curve.start).total_seconds() // 60)
            power_kw = self._available_charge_kw(reserved, offset, minutes, device)
            if power_kw <= 0.0:
                continue
            _apply_to_reserved(reserved, [power_kw] * minutes, offset)
            chosen.append((slot_start, slot_end, power_kw))
            # Zapotrzebowanie jest wyrazone w minutach ladowania pelna moca.
            accumulated += minutes * power_kw / max_kw

        if accumulated < minutes_needed:
            # Limit mocy nie pozwolil zebrac dosc czasu - dobieramy pozostale godziny,
            # bo dotrzymanie terminu jest wazniejsze niz idealny rozklad obciazenia.
            selected = {(start, end) for start, end, _ in chosen}
            for _, _, slot_start, slot_end in slots:
                if accumulated >= minutes_needed:
                    break
                if (slot_start, slot_end) in selected:
                    continue
                minutes = int((slot_end - slot_start).total_seconds() // 60)
                if minutes <= 0:
                    continue
                chosen.append((slot_start, slot_end, max_kw))
                accumulated += minutes

        return chosen

    def _available_charge_kw(
        self,
        reserved: list[float],
        offset: int,
        minutes: int,
        device: InterruptibleCharger,
    ) -> float:
        """Moc ladowania mozliwa w calym oknie przy zachowaniu limitu przylacza.

        Ponizej minimalnej mocy ladowarki (6 A dla samochodu) ladowanie nie jest mozliwe,
        wiec takie okno nie wnosi nic do pokrycia zapotrzebowania.
        """
        window = reserved[max(0, offset) : max(0, offset + minutes)]
        peak_kw = max(window, default=0.0)
        power_kw = min(device.config.max_power_kw, self._table.limit_kw - peak_kw)
        if power_kw < max(device.config.min_power_kw, CHARGE_POWER_EPSILON_KW):
            return 0.0
        return power_kw

    # ------------------------------------------------------------------
    # 3. Bufory termiczne
    # ------------------------------------------------------------------
    def _price_regime(self, ctx: ControlContext) -> tuple[bool, bool]:
        """Zwraca pare ``(tanio, drogo)`` dla biezacej godziny.

        Sam fakt taniej godziny nie wystarcza - przegrzewanie ma sens tylko wtedy,
        gdy w zasiegu bezwladnosci budynku czeka godzina wyraznie drozsza. Analogicznie
        obnizanie nastawy ma sens tylko wtedy, gdy wkrotce bedzie taniej.
        """
        curve = ctx.prices
        current = curve.point_at(ctx.now).total
        cheap_threshold = curve.percentile(self.cheap_quantile)
        expensive_threshold = curve.percentile(self.expensive_quantile)

        window = curve.totals()[: max(1, self.lookahead_hours + 1)]
        upcoming_max = max(window)
        upcoming_min = min(window)

        cheap = current <= cheap_threshold and upcoming_max > current * 1.15
        expensive = current >= expensive_threshold and upcoming_min < current * 0.90
        return cheap, expensive

    def _thermal_commands(self, ctx: ControlContext) -> list[Command]:
        cheap, expensive = self._price_regime(ctx)
        building = ctx.world.scenario.building
        devices = ctx.world.scenario.devices
        # Poza sezonem grzewczym magazynowanie ciepla w budynku nie ma sensu: podniesiona
        # nastawa uruchomilaby pompe ciepla w chlodna noc, a nastepnego dnia to samo cieplo
        # musialaby usunac klimatyzacja. Analogicznie dla wychladzania poza sezonem chlodniczym.
        heating_season = ctx.outdoor_running_mean_c < devices.heat_pump.heating_limit_temp_c
        cooling_season = ctx.outdoor_running_mean_c > devices.air_conditioner.cooling_limit_temp_c
        commands: list[Command] = []

        for device in ctx.world.all_devices():
            if isinstance(device, HeatPumpDevice):
                in_use = self._recently_active(device.id, device.running_minutes)
                has_reserve = self._has_capacity_reserve(ctx, device)
                if cheap and heating_season and in_use and has_reserve:
                    target = building.preheat_setpoint_c
                elif expensive and heating_season and has_reserve:
                    target = building.setback_setpoint_c
                else:
                    target = building.base_setpoint_c
                command = self._setpoint_command(device.id, "setpoint_c", target)
                if command is not None:
                    commands.append(command)

            elif isinstance(device, DHWTankDevice):
                if cheap:
                    target = device.config.boost_temp_c
                elif expensive:
                    target = device.config.setback_temp_c
                else:
                    target = device.config.setpoint_c
                command = self._setpoint_command(device.id, "setpoint_c", target)
                if command is not None:
                    commands.append(command)

            elif isinstance(device, AirConditionerDevice):
                in_use = self._recently_active(device.id, device.running_minutes)
                if cheap and cooling_season and in_use:
                    target = building.precool_setpoint_c
                else:
                    target = building.cooling_setpoint_c
                command = self._setpoint_command(device.id, "cooling_setpoint_c", target)
                if command is not None:
                    commands.append(command)

        return commands

    def _has_capacity_reserve(self, ctx: ControlContext, device: HeatPumpDevice) -> bool:
        """Czy pompa ciepla ma zapas mocy na modulowanie nastawy.

        W mrozny dzien moc cieplna potrzebna do utrzymania nastawy podstawowej zbliza sie
        do mocy znamionowej urzadzenia. Obnizenie nastawy oznaczaloby wtedy wychlodzenie
        budynku, ktorego pompa nie zdolalaby odrobic, a podniesienie - prace przy pelnym
        obciazeniu bez efektu magazynowania. W obu wypadkach zysk kosztowy zostalby
        okupiony utrata komfortu, wiec strategia zostaje przy nastawie podstawowej.
        """
        forecast = ctx.forecast[: max(1, self.lookahead_hours)] or [ctx.weather]
        coldest = min(sample.temperature_c for sample in forecast)
        building = ctx.world.scenario.building
        required_kw = device.ua_kw_per_k * (building.base_setpoint_c - coldest)
        capacity_kw = device.config.max_thermal_at(coldest)
        return required_kw <= capacity_kw * CAPACITY_RESERVE_RATIO

    def _recently_active(self, device_id: str, running_minutes: float) -> bool:
        """Czy urzadzenie HVAC pracowalo w ostatnich godzinach.

        Magazynowanie energii w bezwladnosci budynku oplaca sie tylko wtedy, gdy
        zgromadzone cieplo albo chlod zostanie potem wykorzystane. Bez tego warunku
        planer w chlodna, tania noc sierpniowa dogrzewalby budynek "na zapas", choc
        ogrzewanie nie pracuje w tym sezonie w ogole - podnoszac zuzycie energii bez
        zadnego zysku.
        """
        previous = self._hvac_runtime.get(device_id)
        self._hvac_runtime[device_id] = running_minutes
        if previous is None:
            self._hvac_idle_hours[device_id] = 0
            return True

        if running_minutes > previous:
            self._hvac_idle_hours[device_id] = 0
        else:
            self._hvac_idle_hours[device_id] = self._hvac_idle_hours.get(device_id, 0) + 1
        return self._hvac_idle_hours[device_id] <= PRECONDITIONING_IDLE_LIMIT_HOURS

    def _setpoint_command(self, device_id: str, key: str, value: float) -> Command | None:
        previous = self._setpoints.get(device_id)
        if previous is not None and abs(previous - value) < SETPOINT_EPSILON:
            return None
        self._setpoints[device_id] = value
        return Command(device_id, Actions.SET_SETPOINT, {key: value})

    # ------------------------------------------------------------------
    # 4. Rolety - regula wspolna z scenariuszem bazowym
    # ------------------------------------------------------------------
    def _blinds_commands(self, ctx: ControlContext) -> list[Command]:
        commands, self._blinds_position = blinds_commands(ctx, self._blinds_position)
        return commands

    # ------------------------------------------------------------------
    # 5. Magazyn energii
    # ------------------------------------------------------------------
    def _battery_commands(self, ctx: ControlContext) -> list[Command]:
        """Plan magazynu na horyzont prognozy (``control/battery_plan.py``).

        Wykonywana jest tylko decyzja biezacej godziny - co godzine plan powstaje od
        nowa z aktualnym stanem naladowania, prognoza i rezerwacjami odbiornikow.
        """
        batteries = [
            device for device in ctx.world.all_devices() if isinstance(device, BatteryDevice)
        ]
        if not batteries:
            return []

        curve = ctx.prices
        net_load_kwh = self._net_load_forecast(ctx)
        export_price = ctx.tariff.feed_in_price() if ctx.world.scenario.grid.allow_export else 0.0
        first_hour_end = curve.start + timedelta(hours=1)
        first_hour_fraction = (first_hour_end - ctx.now).total_seconds() / 3600.0

        commands: list[Command] = []
        for device in batteries:
            plan = plan_battery(
                battery=BatteryModel(
                    capacity_kwh=device.config.capacity_kwh,
                    min_soc_kwh=device.min_soc_kwh,
                    max_charge_kw=device.config.max_charge_kw,
                    max_discharge_kw=device.config.max_discharge_kw,
                    efficiency_one_way=device.efficiency_one_way,
                ),
                soc_kwh=device.soc_kwh,
                net_load_kwh=net_load_kwh,
                import_prices=curve.totals(),
                export_price=export_price,
                grid_limit_kw=ctx.grid_limit_kw,
                first_hour_fraction=first_hour_fraction,
            )

            charge_windows: list[tuple[datetime, datetime]] = []
            discharge_windows: list[tuple[datetime, datetime]] = []
            for point, decision in zip(curve.points, plan.hours, strict=False):
                window = (point.start, point.start + timedelta(hours=1))
                if decision.grid_charge:
                    charge_windows.append(window)
                elif decision.discharge or decision.natural:
                    discharge_windows.append(window)

            payload: dict[str, object] = {
                "mode": BatteryMode.PRICE_ARBITRAGE.value,
                "charge_windows": merge_windows(charge_windows),
                "discharge_windows": merge_windows(discharge_windows),
            }
            current = plan.hours[0] if plan.hours else None
            if current is not None and not current.natural:
                payload["target_soc_kwh"] = current.soc_end_kwh
                payload["target_until"] = first_hour_end
            commands.append(Command(device.id, Actions.SET_BATTERY_MODE, payload))
        return commands

    def _net_load_forecast(self, ctx: ControlContext) -> list[float]:
        """Prognozowany bilans domu w kolejnych godzinach horyzontu (kWh/h).

        Pobor to tabela rezerwacji: prognoza odbiornikow nieprzesuwalnych oraz juz
        zaplanowane cykle AGD i ladowanie. Od niego odejmowana jest prognoza PV.
        """
        curve = ctx.prices
        reserved = self._table.snapshot(curve.start, len(curve) * MINUTES_IN_HOUR)
        elapsed = int((ctx.now - curve.start).total_seconds() // 60)
        generation = pv_forecast_kw(ctx.world.scenario.devices.pv, ctx.forecast)

        values: list[float] = []
        for hour in range(len(curve)):
            first = max(hour * MINUTES_IN_HOUR, elapsed)
            window = reserved[first : (hour + 1) * MINUTES_IN_HOUR]
            load_kw = sum(window) / len(window) if window else 0.0
            pv_kw = generation[hour] if hour < len(generation) else 0.0
            values.append(load_kw - pv_kw)
        return values


def _apply_to_reserved(reserved: list[float], profile: list[float], offset: int) -> None:
    """Dopisuje profil do lokalnej migawki rezerwacji, by kolejne urzadzenie je widzialo."""
    for index, power_kw in enumerate(profile):
        position = offset + index
        if 0 <= position < len(reserved):
            reserved[position] += power_kw
