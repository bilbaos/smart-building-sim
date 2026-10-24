"""Narzedzia planowania strategii regulowej.

Wszystkie obliczenia prowadzone sa w rozdzielczosci minutowej. Ceny sa stale w
obrebie godziny, ale profile mocy urzadzen AGD zmieniaja sie znacznie czesciej,
wiec dopiero siatka minutowa pozwala rzetelnie policzyc koszt cyklu rozciagnietego
na kilka godzin cenowych.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from app.simulation.environment.solar import surface_irradiance
from app.simulation.environment.weather import WeatherSample
from app.simulation.scenario import HouseholdConfig, PhaseConfig, PVConfig, ScenarioConfig
from app.simulation.thermal.heat_pump import HeatPumpPerformance
from app.tariff.calendar import HolidayCalendar, day_type_for
from app.tariff.models import DayType, PriceCurve

MINUTES_IN_HOUR = 60
#: Cieplo wlasciwe wody w kWh/(l*K) - do oszacowania sredniej mocy grzania CWU.
WATER_HEAT_KWH_PER_L_K = 4.186 / 3600.0
#: Zalozony przyrost temperatury wody wodociagowej do temperatury zasobnika.
DHW_TEMPERATURE_RISE_K = 35.0
#: Udzial czasu, w ktorym gotowanie faktycznie pobiera moc (oszacowanie planera).
COOKING_DUTY_RATIO = 0.12
#: Elewacja slonca, ponizej ktorej planer zaklada zapotrzebowanie na swiatlo.
DARK_SUN_ELEVATION_DEG = 3.0
#: Natezenie promieniowania w warunkach STC, wzgledem ktorego podawana jest moc PV.
STANDARD_IRRADIANCE_W_M2 = 1000.0


def minute_profile(phases: list[PhaseConfig]) -> list[float]:
    """Zamienia profil fazowy urzadzenia na liste mocy w kolejnych minutach cyklu."""
    profile: list[float] = []
    for phase in phases:
        profile.extend([phase.power_kw] * phase.minutes)
    return profile


def minute_prices(curve: PriceCurve) -> list[float]:
    """Rozwija krzywa godzinowa na siatke minutowa (cena stala w obrebie godziny)."""
    prices: list[float] = []
    for point in curve.points:
        prices.extend([point.total] * MINUTES_IN_HOUR)
    return prices


def profile_cost(profile: list[float], prices: list[float], offset_minutes: int) -> float:
    """Koszt uruchomienia profilu w minucie ``offset_minutes`` od poczatku krzywej."""
    if not prices:
        return 0.0
    last_index = len(prices) - 1
    total = 0.0
    for index, power_kw in enumerate(profile):
        price_index = min(offset_minutes + index, last_index)
        total += power_kw * prices[price_index]
    return total / MINUTES_IN_HOUR


def uncontrolled_load_forecast(
    *,
    scenario: ScenarioConfig,
    forecast: list[WeatherSample],
    household: HouseholdConfig | None = None,
) -> list[float]:
    """Godzinowa prognoza mocy odbiornikow, ktorych planer nie moze przesunac.

    Bez tej prognozy tabela rezerwacji widzialaby cala moc przylacza jako wolna i
    ustawialaby zadania tak, ze razem z ogrzewaniem, CWU i obciazeniem bytowym
    przekraczaly moc umowna. Model jest celowo prosty i zachowawczy: korzysta wylacznie
    z danych, ktore rzeczywisty system ma do dyspozycji, czyli z prognozy pogody i
    deklarowanego trybu zycia domownikow.
    """
    devices = scenario.devices
    people = household or scenario.household
    building = scenario.building

    fixed_kw = 0.0
    if devices.base_load.enabled:
        fixed_kw += devices.base_load.always_on_kw + devices.base_load.fridge_kw
        fixed_kw += devices.base_load.cooking_kw * COOKING_DUTY_RATIO
    if devices.dhw.enabled:
        # Srednia moc grzania zasobnika rozlozona na dobe.
        daily_kwh = people.daily_hot_water_l * WATER_HEAT_KWH_PER_L_K * DHW_TEMPERATURE_RISE_K
        fixed_kw += daily_kwh / 24.0

    performance = HeatPumpPerformance(
        supply_temp_c=devices.heat_pump.supply_temp_c,
        carnot_efficiency=devices.heat_pump.carnot_efficiency,
        cop_min=devices.heat_pump.cop_min,
        cop_max=devices.heat_pump.cop_max,
    )
    ua_kw_per_k = building.heat_loss_kw_per_k + building.ventilation_kw_per_k

    values: list[float] = []
    for sample in forecast:
        estimate = fixed_kw

        if devices.lighting.enabled and sample.sun_elevation_deg <= DARK_SUN_ELEVATION_DEG:
            hour = sample.timestamp.hour + sample.timestamp.minute / 60.0
            awake = people.wake_hour <= hour <= people.sleep_hour
            estimate += devices.lighting.rated_kw * (0.6 if awake else 0.05)

        heat_pump = devices.heat_pump
        if heat_pump.enabled and sample.temperature_c < heat_pump.heating_limit_temp_c:
            thermal_kw = max(0.0, ua_kw_per_k * (building.base_setpoint_c - sample.temperature_c))
            compressor_kw = min(thermal_kw, heat_pump.max_thermal_at(sample.temperature_c))
            backup_kw = min(heat_pump.backup_heater_kw, thermal_kw - compressor_kw)
            estimate += performance.electrical_power_kw(compressor_kw, sample.temperature_c)
            estimate += backup_kw

        cooler = devices.air_conditioner
        if cooler.enabled and sample.temperature_c > cooler.cooling_limit_temp_c:
            cooling_kw = max(
                0.0, ua_kw_per_k * (sample.temperature_c - building.cooling_setpoint_c)
            )
            cooling_kw = min(cooling_kw, cooler.max_cooling_kw)
            estimate += cooling_kw / max(cooler.eer, 1e-6)

        values.append(estimate)
    return values


def pv_forecast_kw(config: PVConfig, forecast: list[WeatherSample]) -> list[float]:
    """Srednia moc instalacji PV w kolejnych godzinach prognozy.

    Probki prognozy przypadaja na pelne godziny, a produkcja zmienia sie w ciagu
    godziny niemal liniowo, wiec srednia godzinowa to srednia z poczatku i konca
    godziny.
    """
    if not config.enabled or not forecast:
        return [0.0] * len(forecast)

    instant: list[float] = []
    for sample in forecast:
        poa_w_m2 = surface_irradiance(
            sample.components,
            sample.position,
            tilt_deg=config.tilt_deg,
            surface_azimuth_deg=config.azimuth_deg,
        )
        instant.append(
            max(
                0.0, config.peak_kw * poa_w_m2 / STANDARD_IRRADIANCE_W_M2 * config.performance_ratio
            )
        )
    following = [*instant[1:], instant[-1]]
    return [(start + end) / 2.0 for start, end in zip(instant, following, strict=True)]


def expand_hourly(values: list[float]) -> list[float]:
    """Rozwija profil godzinowy na siatke minutowa."""
    minutes: list[float] = []
    for value in values:
        minutes.extend([value] * MINUTES_IN_HOUR)
    return minutes


@dataclass
class ReservationTable:
    """Rezerwacje mocy w siatce minutowej, pilnujace limitu mocy przylacza.

    Bez tego mechanizmu wszystkie odbiorniki zbieglyby sie w te sama najtansza
    godzine i przekroczyly moc umowna - optymalizacja bylaby teoretycznie tania,
    ale fizycznie niewykonalna.
    """

    limit_kw: float
    _by_device: dict[str, dict[datetime, float]] = field(default_factory=dict)

    def clear(self) -> None:
        self._by_device.clear()

    def release(self, device_id: str) -> None:
        self._by_device.pop(device_id, None)

    def prune(self, now: datetime) -> None:
        """Usuwa rezerwacje calkowicie przeterminowane, by tabela nie rosla w nieskonczonosc."""
        for device_id in list(self._by_device):
            entries = {
                moment: power
                for moment, power in self._by_device[device_id].items()
                if moment >= now
            }
            if entries:
                self._by_device[device_id] = entries
            else:
                del self._by_device[device_id]

    def reserve(self, device_id: str, start: datetime, profile: list[float]) -> None:
        entries = self._by_device.setdefault(device_id, {})
        for index, power_kw in enumerate(profile):
            if power_kw <= 0.0:
                continue
            moment = _truncate(start + timedelta(minutes=index))
            entries[moment] = entries.get(moment, 0.0) + power_kw

    def reserve_window(
        self, device_id: str, start: datetime, end: datetime, power_kw: float
    ) -> None:
        minutes = max(0, int((end - start).total_seconds() // 60))
        self.reserve(device_id, start, [power_kw] * minutes)

    def snapshot(self, start: datetime, minutes: int) -> list[float]:
        """Sumaryczna moc zarezerwowana w kolejnych minutach od ``start``."""
        values = [0.0] * max(0, minutes)
        anchor = _truncate(start)
        for entries in self._by_device.values():
            for moment, power_kw in entries.items():
                offset = int((moment - anchor).total_seconds() // 60)
                if 0 <= offset < len(values):
                    values[offset] += power_kw
        return values

    def fits(self, reserved: list[float], profile: list[float], offset_minutes: int) -> bool:
        for index, power_kw in enumerate(profile):
            position = offset_minutes + index
            if position >= len(reserved):
                break
            if reserved[position] + power_kw > self.limit_kw:
                return False
        return True


@dataclass(frozen=True)
class ScheduleCandidate:
    """Wynik przeszukiwania okna startu urzadzenia przesuwalnego."""

    start: datetime
    cost_pln: float
    offset_minutes: int


def find_cheapest_start(
    *,
    profile: list[float],
    prices: list[float],
    curve_start: datetime,
    earliest: datetime,
    latest: datetime,
    reserved: list[float],
    table: ReservationTable,
    step_minutes: int = 5,
    penalty: dict[int, float] | None = None,
) -> ScheduleCandidate | None:
    """Znajduje najtanszy dopuszczalny moment startu metoda przesuwnego okna.

    ``penalty`` pozwala doliczyc kare (w zlotowkach) za start w danej minucie -
    uzywane dla urzadzen, ktore lepiej uruchamiac pod nieobecnosc domownikow.
    Zwraca ``None``, gdy zaden moment nie miesci sie w limicie mocy przylacza.
    """
    if not profile or latest < earliest:
        return None

    first_offset = max(0, int((earliest - curve_start).total_seconds() // 60))
    last_offset = int((latest - curve_start).total_seconds() // 60)
    if last_offset < first_offset:
        return None

    best: ScheduleCandidate | None = None
    fallback: ScheduleCandidate | None = None

    for offset in range(first_offset, last_offset + 1, max(1, step_minutes)):
        cost = profile_cost(profile, prices, offset)
        if penalty:
            cost += penalty.get(offset, 0.0)
        candidate = ScheduleCandidate(
            start=curve_start + timedelta(minutes=offset),
            cost_pln=cost,
            offset_minutes=offset,
        )
        if fallback is None or candidate.cost_pln < fallback.cost_pln:
            fallback = candidate
        if not table.fits(reserved, profile, offset):
            continue
        if best is None or candidate.cost_pln < best.cost_pln:
            best = candidate

    # Gdy limit mocy uniemozliwia jakikolwiek start, oddajemy najtansze okno bez
    # rezerwacji - lepiej wykonac zadanie z chwilowym przekroczeniem niz go zgubic.
    return best or fallback


def absent_window(
    household: HouseholdConfig,
    day: date,
    calendar: HolidayCalendar,
) -> tuple[datetime, datetime] | None:
    """Typowe okno nieobecnosci domownikow w danym dniu (wg deklarowanego trybu zycia).

    Strategia korzysta z deklaracji uzytkownika, a nie z rzeczywistego przebiegu
    symulacji - odpowiada to wiedzy, jaka realny system ma o harmonogramie domu.
    """
    if day_type_for(day, calendar) is not DayType.WORKDAY:
        return None
    midnight = datetime(day.year, day.month, day.day)
    start = midnight + timedelta(minutes=int(household.workday_leave_hour * 60))
    end = midnight + timedelta(minutes=int(household.workday_return_hour * 60))
    if end <= start:
        return None
    return start, end


def presence_penalty(
    *,
    curve_start: datetime,
    horizon_minutes: int,
    duration_minutes: int,
    household: HouseholdConfig,
    calendar: HolidayCalendar,
    penalty_pln: float,
    step_minutes: int,
) -> dict[int, float]:
    """Kara za uruchomienie cyklu, gdy domownicy sa w domu (np. glosna Roomba)."""
    penalties: dict[int, float] = {}
    for offset in range(0, horizon_minutes, max(1, step_minutes)):
        start = curve_start + timedelta(minutes=offset)
        end = start + timedelta(minutes=duration_minutes)
        window = absent_window(household, start.date(), calendar)
        if window is None or not (window[0] <= start and end <= window[1]):
            penalties[offset] = penalty_pln
    return penalties


def _truncate(moment: datetime) -> datetime:
    return moment.replace(second=0, microsecond=0)


def merge_windows(
    windows: list[tuple[datetime, datetime]],
) -> list[tuple[datetime, datetime]]:
    """Scala sasiadujace lub nachodzace na siebie okna czasowe."""
    if not windows:
        return []
    ordered = sorted(windows)
    merged: list[tuple[datetime, datetime]] = [ordered[0]]
    for start, end in ordered[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged
