"""Dane pogodowe: klient Open-Meteo z pamiecia podreczna oraz generator syntetyczny.

Obie sciezki produkuja godzinowe rekordy w czasie lokalnym budynku. Rekordy z Open-Meteo
niosa zmierzone skladowe promieniowania (GHI, DNI, DHI), a rekordy generatora - tylko
zachmurzenie, z ktorego skladowe liczy model z ``solar.py``. Promieniowanie na
plaszczyzny nachylone (moduly PV, okna) liczy sie w obu przypadkach z tych skladowych.

Pogoda, w ktorej przebiega symulacja, i prognoza, ktora widzi planer, to dwa osobne
szeregi. Symulacja korzysta z pogody, ktora wystapila (archiwum Open-Meteo), a planer z
prognozy w postaci dostepnej w chwili planowania (Previous Runs API - prognozy wydane
dobe, dwie doby itd. przed danym terminem). Bez dostepu do sieci planer dostaje pogode
rzeczywista, czyli prognoze idealna.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import math
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from app.simulation.environment.localtime import (
    DEFAULT_TIMEZONE,
    local_from_utc,
    utc_from_local,
    utc_offset_hours,
)
from app.simulation.environment.solar import (
    Irradiance,
    SolarPosition,
    irradiance,
    solar_position,
)

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
PREVIOUS_RUNS_URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
#: Skladowe promieniowania sa srednimi z godziny poprzedzajacej znacznik czasu.
RADIATION_VARIABLES = ("shortwave_radiation", "direct_normal_irradiance", "diffuse_radiation")
HOURLY_VARIABLES = ("temperature_2m", "cloud_cover", *RADIATION_VARIABLES)
#: Archiwum (reanaliza ERA5) jest uzupelniane z opoznieniem kilku dni - nowsze godziny
#: pochodza z API prognoz, ktore udostepnia tez dane z ostatnich tygodni.
ARCHIVE_LAG_DAYS = 6
#: Zakladka miedzy archiwum a API prognoz, gdy archiwum nie ma jeszcze ostatnich dni.
ARCHIVE_OVERLAP_DAYS = 2
#: Najdluzsze wyprzedzenie prognozy pobierane z Previous Runs API (w dobach).
MAX_FORECAST_LEAD_DAYS = 7
#: Minimalny udzial godzin z danymi, przy ktorym szereg z sieci uznaje sie za kompletny.
MIN_COMPLETENESS = 0.95

SYNTHETIC = "synthetic"
OPEN_METEO = "open-meteo"
PERFECT_FORECAST = "perfect"

# Klimat Wroclawia: dopasowanie do dobowych srednich ERA5 z lat 1991-2020 (Open-Meteo).
ANNUAL_MEAN_TEMP_C = 9.75
ANNUAL_TEMP_AMPLITUDE_K = 10.3
COLDEST_DAY_OF_YEAR = 18
#: Odchylenie standardowe i autokorelacja dobowa odchylek temperatury od przebiegu rocznego.
SYNOPTIC_TEMP_STD_K = 3.8
SYNOPTIC_TEMP_AUTOCORRELATION = 0.83
SYNOPTIC_CLOUD_STD = 0.20
SYNOPTIC_CLOUD_AUTOCORRELATION = 0.5
#: Liczba dob, po ktorej wplyw szumu dnia na odchylke jest pomijalny (0,83^21 < 0,02).
SYNOPTIC_MEMORY_DAYS = 21
#: Zachmurzenie efektywne (tlumienie GHI), a nie meteorologiczne. Dopasowane do
#: miesiecznych sum GHI z ERA5 2005-2023 dla Wroclawia (1148 kWh/m2/rok, zgodnie z
#: PVGIS-SARAH3: 1147 kWh/m2/rok); generator daje ok. 1125 kWh/m2/rok.
ANNUAL_MEAN_CLOUD = 0.78
ANNUAL_CLOUD_AMPLITUDE = 0.04
CLOUDIEST_DAY_OF_YEAR = 1


@dataclass(frozen=True)
class WeatherRecord:
    """Godzinowy rekord wejsciowy.

    ``radiation`` to zmierzone skladowe promieniowania wysrodkowane na znaczniku czasu;
    ``None`` oznacza, ze skladowe wyznacza model z zachmurzenia.
    """

    timestamp: datetime
    temperature_c: float
    cloud_cover: float
    radiation: Irradiance | None = None


@dataclass(frozen=True)
class WeatherSample:
    """Stan pogody w konkretnej minucie symulacji."""

    timestamp: datetime
    temperature_c: float
    cloud_cover: float
    ghi_w_m2: float
    dni_w_m2: float
    dhi_w_m2: float
    sun_elevation_deg: float
    sun_azimuth_deg: float

    @property
    def position(self) -> SolarPosition:
        return SolarPosition(elevation_deg=self.sun_elevation_deg, azimuth_deg=self.sun_azimuth_deg)

    @property
    def components(self) -> Irradiance:
        return Irradiance(ghi=self.ghi_w_m2, dni=self.dni_w_m2, dhi=self.dhi_w_m2)


class WeatherSeries:
    """Szereg godzinowy z interpolacja liniowa do rozdzielczosci minutowej.

    Rekordy sa sprowadzane do regularnej siatki godzinowej: duplikaty (powtorzona
    godzina przy zmianie czasu na zimowy) sa odrzucane, a luki wypelniane interpolacja
    liniowa. Dzieki temu interpolacja po numerze rekordu jest interpolacja po czasie.

    ``forecast_layers`` to szeregi prognoz o rosnacym wyprzedzeniu: pierwszy obejmuje
    prognozy na najblizsza dobe, drugi na kolejna itd. Bez nich prognoza planera jest
    idealna - rowna pogodzie rzeczywistej.
    """

    def __init__(
        self,
        records: list[WeatherRecord],
        latitude: float,
        longitude: float,
        timezone: str = DEFAULT_TIMEZONE,
        source: str = SYNTHETIC,
        forecast_layers: list[WeatherSeries] | None = None,
    ) -> None:
        if not records:
            raise ValueError("Szereg pogodowy nie moze byc pusty")
        self.records = _regular_hourly(records)
        self.latitude = latitude
        self.longitude = longitude
        self.timezone = timezone
        self.source = source
        self.forecast_layers = list(forecast_layers or [])
        self._start = self.records[0].timestamp

    @property
    def start(self) -> datetime:
        return self.records[0].timestamp

    @property
    def end(self) -> datetime:
        return self.records[-1].timestamp

    @property
    def forecast_source(self) -> str:
        return OPEN_METEO if self.forecast_layers else PERFECT_FORECAST

    def covers(self, start: datetime, end: datetime) -> bool:
        return self.start <= start and self.end >= end - timedelta(hours=1)

    def contains(self, moment: datetime) -> bool:
        return self.start <= moment <= self.end

    def _interpolate(self, moment: datetime) -> WeatherRecord:
        offset_hours = (moment - self._start).total_seconds() / 3600.0
        lower = int(math.floor(offset_hours))
        weight = offset_hours - lower
        lower = max(0, min(lower, len(self.records) - 1))
        upper = min(lower + 1, len(self.records) - 1)
        if upper == lower:
            weight = 0.0
        return _blend(self.records[lower], self.records[upper], weight, moment)

    def sample(self, moment: datetime) -> WeatherSample:
        record = self._interpolate(moment)
        cloud = max(0.0, min(1.0, record.cloud_cover))
        position = solar_position(
            moment, self.latitude, self.longitude, utc_offset_hours(moment, self.timezone)
        )
        if record.radiation is None:
            components = irradiance(position.elevation_deg, cloud)
        elif position.is_up:
            components = record.radiation
        else:
            components = Irradiance.zero()
        temperature = record.temperature_c
        return WeatherSample(
            timestamp=moment,
            temperature_c=temperature,
            cloud_cover=cloud,
            ghi_w_m2=components.ghi,
            dni_w_m2=components.dni,
            dhi_w_m2=components.dhi,
            sun_elevation_deg=position.elevation_deg,
            sun_azimuth_deg=position.azimuth_deg,
        )

    def forecast(self, start: datetime, hours: int) -> list[WeatherSample]:
        """Prognoza godzinowa dla planera, wydana w chwili ``start``.

        Godzina odlegla o ``k`` godzin pochodzi z warstwy prognoz o wyprzedzeniu
        ``k // 24`` dob. Poza zakresem warstw prognoza jest idealna.
        """
        anchor = start.replace(minute=0, second=0, microsecond=0)
        samples: list[WeatherSample] = []
        for offset in range(hours):
            moment = anchor + timedelta(hours=offset)
            samples.append(self._forecast_series(offset, moment).sample(moment))
        return samples

    def _forecast_series(self, lead_hours: int, moment: datetime) -> WeatherSeries:
        index = lead_hours // 24
        if index < len(self.forecast_layers):
            layer = self.forecast_layers[index]
            if layer.contains(moment):
                return layer
        return self


def _regular_hourly(records: list[WeatherRecord]) -> list[WeatherRecord]:
    """Rekordy na regularnej siatce godzinowej - pierwszy z duplikatow, luki interpolowane."""
    by_time: dict[datetime, WeatherRecord] = {}
    for record in sorted(records, key=lambda item: item.timestamp):
        by_time.setdefault(record.timestamp, record)
    times = sorted(by_time)

    regular: list[WeatherRecord] = []
    moment = times[0]
    while moment <= times[-1]:
        known = by_time.get(moment)
        if known is None:
            after = bisect.bisect_left(times, moment)
            previous, following = by_time[times[after - 1]], by_time[times[after]]
            span = (following.timestamp - previous.timestamp).total_seconds()
            weight = (moment - previous.timestamp).total_seconds() / span
            known = _blend(previous, following, weight, moment)
        regular.append(known)
        moment += timedelta(hours=1)
    return regular


def _lerp(first: float, second: float, weight: float) -> float:
    return first + weight * (second - first)


def _blend(
    first: WeatherRecord, second: WeatherRecord, weight: float, moment: datetime
) -> WeatherRecord:
    """Interpolacja liniowa dwoch rekordow; promieniowanie tylko, gdy oba je maja."""
    radiation = None
    if first.radiation is not None and second.radiation is not None:
        radiation = Irradiance(
            ghi=_lerp(first.radiation.ghi, second.radiation.ghi, weight),
            dni=_lerp(first.radiation.dni, second.radiation.dni, weight),
            dhi=_lerp(first.radiation.dhi, second.radiation.dhi, weight),
        )
    return WeatherRecord(
        timestamp=moment,
        temperature_c=_lerp(first.temperature_c, second.temperature_c, weight),
        cloud_cover=_lerp(first.cloud_cover, second.cloud_cover, weight),
        radiation=radiation,
    )


def _completeness(records: list[WeatherRecord], start: datetime, end: datetime) -> float:
    """Udzial pelnych godzin okresu ``[start, end)``, dla ktorych sa dane zrodlowe."""
    expected = max(1, int((end - start).total_seconds() // 3600))
    present = {record.timestamp for record in records if start <= record.timestamp < end}
    return len(present) / expected


class WeatherProvider(Protocol):
    """Interfejs zrodla danych pogodowych."""

    source: str

    def series(self, start: datetime, end: datetime) -> WeatherSeries: ...


class SyntheticWeatherProvider:
    """Deterministyczny generator pogody dla klimatu Wroclawia.

    Temperatura sklada sie z przebiegu rocznego, dobowego oraz wolnozmiennej odchylki
    synoptycznej. Przebieg roczny, odchylenie standardowe odchylek i ich autokorelacje
    dobowa dopasowano do dobowych srednich ERA5 z lat 1991-2020 dla Wroclawia. Odchylka
    jest procesem AR(1) zapisanym jako suma wazona szumu kolejnych dni - zalezy wiec
    wylacznie od daty, a nie od poczatku szeregu, i ta sama doba ma zawsze te sama pogode.
    """

    source = SYNTHETIC

    def __init__(
        self,
        latitude: float,
        longitude: float,
        timezone: str = DEFAULT_TIMEZONE,
        seed: int = 0,
    ) -> None:
        self.latitude = latitude
        self.longitude = longitude
        self.timezone = timezone
        self.seed = seed
        self._noise: dict[date, tuple[float, float]] = {}

    @staticmethod
    def _seasonal_temperature(day_of_year: int) -> float:
        phase = 2.0 * math.pi * (day_of_year - COLDEST_DAY_OF_YEAR) / 365.0
        return ANNUAL_MEAN_TEMP_C - ANNUAL_TEMP_AMPLITUDE_K * math.cos(phase)

    @staticmethod
    def _daily_amplitude(day_of_year: int) -> float:
        """Polowa dobowej rozpietosci temperatury: ok. 2,5 K zima i 4,9 K latem."""
        return 2.5 + 2.4 * max(0.0, math.sin(math.pi * (day_of_year - 30) / 300.0))

    @staticmethod
    def _seasonal_cloud(day_of_year: int) -> float:
        phase = 2.0 * math.pi * (day_of_year - CLOUDIEST_DAY_OF_YEAR) / 365.0
        return ANNUAL_MEAN_CLOUD + ANNUAL_CLOUD_AMPLITUDE * math.cos(phase)

    def _day_noise(self, day: date) -> tuple[float, float]:
        if day not in self._noise:
            rng = random.Random(self.seed * 1_000_003 + day.toordinal())
            self._noise[day] = (rng.gauss(0.0, 1.0), rng.gauss(0.0, 1.0))
        return self._noise[day]

    def _synoptic_offsets(self, day: date) -> tuple[float, float]:
        """Odchylki temperatury i zachmurzenia w danej dobie."""
        temperature = 0.0
        cloud = 0.0
        for lag in range(SYNOPTIC_MEMORY_DAYS):
            temperature_noise, cloud_noise = self._day_noise(day - timedelta(days=lag))
            temperature += SYNOPTIC_TEMP_AUTOCORRELATION**lag * temperature_noise
            cloud += SYNOPTIC_CLOUD_AUTOCORRELATION**lag * cloud_noise
        return (
            SYNOPTIC_TEMP_STD_K * math.sqrt(1.0 - SYNOPTIC_TEMP_AUTOCORRELATION**2) * temperature,
            SYNOPTIC_CLOUD_STD * math.sqrt(1.0 - SYNOPTIC_CLOUD_AUTOCORRELATION**2) * cloud,
        )

    def series(self, start: datetime, end: datetime) -> WeatherSeries:
        anchor = start.replace(minute=0, second=0, microsecond=0)
        last = end.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        total_hours = max(1, int((last - anchor).total_seconds() // 3600))

        records: list[WeatherRecord] = []
        synoptic_offset = 0.0
        cloud_offset = 0.0
        current_day: date | None = None

        for index in range(total_hours):
            moment = anchor + timedelta(hours=index)
            if moment.date() != current_day:
                current_day = moment.date()
                synoptic_offset, cloud_offset = self._synoptic_offsets(current_day)

            day_of_year = moment.timetuple().tm_yday
            hour = moment.hour + moment.minute / 60.0
            # Minimum dobowe okolo 3:00, maksimum okolo 15:00.
            daily_shape = -math.cos(2.0 * math.pi * (hour - 3.0) / 24.0)

            temperature = (
                self._seasonal_temperature(day_of_year)
                + self._daily_amplitude(day_of_year) * daily_shape
                + synoptic_offset
            )
            cloud = self._seasonal_cloud(day_of_year) + cloud_offset
            # Lekkie popoludniowe zachmurzenie konwekcyjne latem.
            if 12 <= moment.hour <= 18:
                cloud += 0.05
            records.append(
                WeatherRecord(
                    timestamp=moment,
                    temperature_c=round(temperature, 2),
                    cloud_cover=round(max(0.0, min(1.0, cloud)), 3),
                )
            )

        return WeatherSeries(
            records,
            latitude=self.latitude,
            longitude=self.longitude,
            timezone=self.timezone,
            source=self.source,
        )


HourlyTable = dict[datetime, dict[str, float | None]]


class OpenMeteoWeatherProvider:
    """Klient Open-Meteo (bez klucza API) z pamiecia podreczna na dysku.

    Dane sa pobierane w UTC i przeliczane na czas lokalny budynku z uwzglednieniem
    zmiany czasu. Skladowe promieniowania (GHI, DNI, DHI) sa pobierane wprost z
    Open-Meteo jako srednie z godziny poprzedzajacej znacznik czasu, a rekord godziny
    dostaje srednia z dwoch sasiednich przedzialow.

    Kazdy blad sieci, brak biblioteki ``httpx`` lub niekompletna odpowiedz powoduja
    ciche przejscie na generator syntetyczny - symulacja nigdy nie przerywa sie z powodu
    problemow z siecia. Brak prognoz archiwalnych oznacza prognoze idealna.
    """

    source = OPEN_METEO

    def __init__(
        self,
        latitude: float,
        longitude: float,
        timezone: str,
        cache_dir: Path,
        fallback: WeatherProvider,
        timeout_s: float = 10.0,
        forecast_lead_days: int = 0,
    ) -> None:
        self.latitude = latitude
        self.longitude = longitude
        self.timezone = timezone
        self.cache_dir = Path(cache_dir)
        self.fallback = fallback
        self.timeout_s = timeout_s
        self.forecast_lead_days = max(0, min(forecast_lead_days, MAX_FORECAST_LEAD_DAYS))

    # ------------------------------------------------------------------
    # Pobieranie
    # ------------------------------------------------------------------
    def _cache_path(
        self, endpoint: str, start_day: date, end_day: date, variables: tuple[str, ...]
    ) -> Path:
        raw = (
            f"{endpoint}|{self.latitude:.4f}|{self.longitude:.4f}|{start_day}|{end_day}|"
            f"{','.join(variables)}"
        )
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
        return self.cache_dir / f"open-meteo_{endpoint}_{start_day}_{end_day}_{digest}.json"

    def _fetch(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        import httpx

        response = httpx.get(url, params=params, timeout=self.timeout_s)
        response.raise_for_status()
        payload: dict[str, Any] = response.json()
        return payload

    def _load(
        self,
        endpoint: str,
        url: str,
        start_day: date,
        end_day: date,
        variables: tuple[str, ...],
    ) -> dict[str, Any] | None:
        cache_path = self._cache_path(endpoint, start_day, end_day, variables)
        if cache_path.is_file():
            try:
                cached: dict[str, Any] = json.loads(cache_path.read_text(encoding="utf-8"))
                return cached
            except (OSError, json.JSONDecodeError):
                pass

        params: dict[str, Any] = {
            "latitude": self.latitude,
            "longitude": self.longitude,
            "start_date": start_day.isoformat(),
            "end_date": end_day.isoformat(),
            "hourly": ",".join(variables),
            "timezone": "GMT",
        }
        try:
            payload = self._fetch(url, params)
        except Exception:
            return None

        # Ostatnie dni sa jeszcze uzupelniane (archiwum, nowe przebiegi modeli), wiec do
        # pamieci podrecznej trafiaja tylko okresy zamkniete.
        if end_day < date.today() - timedelta(days=ARCHIVE_LAG_DAYS):
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                cache_path.write_text(json.dumps(payload), encoding="utf-8")
            except OSError:
                pass
        return payload

    @staticmethod
    def _table(payload: dict[str, Any], suffix: str = "") -> HourlyTable:
        """Wartosci godzinowe w UTC; ``suffix`` wybiera warstwe prognoz archiwalnych."""
        hourly = payload.get("hourly") or {}
        times = hourly.get("time") or []
        table: HourlyTable = {}
        for index, raw_time in enumerate(times):
            try:
                moment = datetime.fromisoformat(raw_time).replace(tzinfo=None)
            except (TypeError, ValueError):
                continue
            row: dict[str, float | None] = {}
            for variable in HOURLY_VARIABLES:
                values = hourly.get(f"{variable}{suffix}") or []
                value = values[index] if index < len(values) else None
                row[variable] = float(value) if value is not None else None
            table[moment] = row
        return table

    def _observed_table(self, start_day: date, end_day: date) -> HourlyTable | None:
        """Pogoda rzeczywista: archiwum, a dla ostatnich dni API prognoz."""
        cutoff = date.today() - timedelta(days=ARCHIVE_LAG_DAYS)
        table: HourlyTable = {}

        if end_day >= cutoff - timedelta(days=ARCHIVE_OVERLAP_DAYS):
            recent_start = max(start_day, cutoff - timedelta(days=ARCHIVE_OVERLAP_DAYS))
            payload = self._load("forecast", FORECAST_URL, recent_start, end_day, HOURLY_VARIABLES)
            if payload is None:
                return None
            table.update(self._table(payload))

        if start_day < cutoff:
            archive_end = min(end_day, cutoff - timedelta(days=1))
            payload = self._load("archive", ARCHIVE_URL, start_day, archive_end, HOURLY_VARIABLES)
            if payload is None:
                return None
            for moment, row in self._table(payload).items():
                merged = table.setdefault(moment, dict.fromkeys(HOURLY_VARIABLES))
                for variable, value in row.items():
                    if value is not None:
                        merged[variable] = value
        return table

    # ------------------------------------------------------------------
    # Przeliczenie na rekordy
    # ------------------------------------------------------------------
    @staticmethod
    def _measured_radiation(row: dict[str, float | None]) -> Irradiance | None:
        ghi, dni, dhi = (row.get(variable) for variable in RADIATION_VARIABLES)
        if ghi is None or dni is None or dhi is None:
            return None
        return Irradiance(ghi=max(ghi, 0.0), dni=max(dni, 0.0), dhi=max(dhi, 0.0))

    def _centred_radiation(self, table: HourlyTable, moment: datetime) -> Irradiance | None:
        """Srednia przedzialow konczacych sie o ``moment`` i godzine pozniej.

        Open-Meteo podaje promieniowanie jako srednia z godziny poprzedzajacej znacznik,
        wiec srednia dwoch sasiednich przedzialow przypada dokladnie na pelna godzine.
        """
        neighbours = [
            radiation
            for radiation in (
                self._measured_radiation(table.get(moment, {})),
                self._measured_radiation(table.get(moment + timedelta(hours=1), {})),
            )
            if radiation is not None
        ]
        if not neighbours:
            return None
        count = len(neighbours)
        return Irradiance(
            ghi=sum(item.ghi for item in neighbours) / count,
            dni=sum(item.dni for item in neighbours) / count,
            dhi=sum(item.dhi for item in neighbours) / count,
        )

    def _records(self, table: HourlyTable) -> list[WeatherRecord]:
        records: list[WeatherRecord] = []
        for moment in sorted(table):
            row = table[moment]
            temperature = row.get("temperature_2m")
            radiation = self._centred_radiation(table, moment)
            if temperature is None or radiation is None:
                continue
            records.append(
                WeatherRecord(
                    timestamp=local_from_utc(moment, self.timezone),
                    temperature_c=temperature,
                    cloud_cover=max(0.0, min(1.0, (row.get("cloud_cover") or 0.0) / 100.0)),
                    radiation=radiation,
                )
            )
        return records

    def _series(
        self, records: list[WeatherRecord], forecast_layers: list[WeatherSeries] | None = None
    ) -> WeatherSeries:
        return WeatherSeries(
            records,
            latitude=self.latitude,
            longitude=self.longitude,
            timezone=self.timezone,
            source=self.source,
            forecast_layers=forecast_layers,
        )

    def _usable(self, records: list[WeatherRecord], start: datetime, end: datetime) -> bool:
        if not records or _completeness(records, start, end) < MIN_COMPLETENESS:
            return False
        return self._series(records).covers(start, end)

    def _forecast_layers(
        self, start_day: date, end_day: date, start: datetime, end: datetime
    ) -> list[WeatherSeries]:
        """Prognozy archiwalne o wyprzedzeniu 0, 1, ... dob; pusta lista - prognoza idealna."""
        if self.forecast_lead_days <= 0:
            return []
        suffixes = [""] + [f"_previous_day{lead}" for lead in range(1, self.forecast_lead_days)]
        variables = tuple(f"{name}{suffix}" for suffix in suffixes for name in HOURLY_VARIABLES)
        payload = self._load("previous-runs", PREVIOUS_RUNS_URL, start_day, end_day, variables)
        if payload is None:
            return []

        layers: list[WeatherSeries] = []
        for suffix in suffixes:
            records = self._records(self._table(payload, suffix))
            if not self._usable(records, start, end):
                return []
            layers.append(self._series(records))
        return layers

    def series(self, start: datetime, end: datetime) -> WeatherSeries:
        start_day = (utc_from_local(start, self.timezone) - timedelta(hours=1)).date()
        end_day = (utc_from_local(end, self.timezone) + timedelta(hours=1)).date()

        table = self._observed_table(start_day, end_day)
        if table is not None:
            records = self._records(table)
            if self._usable(records, start, end):
                layers = self._forecast_layers(start_day, end_day, start, end)
                return self._series(records, layers)
        return self.fallback.series(start, end)


def load_weather_series(
    *,
    latitude: float,
    longitude: float,
    timezone: str = DEFAULT_TIMEZONE,
    start: datetime,
    end: datetime,
    seed: int = 0,
    allow_network: bool = True,
    cache_dir: Path | None = None,
    timeout_s: float = 10.0,
    forecast_hours: int = 0,
) -> WeatherSeries:
    """Zwraca szereg pogodowy, preferujac dane rzeczywiste, z fallbackiem offline.

    ``forecast_hours`` to horyzont planowania - wyznacza, ile dob wyprzedzenia prognoz
    archiwalnych trzeba pobrac. Okres ``[start, end)`` powinien obejmowac tez ten horyzont
    za koncem symulacji.
    """
    synthetic = SyntheticWeatherProvider(
        latitude=latitude,
        longitude=longitude,
        timezone=timezone,
        seed=seed,
    )
    if not allow_network or cache_dir is None:
        return synthetic.series(start, end)

    provider = OpenMeteoWeatherProvider(
        latitude=latitude,
        longitude=longitude,
        timezone=timezone,
        cache_dir=cache_dir,
        fallback=synthetic,
        timeout_s=timeout_s,
        forecast_lead_days=math.ceil(max(0, forecast_hours) / 24),
    )
    return provider.series(start, end)
