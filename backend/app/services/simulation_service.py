"""Orkiestracja przebiegow symulacji.

Najwazniejsza odpowiedzialnoscia tego modulu jest zapewnienie uczciwosci
porownania: szereg pogodowy, profil obecnosci domownikow i plan zgloszen sa
budowane **raz** i wstrzykiwane do obu przebiegow. Jedyna roznica miedzy
scenariuszem bazowym a zoptymalizowanym pozostaje strategia sterowania.
"""

from __future__ import annotations

import asyncio
import math
import time as clock
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from inspect import isawaitable
from typing import Any

from pydantic import BaseModel, Field, model_validator

from app.auth import policy
from app.auth.principal import Principal
from app.control.registry import BASELINE, OPTIMIZED, build_strategy
from app.core.config import Settings, get_settings
from app.metrics.comparison import ComparisonReport, build_comparison
from app.metrics.report import RunReport, build_report
from app.services.catalog_service import CatalogService
from app.services.records import RunPayload
from app.services.tariff_service import TariffService
from app.services.workspace import DatabaseWorkspace, Workspace
from app.simulation.devices.base import Command
from app.simulation.environment.events import RequestPlan, generate_request_plan
from app.simulation.environment.occupancy import OccupancyModel
from app.simulation.environment.weather import WeatherSeries, load_weather_series
from app.simulation.factory import build_world
from app.simulation.runner import (
    SimulationConfig,
    SimulationMode,
    SimulationResult,
    SimulationRunner,
    TickSample,
)
from app.simulation.scenario import ScenarioConfig
from app.tariff.provider import TariffProvider
from app.tariff.registry import DEFAULT_TARIFF_ID, TariffRegistry

TickListener = Callable[[str, TickSample], Awaitable[None] | None]


class ScenarioNotFoundError(KeyError):
    """Zgloszany, gdy zadany scenariusz nie istnieje."""


class LiveRunNotFoundError(KeyError):
    """Zgloszany, gdy zadany przebieg na zywo nie istnieje."""


class LiveStatus(StrEnum):
    RUNNING = "running"
    PAUSED = "paused"
    FINISHED = "finished"
    STOPPED = "stopped"
    ERROR = "error"


#: Zakres temperatur, ktory mozna podac jako pasmo komfortu przebiegu.
COMFORT_LIMIT_MIN_C = 16.0
COMFORT_LIMIT_MAX_C = 28.0
#: Najwezsze pasmo: miesci histereze pompy ciepla i zostawia strategii miejsce na
#: przesuniecie nastawy.
COMFORT_MIN_WIDTH_K = 2.0


class ComfortBandOverride(BaseModel):
    """Pasmo komfortu wybrane przed przebiegiem; brak wartosci - pasmo budynku."""

    comfort_min_c: float | None = Field(
        default=None, ge=COMFORT_LIMIT_MIN_C, le=COMFORT_LIMIT_MAX_C
    )
    comfort_max_c: float | None = Field(
        default=None, ge=COMFORT_LIMIT_MIN_C, le=COMFORT_LIMIT_MAX_C
    )

    @model_validator(mode="after")
    def _validate_band(self) -> ComfortBandOverride:
        if (self.comfort_min_c is None) != (self.comfort_max_c is None):
            raise ValueError("Pasmo komfortu wymaga obu granic: dolnej i gornej")
        if (
            self.comfort_min_c is not None
            and self.comfort_max_c is not None
            and self.comfort_max_c - self.comfort_min_c < COMFORT_MIN_WIDTH_K
        ):
            raise ValueError(
                f"Pasmo komfortu musi miec co najmniej {COMFORT_MIN_WIDTH_K:g} K szerokosci"
            )
        return self


class SimulationRequest(ComfortBandOverride):
    """Parametry uruchomienia pojedynczego przebiegu."""

    scenario_id: str = "default"
    tariff_id: str = DEFAULT_TARIFF_ID
    strategy: str = OPTIMIZED
    start: datetime | None = None
    days: float = Field(default=7.0, gt=0.0, le=366.0)
    seed: int = 0
    mode: SimulationMode = SimulationMode.BATCH
    step_minutes: int = Field(default=1, ge=1, le=60)
    speed_minutes_per_second: float = Field(default=60.0, gt=0.0, le=3600.0)
    horizon_hours: int = Field(default=36, ge=6, le=168)
    timeseries_resolution_minutes: int = Field(default=15, ge=1, le=120)
    label: str = ""
    allow_network: bool | None = None


class ComparisonRequest(ComfortBandOverride):
    """Parametry pary przebiegow: bez optymalizacji i z optymalizacja.

    Oba przebiegi rozlicza ta sama taryfa; porownanie taryf to kilka par na tych
    samych danych wejsciowych (ten sam budynek, okres i ziarno).
    """

    scenario_id: str = "default"
    tariff_id: str = DEFAULT_TARIFF_ID
    start: datetime | None = None
    days: float = Field(default=7.0, gt=0.0, le=366.0)
    seed: int = 0
    step_minutes: int = Field(default=1, ge=1, le=60)
    horizon_hours: int = Field(default=36, ge=6, le=168)
    timeseries_resolution_minutes: int = Field(default=15, ge=1, le=120)
    baseline_strategy: str = BASELINE
    optimized_strategy: str = OPTIMIZED
    allow_network: bool | None = None


@dataclass
class SharedInputs:
    """Dane wejsciowe wspolne dla obu porownywanych przebiegow."""

    weather: WeatherSeries
    occupancy: OccupancyModel
    requests: RequestPlan


@dataclass
class LiveRun:
    """Stan przebiegu uruchomionego w trybie na zywo."""

    run_id: str
    runner: SimulationRunner
    request: SimulationRequest
    #: Gdzie zapisac wynik i kto moze ogladac oraz sterowac przebiegiem.
    workspace: Workspace
    scenario: ScenarioConfig
    tariff: TariffProvider
    status: LiveStatus = LiveStatus.RUNNING
    task: asyncio.Task[None] | None = None
    last_sample: TickSample | None = None
    report: RunReport | None = None
    error: str | None = None
    listeners: list[TickListener] = field(default_factory=list)
    started: float = field(default_factory=clock.perf_counter)

    @property
    def owner_key(self) -> str:
        return self.workspace.owner_key

    def progress(self) -> float:
        return round(self.runner.clock.progress, 4)


