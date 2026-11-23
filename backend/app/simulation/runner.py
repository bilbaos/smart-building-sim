"""Petla symulacji w dwoch trybach: wsadowym i na zywo.

Jeden krok symulacji przebiega zawsze w tej samej kolejnosci:

1. probkowanie srodowiska (pogoda, obecnosc domownikow),
2. doreczenie zgloszen uzytkownika zaplanowanych na te minute,
3. odpytanie strategii sterowania i wykonanie zwroconych komend,
4. krokowanie urzadzen (najpierw odbiorniki, potem magazyn energii, ktory
   potrzebuje znac bilans mocy),
5. calkowanie modelu termicznego budynku strumieniami zebranymi na magistrali,
6. rozliczenie energii i kosztu wg taryfy.

Ustalona kolejnosc oraz jedno ziarno generatora losowego sprawiaja, ze przebieg
jest w pelni powtarzalny - warunek konieczny, by porownanie scenariusza bazowego
i zoptymalizowanego bylo uczciwe.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from enum import StrEnum
from inspect import isawaitable
from random import Random

from pydantic import BaseModel, Field, computed_field

from app.control.strategy import ControlContext, ControlStrategy
from app.metrics.comfort import ComfortAccumulator, ComfortMetrics
from app.simulation.clock import SimClock
from app.simulation.devices.base import Actions, Command, DeviceContext, DeviceSnapshot
from app.simulation.environment.events import ApplianceRequest, ChargeRequest, RequestPlan
from app.simulation.environment.occupancy import OccupancyModel
from app.simulation.environment.weather import WeatherSample, WeatherSeries
from app.simulation.protocols import ApplianceRequestReceiver, ChargeRequestReceiver
from app.simulation.world import WorldState
from app.tariff.models import PriceCurve, Zone
from app.tariff.provider import TariffProvider
from app.tariff.registry import DEFAULT_TARIFF_ID

TickCallback = Callable[["TickSample"], Awaitable[None] | None]

#: Stala czasowa sredniej biezacej temperatury zewnetrznej (jedna doba).
RUNNING_MEAN_TIME_CONSTANT_MINUTES = 1440.0


class SimulationMode(StrEnum):
    BATCH = "batch"
    LIVE = "live"


class SimulationConfig(BaseModel):
    """Parametry pojedynczego przebiegu."""

    scenario_id: str
    tariff_id: str = DEFAULT_TARIFF_ID
    strategy: str
    start: datetime
    days: float = 7.0
    seed: int = 0
    mode: SimulationMode = SimulationMode.BATCH
    step_minutes: int = 1
    #: Ile minut symulacji przypada na jedna sekunde czasu rzeczywistego (tryb live).
    speed_minutes_per_second: float = 60.0
    #: Horyzont planowania przekazywany strategii.
    horizon_hours: int = 36
    #: Co ile minut symulacji zapisywac probke szeregu czasowego.
    timeseries_resolution_minutes: int = 15
    #: Co ile krokow wywolywac callback telemetrii w trybie live.
    broadcast_every_ticks: int = 5
    label: str = ""
    #: Pasmo komfortu, w ktorym liczono przebieg (zapis do raportu; budynek bierze je ze
    #: scenariusza).
    comfort_min_c: float | None = None
    comfort_max_c: float | None = None

    @property
    def end(self) -> datetime:
        return self.start + timedelta(days=self.days)

    @property
    def duration(self) -> timedelta:
        return timedelta(days=self.days)


class TickSample(BaseModel):
    """Migawka jednego kroku symulacji."""

    timestamp: datetime
    load_kw: float
    generation_kw: float
    storage_kw: float
    grid_import_kw: float
    grid_export_kw: float
    price_energy: float
    price_distribution: float
    price_total: float
    zone: Zone
    step_cost_pln: float
    cumulative_cost_pln: float
    cumulative_import_kwh: float
    cumulative_export_kwh: float
    indoor_temp_c: float
    outdoor_temp_c: float
    dhw_temp_c: float
    irradiance_w_m2: float
    occupants_home: int
    device_power_kw: dict[str, float] = Field(default_factory=dict)


class RunTotals(BaseModel):
    """Zbiorcze liczniki energii i kosztu przebiegu."""

    import_kwh: float = 0.0
    export_kwh: float = 0.0
    consumption_kwh: float = 0.0
    generation_kwh: float = 0.0
    energy_cost_pln: float = 0.0
    distribution_cost_pln: float = 0.0
    fixed_cost_pln: float = 0.0
    export_revenue_pln: float = 0.0
    peak_grid_import_kw: float = 0.0
    grid_limit_exceedance_steps: int = 0
    #: Energia odebrana odbiornikom przerywalnym przez uklad zarzadzania moca przylacza.
    curtailed_energy_kwh: float = 0.0
    load_management_steps: int = 0
    co2_kg: float = 0.0
    import_kwh_by_zone: dict[Zone, float] = Field(default_factory=dict)

    @computed_field
    @property
    def variable_cost_pln(self) -> float:
        return round(self.energy_cost_pln + self.distribution_cost_pln, 6)

    @computed_field
    @property
    def total_cost_pln(self) -> float:
        return round(
            self.energy_cost_pln
            + self.distribution_cost_pln
            + self.fixed_cost_pln
            - self.export_revenue_pln,
            6,
        )

    @computed_field
    @property
    def weighted_average_price_pln_per_kwh(self) -> float:
        """Cena srednioważona (energia + dystrybucja) - metryka rozliczeniowa TAURON."""
        if self.import_kwh <= 0.0:
            return 0.0
        return round((self.energy_cost_pln + self.distribution_cost_pln) / self.import_kwh, 6)

    @computed_field
    @property
    def weighted_average_energy_price_pln_per_kwh(self) -> float:
        if self.import_kwh <= 0.0:
            return 0.0
        return round(self.energy_cost_pln / self.import_kwh, 6)

    def zone_share(self, zone: Zone) -> float:
        if self.import_kwh <= 0.0:
            return 0.0
        return self.import_kwh_by_zone.get(zone, 0.0) / self.import_kwh


class SimulationResult(BaseModel):
    """Wynik przebiegu w postaci gotowej do zapisu i serializacji."""

    run_id: str
    config: SimulationConfig
    totals: RunTotals
    comfort: ComfortMetrics = Field(default_factory=ComfortMetrics)
    samples: list[TickSample] = Field(default_factory=list)
    device_energy_kwh: dict[str, float] = Field(default_factory=dict)
    final_snapshots: list[DeviceSnapshot] = Field(default_factory=list)
    weather_source: str = "synthetic"
    #: Zrodlo prognozy planera: ``open-meteo`` (prognozy archiwalne) albo ``perfect``.
    forecast_source: str = "perfect"
    dispatched_appliance_requests: int = 0
    dispatched_charge_requests: int = 0


class SimulationRunner:
    """Wykonuje przebieg symulacji na wstrzyknietych komponentach.

    Runner celowo nie buduje samodzielnie swiata ani strategii - dostaje je
    gotowe. Dzieki temu scenariusz bazowy i zoptymalizowany moga wspoldzielic
    identyczne wejscia (pogode, obecnosc, zgloszenia), a roznic sie wylacznie
    strategia sterowania.
    """

    def __init__(
        self,
        *,
        config: SimulationConfig,
        world: WorldState,
        tariff: TariffProvider,
        weather: WeatherSeries,
        occupancy: OccupancyModel,
        requests: RequestPlan,
        strategy: ControlStrategy | None = None,
        run_id: str | None = None,
    ) -> None:
        self.config = config
        self.world = world
        self.tariff = tariff
        self.weather = weather
        self.occupancy = occupancy
        self.requests = requests
        self.strategy = strategy
        self.run_id = run_id or uuid.uuid4().hex

        self.clock = SimClock(config.start, config.end, config.step_minutes)
        self.rng = Random(config.seed)
        self.totals = RunTotals()
        self.comfort = ComfortAccumulator(world.scenario.building)

        self._samples: list[TickSample] = []
        self._prices: PriceCurve | None = None
        self._forecast: list[WeatherSample] = []
        self._outdoor_running_mean_c: float | None = None
        self._planning_anchor: datetime | None = None
        self._dispatched_appliances = 0
        self._dispatched_charges = 0
        self._stop_requested = False
        #: Polecenia mieszkanca przychodza z innego watku niz petla symulacji, dlatego
        #: czekaja w kolejce na poczatek kroku zamiast zmieniac urzadzenie w trakcie kroku.
        self._manual_commands: deque[Command] = deque()
        #: Pary (urzadzenie, akcja) przejete przez mieszkanca - strategia ich nie nadpisuje.
        self._manual_actions: set[tuple[str, str]] = set()

        self.reset()

    # ------------------------------------------------------------------
    # Przygotowanie
    # ------------------------------------------------------------------
    def reset(self) -> None:
        self.clock.reset()
        self.world.reset()
        self.rng = Random(self.config.seed)
        self.totals = RunTotals()
        self.comfort.reset()
        self._samples = []
        self._prices = None
        self._forecast = []
        self._outdoor_running_mean_c = None
        self._planning_anchor = None
        self._dispatched_appliances = 0
        self._dispatched_charges = 0
        self._stop_requested = False
        self._manual_commands.clear()
        self._manual_actions.clear()
        if self.strategy is not None:
            self.strategy.reset(self.world)

    def request_stop(self) -> None:
        """Prosi petle live o zakonczenie po biezacym kroku."""
        self._stop_requested = True

    def submit_command(self, command: Command) -> None:
        """Przyjmuje reczne polecenie; zostanie wykonane na poczatku najblizszego kroku."""
        self._manual_commands.append(command)

    @property
    def stop_requested(self) -> bool:
        return self._stop_requested

    @property
    def samples(self) -> list[TickSample]:
        """Zebrane dotad probki szeregu czasowego (rowniez w trakcie przebiegu live)."""
        return list(self._samples)

    @property
    def sample_every_steps(self) -> int:
        return max(1, self.config.timeseries_resolution_minutes // self.config.step_minutes)

    # ------------------------------------------------------------------
    # Pojedynczy krok
    # ------------------------------------------------------------------
    def _refresh_planning_inputs(self, now: datetime) -> None:
        """Krzywa cen i prognoza sa przeliczane raz na godzine (rolling horizon)."""
        anchor = now.replace(minute=0, second=0, microsecond=0)
        if self._planning_anchor == anchor and self._prices is not None:
            return
        self._planning_anchor = anchor
        self._prices = self.tariff.curve(anchor, self.config.horizon_hours)
        self._forecast = self.weather.forecast(anchor, self.config.horizon_hours)

    def _update_outdoor_running_mean(self, outdoor_temp_c: float) -> float:
        """Srednia biezaca temperatury zewnetrznej ze stala czasowa doby.

        Sluzy do rozpoznania sezonu (granica grzania i chlodzenia) oraz do wyznaczenia
        gornej granicy pasma komfortu w modelu adaptacyjnym. Pierwsza wartosc bierze sie
        ze sredniej z prognozy na najblizsza dobe, dzieki czemu przebieg nie zaczyna sie
        od przypadkowej temperatury chwilowej.
        """
        if self._outdoor_running_mean_c is None:
            horizon = self._forecast[:24] or [
                WeatherSample(
                    timestamp=self.config.start,
                    temperature_c=outdoor_temp_c,
                    cloud_cover=0.0,
                    ghi_w_m2=0.0,
                    dni_w_m2=0.0,
                    dhi_w_m2=0.0,
                    sun_elevation_deg=0.0,
                    sun_azimuth_deg=0.0,
                )
            ]
            self._outdoor_running_mean_c = sum(sample.temperature_c for sample in horizon) / len(
                horizon
            )
            return self._outdoor_running_mean_c

        alpha = min(1.0, self.config.step_minutes / RUNNING_MEAN_TIME_CONSTANT_MINUTES)
        self._outdoor_running_mean_c += alpha * (outdoor_temp_c - self._outdoor_running_mean_c)
        return self._outdoor_running_mean_c

    def _dispatch_requests(self, now: datetime) -> None:
        for request in self.requests.appliances_at(now):
            self._deliver_appliance_request(request)
        for charge in self.requests.charges_at(now):
            self._deliver_charge_request(charge)

    def _deliver_appliance_request(self, request: ApplianceRequest) -> None:
        if not self.world.has(request.device_id):
            return
        device = self.world.device(request.device_id)
        if isinstance(device, ApplianceRequestReceiver):
            device.request_cycle(request)
            self._dispatched_appliances += 1

    def _deliver_charge_request(self, request: ChargeRequest) -> None:
        if not self.world.has(request.device_id):
            return
        device = self.world.device(request.device_id)
        if isinstance(device, ChargeRequestReceiver):
            device.request_charge(request)
            self._dispatched_charges += 1

    def _apply_strategy(self, ctx: ControlContext) -> None:
        if self.strategy is None:
            return
        for command in self.strategy.on_tick(ctx):
            if (command.device_id, command.action) in self._manual_actions:
                continue
            if self.world.has(command.device_id):
                self.world.device(command.device_id).apply(command)

    def _apply_manual_commands(self) -> None:
        """Wykonuje polecenia mieszkanca po strategii, wiec w tym kroku to one rozstrzygaja."""
        while self._manual_commands:
            command = self._manual_commands.popleft()
            if not self.world.has(command.device_id):
                continue
            # Start i zatrzymanie urzadzenie obsluguje samo (blokada reczna); nastawy,
            # pozycje rolet i tryb magazynu po recznej zmianie przestaja nalezec do strategii.
            if command.action not in (Actions.START, Actions.CANCEL):
                self._manual_actions.add((command.device_id, command.action))
            self.world.device(command.device_id).apply(command)

    def _manage_load(
        self,
        *,
        surplus_kw: float,
        ctx: DeviceContext,
        device_power: dict[str, float],
    ) -> float:
        """Ogranicza odbiorniki przerywalne do mocy umownej przylacza.

        Odpowiada ukladowi dynamicznego zarzadzania moca (DLM), ktory w rzeczywistej
        instalacji chroni zabezpieczenie glowne niezaleznie od tego, czy dom ma system
        optymalizacji. Dlatego mechanizm dziala w obu porownywanych scenariuszach.
        Zwraca sumaryczna moc odebrana odbiornikom.
        """
        if surplus_kw <= 1e-9:
            return 0.0

        candidates = [
            device for device in self.world.curtailable_devices() if device.last_power_kw > 0.0
        ]
        # Najpierw odbiorniki o najwyzszym priorytecie zbednosci, potem najwieksza moc.
        candidates.sort(key=lambda device: (device.curtailment_rank(), -device.last_power_kw))

        remaining = surplus_kw
        shed_total = 0.0
        for device in candidates:
            if remaining <= 1e-9:
                break
            before = device.last_power_kw
            after = device.curtail(max(0.0, before - remaining), ctx)
            shed = before - after
            if shed <= 1e-9:
                continue
            device_power[device.id] = round(after, 4)
            remaining -= shed
            shed_total += shed
        return shed_total

    def step_once(self) -> TickSample:
        """Wykonuje jeden krok symulacji i zwraca jego migawke."""
        now = self.clock.current
        step_hours = self.clock.step_hours

        weather = self.weather.sample(now)
        occupancy = self.occupancy.sample(now)

        self._dispatch_requests(now)
        self._refresh_planning_inputs(now)
        assert self._prices is not None  # ustawione przez _refresh_planning_inputs
        outdoor_mean = self._update_outdoor_running_mean(weather.temperature_c)

        control_ctx = ControlContext(
            now=now,
            step_minutes=self.config.step_minutes,
            world=self.world,
            tariff=self.tariff,
            prices=self._prices,
            forecast=self._forecast,
            weather=weather,
            occupancy=occupancy,
            grid_limit_kw=self.world.grid_limit_kw,
            outdoor_running_mean_c=outdoor_mean,
        )
        self._apply_strategy(control_ctx)
        self._apply_manual_commands()

        self.world.bus.reset()
        device_ctx = DeviceContext(
            now=now,
            step_minutes=self.config.step_minutes,
            weather=weather,
            occupancy=occupancy,
            indoor_temp_c=self.world.indoor_temp_c,
            dhw_temp_c=self.world.dhw_temp_c,
            bus=self.world.bus,
            rng=self.rng,
            outdoor_running_mean_c=outdoor_mean,
            grid_limit_kw=self.world.grid_limit_kw,
        )

        device_power: dict[str, float] = {}
        load_kw = 0.0
        generation_kw = 0.0
        for device in self.world.primary_devices():
            power = device.step(device_ctx)
            device_power[device.id] = round(power, 4)
            if power >= 0.0:
                load_kw += power
            else:
                generation_kw += -power

        # Ochrona przylacza: nadwyzke mocy odbiera sie odbiornikom przerywalnym,
        # zanim zadziala zabezpieczenie glowne instalacji.
        shed_kw = self._manage_load(
            surplus_kw=load_kw - generation_kw - self.world.grid_limit_kw,
            ctx=device_ctx,
            device_power=device_power,
        )
        if shed_kw > 0.0:
            load_kw -= shed_kw
            self.totals.curtailed_energy_kwh += shed_kw * step_hours
            self.totals.load_management_steps += 1

        # Druga faza: magazyn energii reaguje na bilans pozostalych urzadzen.
        device_ctx.net_load_kw = load_kw - generation_kw
        storage_kw = 0.0
        for device in self.world.deferred_devices():
            power = device.step(device_ctx)
            device_power[device.id] = round(power, 4)
            storage_kw += power

        net_kw = load_kw - generation_kw + storage_kw
        grid_import_kw = max(0.0, net_kw)
        grid_export_kw = max(0.0, -net_kw) if self.world.scenario.grid.allow_export else 0.0

        indoor_temp = self.world.building.step(
            outdoor_temp_c=weather.temperature_c,
            hvac_thermal_kw=self.world.bus.hvac_thermal_kw,
            solar_gain_kw=self.world.bus.solar_gain_kw,
            internal_gain_kw=self.world.bus.internal_gain_kw,
            hours=step_hours,
        )
        self.comfort.update(
            indoor_temp_c=indoor_temp,
            outdoor_running_mean_c=outdoor_mean,
            minutes=self.config.step_minutes,
        )

        price = self.tariff.price_at(now)
        import_kwh = grid_import_kw * step_hours
        export_kwh = grid_export_kw * step_hours
        energy_cost = import_kwh * price.energy
        distribution_cost = import_kwh * price.distribution
        export_revenue = export_kwh * self.tariff.feed_in_price()
        step_cost = energy_cost + distribution_cost - export_revenue

        totals = self.totals
        totals.import_kwh += import_kwh
        totals.export_kwh += export_kwh
        totals.consumption_kwh += load_kw * step_hours
        totals.generation_kwh += generation_kw * step_hours
        totals.energy_cost_pln += energy_cost
        totals.distribution_cost_pln += distribution_cost
        totals.export_revenue_pln += export_revenue
        totals.co2_kg += import_kwh * self.tariff.co2_intensity()
        totals.import_kwh_by_zone[price.zone] = (
            totals.import_kwh_by_zone.get(price.zone, 0.0) + import_kwh
        )
        totals.peak_grid_import_kw = max(totals.peak_grid_import_kw, grid_import_kw)
        if grid_import_kw > self.world.grid_limit_kw:
            totals.grid_limit_exceedance_steps += 1

        sample = TickSample(
            timestamp=now,
            load_kw=round(load_kw, 4),
            generation_kw=round(generation_kw, 4),
            storage_kw=round(storage_kw, 4),
            grid_import_kw=round(grid_import_kw, 4),
            grid_export_kw=round(grid_export_kw, 4),
            price_energy=price.energy,
            price_distribution=price.distribution,
            price_total=price.total,
            zone=price.zone,
            step_cost_pln=round(step_cost, 6),
            cumulative_cost_pln=round(totals.variable_cost_pln - totals.export_revenue_pln, 6),
            cumulative_import_kwh=round(totals.import_kwh, 5),
            cumulative_export_kwh=round(totals.export_kwh, 5),
            indoor_temp_c=round(indoor_temp, 3),
            outdoor_temp_c=round(weather.temperature_c, 2),
            dhw_temp_c=round(self.world.dhw_temp_c, 2),
            irradiance_w_m2=round(weather.ghi_w_m2, 1),
            occupants_home=occupancy.occupants_home,
            device_power_kw=device_power,
        )

        self.clock.tick()
        return sample

    # ------------------------------------------------------------------
    # Petle
    # ------------------------------------------------------------------
    def _should_store(self, index: int) -> bool:
        return index % self.sample_every_steps == 0

    def _finalize(self) -> SimulationResult:
        self.totals.fixed_cost_pln = self.tariff.fixed_fee_for_period(
            self.config.start, self.config.end
        )
        return SimulationResult(
            run_id=self.run_id,
            config=self.config,
            totals=self.totals,
            comfort=self.comfort.finalize(self.world),
            samples=self._samples,
            device_energy_kwh=self.world.device_energy_kwh(),
            final_snapshots=self.world.snapshots(),
            weather_source=self.weather.source,
            forecast_source=self.weather.forecast_source,
            dispatched_appliance_requests=self._dispatched_appliances,
            dispatched_charge_requests=self._dispatched_charges,
        )

    def run_batch(self) -> SimulationResult:
        """Przelicza caly okres bez opoznien - uzywane do raportow porownawczych."""
        index = 0
        last_sample: TickSample | None = None
        while not self.clock.finished and not self._stop_requested:
            sample = self.step_once()
            last_sample = sample
            if self._should_store(index):
                self._samples.append(sample)
            index += 1
        if last_sample is not None and (not self._samples or self._samples[-1] is not last_sample):
            self._samples.append(last_sample)
        return self._finalize()

    async def run_live(self, on_tick: TickCallback | None = None) -> SimulationResult:
        """Przelicza okres w tempie zadanym przez ``speed_minutes_per_second``.

        Tempo jest odczytywane w kazdym kroku, wiec ``set_speed`` dziala na trwajacy przebieg.
        """
        index = 0
        last_sample: TickSample | None = None
        broadcast_every = max(1, self.config.broadcast_every_ticks)

        while not self.clock.finished and not self._stop_requested:
            sample = self.step_once()
            last_sample = sample
            if self._should_store(index):
                self._samples.append(sample)
            if on_tick is not None and (index % broadcast_every == 0 or self.clock.finished):
                result = on_tick(sample)
                if isawaitable(result):
                    await result
            index += 1
            delay = self.config.step_minutes / max(self.config.speed_minutes_per_second, 1e-6)
            if delay > 0.0:
                await asyncio.sleep(delay)

        if last_sample is not None and (not self._samples or self._samples[-1] is not last_sample):
            self._samples.append(last_sample)
        return self._finalize()
