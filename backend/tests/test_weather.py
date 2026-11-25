"""Testy danych pogodowych: czas lokalny, geometria sloneczna, Open-Meteo i generator.

Blad w czasie pogody przesuwa w symulacji slonce i temperature wzgledem stref taryfy,
dlatego sprawdzane jest przeliczenie UTC na czas lokalny z uwzglednieniem zmiany czasu.
Klient Open-Meteo jest testowany na podstawionych odpowiedziach - bez sieci.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.simulation.environment.localtime import (
    local_from_utc,
    utc_from_local,
    utc_offset_hours,
)
from app.simulation.environment.weather import (
    ARCHIVE_URL,
    OPEN_METEO,
    PERFECT_FORECAST,
    PREVIOUS_RUNS_URL,
    SYNTHETIC,
    OpenMeteoWeatherProvider,
    SyntheticWeatherProvider,
    WeatherRecord,
    WeatherSeries,
)

LATITUDE = 51.1079
LONGITUDE = 17.0385
TIMEZONE = "Europe/Warsaw"


class TestLocalTime:
    def test_offset_follows_daylight_saving_time(self) -> None:
        assert utc_offset_hours(datetime(2026, 1, 12, 12), TIMEZONE) == 1.0
        assert utc_offset_hours(datetime(2026, 8, 7, 12), TIMEZONE) == 2.0

    def test_conversion_round_trip(self) -> None:
        for moment in (datetime(2026, 1, 12, 7, 30), datetime(2026, 8, 7, 21, 0)):
            assert local_from_utc(utc_from_local(moment, TIMEZONE), TIMEZONE) == moment

    def test_spring_forward_skips_an_hour(self) -> None:
        """30 marca 2025: po 01:59 UTC zegar lokalny przeskakuje z 02:00 na 03:00."""
        assert local_from_utc(datetime(2025, 3, 30, 0, 0), TIMEZONE) == datetime(2025, 3, 30, 1)
        assert local_from_utc(datetime(2025, 3, 30, 1, 0), TIMEZONE) == datetime(2025, 3, 30, 3)


def solar_noon(series: WeatherSeries, day: datetime) -> datetime:
    moments = [day + timedelta(minutes=minute) for minute in range(9 * 60, 16 * 60)]
    return max(moments, key=lambda moment: series.sample(moment).sun_elevation_deg)


class TestSolarGeometry:
    @pytest.mark.parametrize(
        ("day", "expected"),
        [
            # Wroclaw lezy 2 st. na wschod od poludnika strefy (15 E): poludnie sloneczne
            # wypada ok. 8 min przed 12:00 czasu strefowego, skorygowane rownaniem czasu.
            (datetime(2026, 1, 12), datetime(2026, 1, 12, 12, 0)),
            # Latem obowiazuje czas letni (UTC+2), wiec gorowanie przesuwa sie o godzine.
            (datetime(2026, 6, 21), datetime(2026, 6, 21, 12, 54)),
        ],
    )
    def test_solar_noon_in_local_time(self, day: datetime, expected: datetime) -> None:
        series = SyntheticWeatherProvider(LATITUDE, LONGITUDE, TIMEZONE).series(
            day, day + timedelta(days=1)
        )
        assert abs((solar_noon(series, day) - expected).total_seconds()) <= 5 * 60


class TestWeatherSeries:
    def test_duplicates_and_gaps_are_regularized(self) -> None:
        start = datetime(2025, 10, 26, 0)
        records = [
            WeatherRecord(start, 10.0, 0.5),
            WeatherRecord(start + timedelta(hours=1), 11.0, 0.5),
            WeatherRecord(start + timedelta(hours=1), 99.0, 0.5),
            WeatherRecord(start + timedelta(hours=4), 14.0, 0.5),
        ]

        series = WeatherSeries(records, LATITUDE, LONGITUDE)

        assert [record.temperature_c for record in series.records] == [10.0, 11.0, 12.0, 13.0, 14.0]

    def test_forecast_uses_layer_matching_lead_time(self) -> None:
        start = datetime(2026, 1, 12)
        hours = [start + timedelta(hours=offset) for offset in range(72)]

        def layer(offset_k: float) -> WeatherSeries:
            records = [WeatherRecord(moment, offset_k, 0.5) for moment in hours]
            return WeatherSeries(records, LATITUDE, LONGITUDE)

        actual = layer(0.0)
        series = WeatherSeries(
            actual.records, LATITUDE, LONGITUDE, forecast_layers=[layer(1.0), layer(2.0)]
        )

        forecast = series.forecast(start + timedelta(hours=3), 60)

        assert series.forecast_source == OPEN_METEO
        assert forecast[0].temperature_c == pytest.approx(1.0)
        assert forecast[23].temperature_c == pytest.approx(1.0)
        assert forecast[24].temperature_c == pytest.approx(2.0)
        # Brak warstwy na trzecia dobe - prognoza idealna.
        assert forecast[48].temperature_c == pytest.approx(0.0)

    def test_without_layers_forecast_is_perfect(self) -> None:
        start = datetime(2026, 1, 12)
        series = SyntheticWeatherProvider(LATITUDE, LONGITUDE, TIMEZONE).series(
            start, start + timedelta(days=2)
        )

        forecast = series.forecast(start, 24)

        assert series.forecast_source == PERFECT_FORECAST
        assert [sample.temperature_c for sample in forecast] == [
            series.sample(sample.timestamp).temperature_c for sample in forecast
        ]


class FakeOpenMeteo(OpenMeteoWeatherProvider):
    """Zwraca odpowiedzi w formacie Open-Meteo zbudowane z funkcji czasu UTC."""

    def __init__(self, cache_dir: Path, *, fail: bool = False, missing: bool = False) -> None:
        super().__init__(
            LATITUDE,
            LONGITUDE,
            TIMEZONE,
            cache_dir=cache_dir,
            fallback=SyntheticWeatherProvider(LATITUDE, LONGITUDE, TIMEZONE),
            forecast_lead_days=2,
        )
        self.fail = fail
        self.missing = missing
        self.requests: list[tuple[str, dict[str, Any]]] = []

    def _fetch(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        self.requests.append((url, params))
        if self.fail:
            raise OSError("brak sieci")
        assert params["timezone"] == "GMT"

        first = datetime.fromisoformat(params["start_date"])
        last = datetime.fromisoformat(params["end_date"]) + timedelta(days=1)
        times = [first + timedelta(hours=k) for k in range(int((last - first).days * 24))]
        hourly: dict[str, list[Any]] = {"time": [moment.isoformat() for moment in times]}
        suffixes = ["", "_previous_day1"] if url == PREVIOUS_RUNS_URL else [""]
        for lead, suffix in enumerate(suffixes):
            bias = 0.0 if url != PREVIOUS_RUNS_URL else 1.0 + lead
            # Temperatura rowna godzinie UTC pozwala odczytac przesuniecie czasu.
            temperatures: list[Any] = [moment.hour + bias for moment in times]
            if self.missing:
                temperatures = [None if k % 2 else value for k, value in enumerate(temperatures)]
            hourly[f"temperature_2m{suffix}"] = temperatures
            hourly[f"cloud_cover{suffix}"] = [40.0] * len(times)
            hourly[f"shortwave_radiation{suffix}"] = [500.0 + 10.0 * bias] * len(times)
            hourly[f"direct_normal_irradiance{suffix}"] = [400.0] * len(times)
            hourly[f"diffuse_radiation{suffix}"] = [150.0] * len(times)
        return {"utc_offset_seconds": 0, "hourly": hourly}


class TestOpenMeteoProvider:
    @pytest.mark.parametrize(
        ("start", "offset_hours"),
        [(datetime(2025, 1, 13), 1), (datetime(2025, 7, 14), 2)],
    )
    def test_utc_data_is_shifted_to_local_time(
        self, tmp_path: Path, start: datetime, offset_hours: int
    ) -> None:
        provider = FakeOpenMeteo(tmp_path)

        series = provider.series(start, start + timedelta(days=2))

        assert series.source == OPEN_METEO
        noon = series.sample(start + timedelta(hours=12))
        assert noon.temperature_c == pytest.approx(12 - offset_hours)
        assert noon.cloud_cover == pytest.approx(0.4)
        assert {url for url, _ in provider.requests} == {ARCHIVE_URL, PREVIOUS_RUNS_URL}

    def test_measured_radiation_is_used_directly(self, tmp_path: Path) -> None:
        start = datetime(2025, 7, 14)
        provider = FakeOpenMeteo(tmp_path)
        series = provider.series(start, start + timedelta(days=2))

        noon = series.sample(start + timedelta(hours=12, minutes=20))
        midnight = series.sample(start + timedelta(days=1))

        assert (noon.ghi_w_m2, noon.dni_w_m2, noon.dhi_w_m2) == pytest.approx((500, 400, 150))
        assert (midnight.ghi_w_m2, midnight.dni_w_m2, midnight.dhi_w_m2) == (0.0, 0.0, 0.0)
        archive_params = next(params for url, params in provider.requests if url == ARCHIVE_URL)
        assert "direct_normal_irradiance" in archive_params["hourly"]
        assert "diffuse_radiation" in archive_params["hourly"]

    def test_forecast_radiation_comes_from_previous_runs(self, tmp_path: Path) -> None:
        start = datetime(2025, 7, 14)
        series = FakeOpenMeteo(tmp_path).series(start, start + timedelta(days=3))

        forecast = series.forecast(start + timedelta(hours=10), 30)

        assert forecast[2].ghi_w_m2 == pytest.approx(510.0)
        assert forecast[26].ghi_w_m2 == pytest.approx(520.0)

    def test_daylight_saving_change_keeps_hourly_grid(self, tmp_path: Path) -> None:
        start = datetime(2025, 3, 29)
        series = FakeOpenMeteo(tmp_path).series(start, start + timedelta(days=3))

        steps = {
            later.timestamp - earlier.timestamp
            for earlier, later in zip(series.records, series.records[1:], strict=False)
        }
        assert steps == {timedelta(hours=1)}
        assert series.sample(datetime(2025, 3, 29, 12)).temperature_c == pytest.approx(11.0)
        assert series.sample(datetime(2025, 3, 31, 12)).temperature_c == pytest.approx(10.0)

    def test_forecast_layers_come_from_previous_runs(self, tmp_path: Path) -> None:
        start = datetime(2025, 7, 14)
        series = FakeOpenMeteo(tmp_path).series(start, start + timedelta(days=3))

        forecast = series.forecast(start + timedelta(hours=6), 36)

        assert series.forecast_source == OPEN_METEO
        actual = series.sample(forecast[0].timestamp).temperature_c
        assert forecast[0].temperature_c == pytest.approx(actual + 1.0)
        actual_next_day = series.sample(forecast[30].timestamp).temperature_c
        assert forecast[30].temperature_c == pytest.approx(actual_next_day + 2.0)

    def test_closed_periods_are_cached(self, tmp_path: Path) -> None:
        start = datetime(2025, 7, 14)
        FakeOpenMeteo(tmp_path).series(start, start + timedelta(days=1))
        cached = FakeOpenMeteo(tmp_path, fail=True)

        series = cached.series(start, start + timedelta(days=1))

        assert series.source == OPEN_METEO
        assert cached.requests == []

    def test_network_error_falls_back_to_synthetic(self, tmp_path: Path) -> None:
        start = datetime(2025, 7, 14)
        series = FakeOpenMeteo(tmp_path, fail=True).series(start, start + timedelta(days=1))

        assert series.source == SYNTHETIC
        assert series.forecast_source == PERFECT_FORECAST

    def test_incomplete_data_falls_back_to_synthetic(self, tmp_path: Path) -> None:
        start = datetime(2025, 7, 14)
        series = FakeOpenMeteo(tmp_path, missing=True).series(start, start + timedelta(days=1))

        assert series.source == SYNTHETIC


class TestSyntheticClimate:
    """Generator offline ma odtwarzac klimat Wroclawia, a nie dowolna pogode."""

    @pytest.fixture(scope="class")
    def year(self) -> WeatherSeries:
        start = datetime(2025, 1, 1)
        return SyntheticWeatherProvider(LATITUDE, LONGITUDE, TIMEZONE, seed=2).series(
            start, start + timedelta(days=365)
        )

    def test_annual_and_seasonal_temperature(self, year: WeatherSeries) -> None:
        def mean(month: int | None = None) -> float:
            values = [
                record.temperature_c
                for record in year.records
                if record.timestamp.year == 2025 and month in (None, record.timestamp.month)
            ]
            return sum(values) / len(values)

        # Normy ERA5 1991-2020: srednia roczna 9,75 C, styczen ok. -0,5 C, lipiec ok. 20 C.
        assert mean() == pytest.approx(9.75, abs=1.0)
        assert mean(1) < 3.0
        assert mean(7) > 16.0

    def test_annual_irradiation_matches_pvgis(self, year: WeatherSeries) -> None:
        moment = datetime(2025, 1, 1)
        total_wh = 0.0
        while moment.year == 2025:
            total_wh += year.sample(moment + timedelta(minutes=30)).ghi_w_m2
            moment += timedelta(hours=1)
        # PVGIS-SARAH3 2005-2023 dla Wroclawia: 1147 kWh/m2/rok na plaszczyzne pozioma.
        assert total_wh / 1000.0 == pytest.approx(1147.0, rel=0.06)

    def test_same_day_has_same_weather_regardless_of_start(self) -> None:
        provider = SyntheticWeatherProvider(LATITUDE, LONGITUDE, TIMEZONE, seed=4)
        day = datetime(2025, 2, 10)
        short = provider.series(day, day + timedelta(days=1))
        long = provider.series(day - timedelta(days=20), day + timedelta(days=1))

        assert short.sample(day + timedelta(hours=12)) == long.sample(day + timedelta(hours=12))


def test_cache_is_not_written_for_recent_days(tmp_path: Path) -> None:
    today = datetime.combine(date.today(), datetime.min.time())
    FakeOpenMeteo(tmp_path).series(today - timedelta(days=3), today - timedelta(days=2))

    assert list(tmp_path.glob("*.json")) == []