class SimulationService:
    """Buduje, uruchamia i zapisuje przebiegi symulacji."""

    def __init__(
        self,
        settings: Settings | None = None,
        tariffs: TariffRegistry | None = None,
        catalog: CatalogService | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        # Domyslnie cenniki z bazy (najnowsze wersje); rejestr z plikow tez jest poprawny.
        self.tariffs = tariffs or TariffService().registry
        # Scenariusze to konfiguracje domyslne i wlasne wywolujacego.
        self.catalog = catalog or CatalogService()
        #: Przestrzen skryptow CLI i testow: konfiguracje domyslne, przebiegi systemowe.
        self.system_workspace: Workspace = DatabaseWorkspace()
        self._live: dict[str, LiveRun] = {}

    def _workspace(self, workspace: Workspace | None) -> Workspace:
        return workspace if workspace is not None else self.system_workspace

    # ------------------------------------------------------------------
    # Scenariusze
    # ------------------------------------------------------------------
    def scenarios(self, workspace: Workspace | None = None) -> list[ScenarioConfig]:
        scenarios = self.catalog.scenarios(self._workspace(workspace))
        return [scenarios[key] for key in sorted(scenarios)]

    def is_custom(self, scenario_id: str, workspace: Workspace | None = None) -> bool:
        return self.catalog.is_custom(self._workspace(workspace), scenario_id)

    def scenario(self, scenario_id: str, workspace: Workspace | None = None) -> ScenarioConfig:
        scenario = self.catalog.scenario(self._workspace(workspace), scenario_id)
        if scenario is None:
            # Ten sam komunikat dla nieistniejacego i cudzego budynku.
            raise ScenarioNotFoundError(f"Nie znaleziono scenariusza {scenario_id!r}")
        return scenario

    def scenario_for(
        self,
        request: ComfortBandOverride,
        scenario_id: str,
        workspace: Workspace | None = None,
    ) -> ScenarioConfig:
        """Scenariusz z pasmem komfortu wybranym w zadaniu (jesli podano)."""
        scenario = self.scenario(scenario_id, workspace)
        if request.comfort_min_c is None or request.comfort_max_c is None:
            return scenario
        building = scenario.building.with_comfort_band(request.comfort_min_c, request.comfort_max_c)
        return scenario.model_copy(update={"building": building})

    # ------------------------------------------------------------------
    # Przygotowanie przebiegu
    # ------------------------------------------------------------------
    def default_start(self, days: float) -> datetime:
        """Domyslnie symulujemy zamkniete okno w przeszlosci.

        Dzieki temu Open-Meteo moze zwrocic dane archiwalne (pomiarowe), a nie
        prognoze, co czyni wyniki powtarzalnymi i lepiej udokumentowanymi.
        """
        midnight = datetime.combine(date.today(), time.min)
        return midnight - timedelta(days=math.ceil(days))

    def build_shared_inputs(
        self,
        scenario: ScenarioConfig,
        start: datetime,
        end: datetime,
        seed: int,
        allow_network: bool | None = None,
        horizon_hours: int = 0,
    ) -> SharedInputs:
        # Planer patrzy na ``horizon_hours`` do przodu takze w ostatnich godzinach
        # przebiegu, wiec pogoda i prognoza musza siegac dalej niz koniec symulacji.
        weather = load_weather_series(
            latitude=scenario.location.latitude,
            longitude=scenario.location.longitude,
            timezone=scenario.location.timezone,
            start=start,
            end=end + timedelta(hours=horizon_hours),
            seed=seed,
            allow_network=(self.settings.allow_network if allow_network is None else allow_network),
            cache_dir=self.settings.cache_dir,
            timeout_s=self.settings.weather_request_timeout_s,
            forecast_hours=horizon_hours,
        )
        return SharedInputs(
            weather=weather,
            occupancy=OccupancyModel(scenario.household, seed=seed),
            requests=generate_request_plan(scenario, start, end, seed=seed),
        )

    def build_runner(
        self,
        *,
        scenario: ScenarioConfig,
        config: SimulationConfig,
        shared: SharedInputs,
        run_id: str | None = None,
        tariff: TariffProvider | None = None,
    ) -> SimulationRunner:
        return SimulationRunner(
            config=config,
            world=build_world(scenario),
            tariff=tariff or self.tariffs.get(config.tariff_id),
            weather=shared.weather,
            occupancy=shared.occupancy,
            requests=shared.requests,
            strategy=build_strategy(config.strategy),
            run_id=run_id,
        )

    def _config_from_request(
        self,
        request: SimulationRequest,
        scenario: ScenarioConfig,
        start: datetime,
        strategy: str | None = None,
    ) -> SimulationConfig:
        # Nieznana taryfa ma zatrzymac zadanie przed pobraniem pogody i symulacja.
        self.tariffs.get(request.tariff_id)
        return SimulationConfig(
            scenario_id=request.scenario_id,
            tariff_id=request.tariff_id,
            strategy=strategy or request.strategy,
            start=start,
            days=request.days,
            seed=request.seed,
            mode=request.mode,
            step_minutes=request.step_minutes,
            speed_minutes_per_second=request.speed_minutes_per_second,
            horizon_hours=request.horizon_hours,
            timeseries_resolution_minutes=request.timeseries_resolution_minutes,
            broadcast_every_ticks=self.settings.live_broadcast_every_ticks,
            label=request.label,
            comfort_min_c=scenario.building.comfort_min_c,
            comfort_max_c=scenario.building.comfort_max_c,
        )

    # ------------------------------------------------------------------
    # Tryb wsadowy
    # ------------------------------------------------------------------
    def run_batch(
        self, request: SimulationRequest, workspace: Workspace | None = None
    ) -> tuple[RunReport, SimulationResult]:
        """Przelicza caly okres i zapisuje wynik w przestrzeni wywolujacego."""
        workspace = self._workspace(workspace)
        scenario = self.scenario_for(request, request.scenario_id, workspace)
        start = request.start or self.default_start(request.days)
        config = self._config_from_request(request, scenario, start)
        # Tryb wsadowy niezaleznie od zadania - petla live ma osobne wejscie.
        config.mode = SimulationMode.BATCH
        # Jeden dostawca cen na caly przebieg - nowa wersja cennika nie zmieni go w trakcie.
        tariff = self.tariffs.get(config.tariff_id)

        started = clock.perf_counter()
        shared = self.build_shared_inputs(
            scenario,
            config.start,
            config.end,
            config.seed,
            request.allow_network,
            horizon_hours=config.horizon_hours,
        )
        runner = self.build_runner(scenario=scenario, config=config, shared=shared, tariff=tariff)
        result = runner.run_batch()
        report = build_report(result, tariff, label=request.label)
        self._persist(
            workspace,
            report,
            result,
            scenario=scenario,
            parameters=self._parameters(request, start),
            tariff=tariff,
            duration_ms=(clock.perf_counter() - started) * 1000.0,
        )
        return report, result

    def compare(
        self, request: ComparisonRequest, workspace: Workspace | None = None
    ) -> ComparisonReport:
        """Uruchamia pare przebiegow na wspolnych danych wejsciowych."""
        workspace = self._workspace(workspace)
        scenario = self.scenario_for(request, request.scenario_id, workspace)
        start = request.start or self.default_start(request.days)

        base_request = SimulationRequest(
            scenario_id=request.scenario_id,
            tariff_id=request.tariff_id,
            start=start,
            days=request.days,
            seed=request.seed,
            step_minutes=request.step_minutes,
            horizon_hours=request.horizon_hours,
            timeseries_resolution_minutes=request.timeseries_resolution_minutes,
            allow_network=request.allow_network,
        )

        baseline_config = self._config_from_request(
            base_request, scenario, start, strategy=request.baseline_strategy
        )
        optimized_config = self._config_from_request(
            base_request, scenario, start, strategy=request.optimized_strategy
        )
        baseline_config.label = "Bez optymalizacji"
        optimized_config.label = "Z optymalizacja"

        # Jedno zrodlo danych wejsciowych dla obu przebiegow - warunek uczciwosci.
        shared_started = clock.perf_counter()
        shared = self.build_shared_inputs(
            scenario,
            baseline_config.start,
            baseline_config.end,
            request.seed,
            request.allow_network,
            horizon_hours=request.horizon_hours,
        )
        shared_ms = (clock.perf_counter() - shared_started) * 1000.0

        tariff = self.tariffs.get(request.tariff_id)
        baseline_started = clock.perf_counter()
        baseline_result = self.build_runner(
            scenario=scenario, config=baseline_config, shared=shared, tariff=tariff
        ).run_batch()
        baseline_ms = (clock.perf_counter() - baseline_started) * 1000.0 + shared_ms
        optimized_started = clock.perf_counter()
        optimized_result = self.build_runner(
            scenario=scenario, config=optimized_config, shared=shared, tariff=tariff
        ).run_batch()
        optimized_ms = (clock.perf_counter() - optimized_started) * 1000.0 + shared_ms

        baseline_report = build_report(baseline_result, tariff, label=baseline_config.label)
        optimized_report = build_report(optimized_result, tariff, label=optimized_config.label)

        parameters = self._parameters(request, start)
        for report, result, duration_ms in (
            (baseline_report, baseline_result, baseline_ms),
            (optimized_report, optimized_result, optimized_ms),
        ):
            self._persist(
                workspace,
                report,
                result,
                scenario=scenario,
                parameters={**parameters, "strategy": result.config.strategy},
                tariff=tariff,
                duration_ms=duration_ms,
            )

        comparison = build_comparison(baseline_report, optimized_report)
        workspace.save_comparison(
            comparison,
            baseline_strategy=request.baseline_strategy,
            optimized_strategy=request.optimized_strategy,
        )
        return comparison

    @staticmethod
    def _parameters(request: BaseModel, start: datetime) -> dict[str, Any]:
        """Parametry wejsciowe zadania z rozstrzygnietym poczatkiem okna."""
        parameters: dict[str, Any] = request.model_dump(mode="json")
        parameters["start"] = start.isoformat()
        return parameters

    def _persist(
        self,
        workspace: Workspace,
        report: RunReport,
        result: SimulationResult,
        *,
        scenario: ScenarioConfig,
        parameters: dict[str, Any],
        tariff: TariffProvider,
        duration_ms: float | None,
    ) -> None:
        workspace.save_run(
            RunPayload(
                report=report,
                samples=[sample.model_dump(mode="json") for sample in result.samples],
                mode=result.config.mode.value,
                step_minutes=result.config.step_minutes,
                snapshot=scenario.model_dump(mode="json"),
                parameters=parameters,
                tariff_version_id=tariff.version_id,
                tariff_version=tariff.version,
                duration_ms=duration_ms,
            )
        )

    # ------------------------------------------------------------------
    # Tryb na zywo
    # ------------------------------------------------------------------
    def start_live(
        self,
        request: SimulationRequest,
        listener: TickListener | None = None,
        workspace: Workspace | None = None,
    ) -> LiveRun:
        """Uruchamia przebieg w tle i zwraca jego uchwyt."""
        workspace = self._workspace(workspace)
        scenario = self.scenario_for(request, request.scenario_id, workspace)
        start = request.start or self.default_start(request.days)
        config = self._config_from_request(request, scenario, start)
        config.mode = SimulationMode.LIVE
        tariff = self.tariffs.get(config.tariff_id)

        shared = self.build_shared_inputs(
            scenario,
            config.start,
            config.end,
            config.seed,
            request.allow_network,
            horizon_hours=config.horizon_hours,
        )
        run_id = uuid.uuid4().hex
        runner = self.build_runner(
            scenario=scenario, config=config, shared=shared, run_id=run_id, tariff=tariff
        )

        live = LiveRun(
            run_id=run_id,
            runner=runner,
            request=request,
            workspace=workspace,
            scenario=scenario,
            tariff=tariff,
        )
        if listener is not None:
            live.listeners.append(listener)
        self._live[run_id] = live
        live.task = asyncio.create_task(self._run_live(live))
        return live

    async def _run_live(self, live: LiveRun) -> None:
        async def on_tick(sample: TickSample) -> None:
            live.last_sample = sample
            for listener in list(live.listeners):
                outcome = listener(live.run_id, sample)
                if isawaitable(outcome):
                    await outcome

        try:
            result = await live.runner.run_live(on_tick)
        except asyncio.CancelledError:
            live.status = LiveStatus.STOPPED
            raise
        except Exception as exc:  # pragma: no cover - zabezpieczenie petli tla
            live.status = LiveStatus.ERROR
            live.error = str(exc)
            return

        live.report = build_report(result, live.tariff, label=live.request.label)
        live.status = LiveStatus.STOPPED if live.runner.stop_requested else LiveStatus.FINISHED
        self._persist(
            live.workspace,
            live.report,
            result,
            scenario=live.scenario,
            parameters=self._parameters(live.request, live.runner.config.start),
            tariff=live.tariff,
            duration_ms=(clock.perf_counter() - live.started) * 1000.0,
        )

    def live_run(self, run_id: str, principal: Principal | None = None) -> LiveRun:
        """Przebieg na zywo; cudzy wyglada jak nieistniejacy (``principal=None`` - bez filtra)."""
        live = self._live.get(run_id)
        if live is None or (
            principal is not None and not policy.can_access_live(principal, live.owner_key)
        ):
            raise LiveRunNotFoundError(f"Nie znaleziono przebiegu {run_id!r}")
        return live

    def live_runs(self, principal: Principal | None = None) -> list[LiveRun]:
        return [
            live
            for live in self._live.values()
            if principal is None or policy.can_access_live(principal, live.owner_key)
        ]

    def stop_live(self, run_id: str, principal: Principal | None = None) -> LiveRun:
        live = self.live_run(run_id, principal)
        live.runner.request_stop()
        return live

    def set_speed(
        self, run_id: str, minutes_per_second: float, principal: Principal | None = None
    ) -> LiveRun:
        live = self.live_run(run_id, principal)
        live.runner.config.speed_minutes_per_second = max(0.1, minutes_per_second)
        return live

    def send_command(
        self,
        run_id: str,
        device_id: str,
        action: str,
        payload: dict[str, Any] | None = None,
        principal: Principal | None = None,
    ) -> None:
        """Reczna komenda uzytkownika skierowana do urzadzenia w trwajacym przebiegu."""
        live = self.live_run(run_id, principal)
        world = live.runner.world
        if not world.has(device_id):
            raise KeyError(f"Nie znaleziono urzadzenia {device_id!r}")
        world.device(device_id).apply(Command(device_id, action, payload or {}))

    async def discard_live_runs(self, owner_key: str) -> None:
        """Przerywa przebiegi wlasciciela bez zapisu (wylogowanie goscia, usuniete konto)."""
        for run_id, live in list(self._live.items()):
            if live.owner_key != owner_key:
                continue
            live.runner.request_stop()
            if live.task is not None and not live.task.done():
                live.task.cancel()
                with suppress(asyncio.CancelledError):
                    await live.task
            self._live.pop(run_id, None)

    async def shutdown(self) -> None:
        """Zatrzymuje wszystkie przebiegi na zywo - wolane przy zamykaniu aplikacji."""
        for live in self._live.values():
            live.runner.request_stop()
            if live.task is not None and not live.task.done():
                live.task.cancel()
                with suppress(asyncio.CancelledError):
                    await live.task
        self._live.clear()
