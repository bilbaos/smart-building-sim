"""Dane pogodowe: klient Open-Meteo z pamiecia podreczna oraz generator syntetyczny.

Obie sciezki produkuja identyczna strukture (godzinowe rekordy temperatury i
efektywnego zachmurzenia), a promieniowanie liczone jest zawsze tym samym
modelem z ``solar.py``. Dzieki temu wynik symulacji jest spojny niezaleznie od
tego, czy dane pochodza z sieci, czy z generatora offline.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from app.simulation.environment.solar import (
    Irradiance,
    SolarPosition,
    cloud_cover_from_ghi,
    irradiance,
    solar_position,
)

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
HOURLY_VARIABLES = "temperature_2m,cloud_cover,shortwave_radiation"
ARCHIVE_LAG_DAYS = 6


@dataclass(frozen=True)
class WeatherRecord:
    """Godzinowy rekord wejsciowy."""

    timestamp: datetime
    temperature_c: float
    cloud_cover: float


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
    """Szereg godzinowy z interpolacja liniowa do rozdzielczosci minutowej."""

    def __init__(
        self,
        records: list[WeatherRecord],
        latitude: float,
        longitude: float,
        utc_offset_hours: float,
        source: str = "synthetic",
    ) -> None:
        if not records:
            raise ValueError("Szereg pogodowy nie moze byc pusty")
        self.records = sorted(records, key=lambda item: item.timestamp)
        self.latitude = latitude
        self.longitude = longitude
        self.utc_offset_hours = utc_offset_hours
        self.source = source
        self._start = self.records[0].timestamp

    @property
    def start(self) -> datetime:
        return self.records[0].timestamp

    @property
    def end(self) -> datetime:
        return self.records[-1].timestamp

    def covers(self, start: datetime, end: datetime) -> bool:
        return self.start <= start and self.end >= end - timedelta(hours=1)

    def _interpolate(self, moment: datetime) -> tuple[float, float]:
        offset_hours = (moment - self._start).total_seconds() / 3600.0
        lower = int(math.floor(offset_hours))
        weight = offset_hours - lower
        lower = max(0, min(lower, len(self.records) - 1))
        upper = min(lower + 1, len(self.records) - 1)
        if upper == lower:
            weight = 0.0
        first = self.records[lower]
        second = self.records[upper]
        temperature = first.temperature_c * (1.0 - weight) + second.temperature_c * weight
        cloud = first.cloud_cover * (1.0 - weight) + second.cloud_cover * weight
        return temperature, max(0.0, min(1.0, cloud))

    def sample(self, moment: datetime) -> WeatherSample:
        temperature, cloud = self._interpolate(moment)
        position = solar_position(moment, self.latitude, self.longitude, self.utc_offset_hours)
        components = irradiance(position.elevation_deg, cloud)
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
        """Prognoza godzinowa uzywana przez planer (idealna - bez bledu prognozy)."""
        anchor = start.replace(minute=0, second=0, microsecond=0)
        return [self.sample(anchor + timedelta(hours=offset)) for offset in range(hours)]

    def mean_temperature(self, start: datetime, end: datetime) -> float:
        selected = [
            record.temperature_c for record in self.records if start <= record.timestamp < end
        ]
        if not selected:
            return self.sample(start).temperature_c
        return sum(selected) / len(selected)


class WeatherProvider(Protocol):
    """Interfejs zrodla danych pogodowych."""

    source: str

    def series(self, start: datetime, end: datetime) -> WeatherSeries: ...


class SyntheticWeatherProvider:
    """Deterministyczny generator pogody dla klimatu Polski poludniowej.

    Temperatura sklada sie z przebiegu rocznego, dobowego oraz wolnozmiennego
    szumu synoptycznego modelowanego procesem AR(1) - dzieki temu kolejne dni
    sa ze soba skorelowane, tak jak w rzeczywistosci.
    """

    source = "synthetic"

    def __init__(
        self,
        latitude: float,
        longitude: float,
        utc_offset_hours: float,
        seed: int = 0,
    ) -> None:
        self.latitude = latitude
        self.longitude = longitude
        self.utc_offset_hours = utc_offset_hours
        self.seed = seed

    @staticmethod
    def _seasonal_temperature(day_of_year: int) -> float:
        return 8.5 - 10.5 * math.cos(2.0 * math.pi * (day_of_year - 15) / 365.0)

    @staticmethod
    def _daily_amplitude(day_of_year: int) -> float:
        return 3.2 + 3.0 * max(0.0, math.sin(math.pi * (day_of_year - 60) / 240.0))

    @staticmethod
    def _seasonal_cloud(day_of_year: int) -> float:
        return 0.60 + 0.15 * math.cos(2.0 * math.pi * (day_of_year - 10) / 365.0)

    def _day_rng(self, day: date) -> random.Random:
        return random.Random(self.seed * 1_000_003 + day.toordinal())

    def _day_noise(self, day: date) -> tuple[float, float]:
        rng = self._day_rng(day)
        return rng.gauss(0.0, 4.6), rng.gauss(0.0, 0.35)

    def _synoptic_offsets(self, day: date) -> tuple[float, float]:
        """Wolnozmienne odchylki pogodowe: mieszanka dnia biezacego i poprzedniego.

        Wartosc zalezy wylacznie od daty, a nie od momentu rozpoczecia szeregu,
        wiec ta sama doba ma zawsze te sama pogode niezaleznie od zakresu symulacji.
        Zmieszanie dwoch kolejnych dni zachowuje przy tym korelacje miedzydobowa.
        """
        today_temperature, today_cloud = self._day_noise(day)
        previous_temperature, previous_cloud = self._day_noise(day - timedelta(days=1))
        return (
            0.6 * today_temperature + 0.4 * previous_temperature,
            0.6 * today_cloud + 0.4 * previous_cloud,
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
            utc_offset_hours=self.utc_offset_hours,
            source=self.source,
        )


class OpenMeteoWeatherProvider:
    """Klient Open-Meteo (bez klucza API) z pamiecia podreczna na dysku.

    Kazdy blad sieci, brak biblioteki ``httpx`` lub niekompletna odpowiedz
    powoduja ciche przejscie na generator syntetyczny - symulacja nigdy nie
    przerywa sie z powodu problemow z siecia.
    """

    source = "open-meteo"

    def __init__(
        self,
        latitude: float,
        longitude: float,
        utc_offset_hours: float,
        cache_dir: Path,
        fallback: WeatherProvider,
        timeout_s: float = 10.0,
    ) -> None:
        self.latitude = latitude
        self.longitude = longitude
        self.utc_offset_hours = utc_offset_hours
        self.cache_dir = Path(cache_dir)
        self.fallback = fallback
        self.timeout_s = timeout_s

    def _cache_path(self, start_day: date, end_day: date, endpoint: str) -> Path:
        raw = f"{endpoint}|{self.latitude:.4f}|{self.longitude:.4f}|{start_day}|{end_day}"
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
        return self.cache_dir / f"open-meteo_{start_day}_{end_day}_{digest}.json"

    def _fetch(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        import httpx

        response = httpx.get(url, params=params, timeout=self.timeout_s)
        response.raise_for_status()
        payload: dict[str, Any] = response.json()
        return payload

    def _load_payload(self, start_day: date, end_day: date) -> dict[str, Any] | None:
        use_archive = end_day < date.today() - timedelta(days=ARCHIVE_LAG_DAYS)
        url = ARCHIVE_URL if use_archive else FORECAST_URL
        cache_path = self._cache_path(start_day, end_day, "archive" if use_archive else "forecast")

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
            "hourly": HOURLY_VARIABLES,
            "timezone": "auto",
        }
        try:
            payload = self._fetch(url, params)
        except Exception:
            return None

        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(payload), encoding="utf-8")
        except OSError:
            pass
        return payload

    def _records_from_payload(self, payload: dict[str, Any]) -> list[WeatherRecord]:
        hourly = payload.get("hourly") or {}
        times = hourly.get("time") or []
        temperatures = hourly.get("temperature_2m") or []
        clouds = hourly.get("cloud_cover") or []
        radiation = hourly.get("shortwave_radiation") or []

        records: list[WeatherRecord] = []
        for index, raw_time in enumerate(times):
            temperature = temperatures[index] if index < len(temperatures) else None
            cloud_percent = clouds[index] if index < len(clouds) else None
            if temperature is None or cloud_percent is None:
                continue
            try:
                timestamp = datetime.fromisoformat(raw_time)
            except ValueError:
                continue
            timestamp = timestamp.replace(tzinfo=None)

            cloud = max(0.0, min(1.0, float(cloud_percent) / 100.0))
            measured = radiation[index] if index < len(radiation) else None
            if measured is not None:
                position = solar_position(
                    timestamp, self.latitude, self.longitude, self.utc_offset_hours
                )
                effective = cloud_cover_from_ghi(float(measured), position.elevation_deg)
                if effective is not None:
                    cloud = effective
            records.append(
                WeatherRecord(
                    timestamp=timestamp,
                    temperature_c=float(temperature),
                    cloud_cover=cloud,
                )
            )
        return records

    def series(self, start: datetime, end: datetime) -> WeatherSeries:
        payload = self._load_payload(start.date(), end.date())
        if payload is not None:
            records = self._records_from_payload(payload)
            if records:
                candidate = WeatherSeries(
                    records,
                    latitude=self.latitude,
                    longitude=self.longitude,
                    utc_offset_hours=self.utc_offset_hours,
                    source=self.source,
                )
                if candidate.covers(start, end):
                    return candidate
        return self.fallback.series(start, end)


def load_weather_series(
    *,
    latitude: float,
    longitude: float,
    utc_offset_hours: float,
    start: datetime,
    end: datetime,
    seed: int = 0,
    allow_network: bool = True,
    cache_dir: Path | None = None,
    timeout_s: float = 10.0,
) -> WeatherSeries:
    """Zwraca szereg pogodowy, preferujac dane rzeczywiste, z fallbackiem offline."""
    synthetic = SyntheticWeatherProvider(
        latitude=latitude,
        longitude=longitude,
        utc_offset_hours=utc_offset_hours,
        seed=seed,
    )
    if not allow_network or cache_dir is None:
        return synthetic.series(start, end)

    provider = OpenMeteoWeatherProvider(
        latitude=latitude,
        longitude=longitude,
        utc_offset_hours=utc_offset_hours,
        cache_dir=cache_dir,
        fallback=synthetic,
        timeout_s=timeout_s,
    )
    return provider.series(start, end)
