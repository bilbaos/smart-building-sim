"""Orkiestracja przebiegow symulacji.

Najwazniejsza odpowiedzialnoscia tego modulu jest zapewnienie uczciwosci
porownania: szereg pogodowy, profil obecnosci domownikow i plan zgloszen sa
budowane **raz** i wstrzykiwane do obu przebiegow. Jedyna roznica miedzy
scenariuszem bazowym a zoptymalizowanym pozostaje strategia sterowania.
"""

from __future__ import annotations

import asyncio
import math
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from inspect import isawaitable
from typing import Any

from pydantic import BaseModel, Field, model_validator

from app.control.registry import BASELINE, OPTIMIZED, build_strategy
from app.core.config import Settings, get_settings
from app.metrics.comparison import ComparisonReport, build_comparison
from app.metrics.report import RunReport, build_report
from app.services.catalog_service import CatalogService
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
from app.storage.repository import SimulationRepository
from app.tariff.registry import DEFAULT_TARIFF_ID, TariffRegistry, get_tariff_registry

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
    status: LiveStatus = LiveStatus.RUNNING
    task: asyncio.Task[None] | None = None
    last_sample: TickSample | None = None
    report: RunReport | None = None
    error: str | None = None
    listeners: list[TickListener] = field(default_factory=list)

    def progress(self) -> float:
        return round(self.runner.clock.progress, 4)


class SimulationService:
    """Buduje, uruchamia i zapisuje przebiegi symulacji."""

    def __init__(
        self,
        settings: Settings | None = None,
        tariffs: TariffRegistry | None = None,
        repository: SimulationRepository | None = None,
        catalog: CatalogService | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.tariffs = tariffs or get_tariff_registry()
        self.repository = repository or SimulationRepository()
        # Scenariusze sa skladane z budynkow wbudowanych i zapisanych przez uzytkownika.
        self.catalog = catalog or CatalogService(self.settings)
        self._live: dict[str, LiveRun] = {}

    # ------------------------------------------------------------------
    # Scenariusze
    # ------------------------------------------------------------------
    def reload_scenarios(self) -> None:
        self.catalog.reload()

    def scenarios(self) -> list[ScenarioConfig]:
        scenarios = self.catalog.scenarios()
        return [scenarios[key] for key in sorted(scenarios)]

    def is_custom(self, scenario_id: str) -> bool:
        return self.catalog.is_custom(scenario_id)

    def scenario(self, scenario_id: str) -> ScenarioConfig:
        scenarios = self.catalog.scenarios()
        try:
            return scenarios[scenario_id]
        except KeyError as exc:
            available = ", ".join(sorted(scenarios)) or "(brak)"
            raise ScenarioNotFoundError(
                f"Nie znaleziono scenariusza {scenario_id!r}. Dostepne: {available}"
            ) from exc

    def scenario_for(self, request: ComfortBandOverride, scenario_id: str) -> ScenarioConfig:
        """Scenariusz z pasmem komfortu wybranym w zadaniu (jesli podano)."""
        scenario = self.scenario(scenario_id)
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
    ) -> SimulationRunner:
        return SimulationRunner(
            config=config,
            world=build_world(scenario),
            tariff=self.tariffs.get(config.tariff_id),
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
    def run_batch(self, request: SimulationRequest) -> tuple[RunReport, SimulationResult]:
        """Przelicza caly okres i zapisuje wynik w bazie."""
        scenario = self.scenario_for(request, request.scenario_id)
        start = request.start or self.default_start(request.days)
        config = self._config_from_request(request, scenario, start)
        # Tryb wsadowy niezaleznie od zadania - petla live ma osobne wejscie.
        config.mode = SimulationMode.BATCH

        shared = self.build_shared_inputs(
            scenario,
            config.start,
            config.end,
            config.seed,
            request.allow_network,
            horizon_hours=config.horizon_hours,
        )
        runner = self.build_runner(scenario=scenario, config=config, shared=shared)
        result = runner.run_batch()
        report = build_report(result, self.tariffs.get(config.tariff_id), label=request.label)
        self._persist(report, result)
        return report, result

    def compare(self, request: ComparisonRequest) -> ComparisonReport:
        """Uruchamia pare przebiegow na wspolnych danych wejsciowych."""
        scenario = self.scenario_for(request, request.scenario_id)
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
        shared = self.build_shared_inputs(
            scenario,
            baseline_config.start,
            baseline_config.end,
            request.seed,
            request.allow_network,
            horizon_hours=request.horizon_hours,
        )

        tariff = self.tariffs.get(request.tariff_id)
        baseline_result = self.build_runner(
            scenario=scenario, config=baseline_config, shared=shared
        ).run_batch()
        optimized_result = self.build_runner(
            scenario=scenario, config=optimized_config, shared=shared
        ).run_batch()

        baseline_report = build_report(baseline_result, tariff, label=baseline_config.label)
        optimized_report = build_report(optimized_result, tariff, label=optimized_config.label)

        self._persist(baseline_report, baseline_result)
        self._persist(optimized_report, optimized_result)

        comparison = build_comparison(baseline_report, optimized_report)
        self.repository.save_comparison(
            comparison,
            baseline_strategy=request.baseline_strategy,
            optimized_strategy=request.optimized_strategy,
        )
        return comparison

    def _persist(self, report: RunReport, result: SimulationResult) -> None:
        self.repository.save_run(
            report,
            samples=[sample.model_dump(mode="json") for sample in result.samples],
            mode=result.config.mode.value,
            step_minutes=result.config.step_minutes,
        )

    # ------------------------------------------------------------------
    # Tryb na zywo
    # ------------------------------------------------------------------
    def start_live(
        self, request: SimulationRequest, listener: TickListener | None = None
    ) -> LiveRun:
        """Uruchamia przebieg w tle i zwraca jego uchwyt."""
        scenario = self.scenario_for(request, request.scenario_id)
        start = request.start or self.default_start(request.days)
        config = self._config_from_request(request, scenario, start)
        config.mode = SimulationMode.LIVE

        shared = self.build_shared_inputs(
            scenario,
            config.start,
            config.end,
            config.seed,
            request.allow_network,
            horizon_hours=config.horizon_hours,
        )
        run_id = uuid.uuid4().hex
        runner = self.build_runner(scenario=scenario, config=config, shared=shared, run_id=run_id)

        live = LiveRun(run_id=run_id, runner=runner, request=request)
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

        tariff = self.tariffs.get(live.runner.config.tariff_id)
        live.report = build_report(result, tariff, label=live.request.label)
        live.status = LiveStatus.STOPPED if live.runner.stop_requested else LiveStatus.FINISHED
        self._persist(live.report, result)

    def live_run(self, run_id: str) -> LiveRun:
        try:
            return self._live[run_id]
        except KeyError as exc:
            raise LiveRunNotFoundError(f"Nie znaleziono przebiegu {run_id!r}") from exc

    def live_runs(self) -> list[LiveRun]:
        return list(self._live.values())

    def stop_live(self, run_id: str) -> LiveRun:
        live = self.live_run(run_id)
        live.runner.request_stop()
        return live

    def set_speed(self, run_id: str, minutes_per_second: float) -> LiveRun:
        live = self.live_run(run_id)
        live.runner.config.speed_minutes_per_second = max(0.1, minutes_per_second)
        return live

    def send_command(
        self, run_id: str, device_id: str, action: str, payload: dict[str, Any] | None = None
    ) -> None:
        """Reczna komenda uzytkownika skierowana do urzadzenia w trwajacym przebiegu."""
        live = self.live_run(run_id)
        world = live.runner.world
        if not world.has(device_id):
            raise KeyError(f"Nie znaleziono urzadzenia {device_id!r}")
        world.device(device_id).apply(Command(device_id, action, payload or {}))

    async def shutdown(self) -> None:
        """Zatrzymuje wszystkie przebiegi na zywo - wolane przy zamykaniu aplikacji."""
        for live in self._live.values():
            live.runner.request_stop()
            if live.task is not None and not live.task.done():
                live.task.cancel()
                with suppress(asyncio.CancelledError):
                    await live.task
        self._live.clear()
