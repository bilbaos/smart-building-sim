"""Testy warstwy HTTP i kanalu telemetrii.

Testy chroni kontrakt, na ktorym opiera sie interfejs uzytkownika: nazwy pol odpowiedzi,
kody bledow oraz protokol ramek WebSocket. Przebiegi sa krotkie (kilka godzin symulacji),
bo sprawdzana jest warstwa API, a nie fizyka - ta ma wlasne testy.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import pytest
from conftest import WINTER_START  # katalog testow jest w sciezce importu pytest
from fastapi.testclient import TestClient

from app.control.registry import BASELINE, OPTIMIZED

API = "/api"


def batch_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "scenario_id": "default",
        "strategy": OPTIMIZED,
        "start": WINTER_START.isoformat(),
        "days": 0.25,
        "seed": 0,
        "mode": "batch",
        "allow_network": False,
    }
    payload.update(overrides)
    return payload


class TestCatalog:
    def test_health_reports_api_prefix(self, client: TestClient) -> None:
        response = client.get("/health")

        assert response.status_code == 200
        assert response.json()["api_prefix"] == API

    def test_scenarios_expose_summary_fields(self, client: TestClient) -> None:
        response = client.get(f"{API}/scenarios")

        assert response.status_code == 200
        scenarios = response.json()
        default = next(item for item in scenarios if item["id"] == "default")
        assert default["grid_limit_kw"] > 0.0
        assert default["device_count"] > 0
        assert default["has_heat_pump"] is True

    def test_scenario_detail_returns_full_configuration(self, client: TestClient) -> None:
        response = client.get(f"{API}/scenarios/default")

        assert response.status_code == 200
        payload = response.json()
        assert payload["building"]["comfort_min_c"] < payload["building"]["comfort_max_c"]
        assert payload["devices"]["shiftables"]

    def test_unknown_scenario_returns_404(self, client: TestClient) -> None:
        response = client.get(f"{API}/scenarios/nie-ma-takiego")

        assert response.status_code == 404
        assert "nie-ma-takiego" in response.json()["detail"]

    def test_tariffs_are_listed_with_fixed_fees(self, client: TestClient) -> None:
        response = client.get(f"{API}/tariffs")

        assert response.status_code == 200
        tariff = next(item for item in response.json() if item["id"] == "tauron_g13s")
        assert tariff["fixed_fees_monthly_pln"] > 0.0
        assert tariff["prices_include_vat"] is True

    def test_tariff_curve_has_24_hours(self, client: TestClient) -> None:
        response = client.get(f"{API}/tariffs/tauron_g13s/curve", params={"day": "2026-01-12"})

        assert response.status_code == 200
        curve = response.json()
        assert len(curve["points"]) == 24
        assert curve["day_type"] == "workday"
        assert curve["min_total"] < curve["max_total"]
        assert {point["hour"] for point in curve["points"]} == set(range(24))

    def test_tariff_curve_rejects_unknown_tariff(self, client: TestClient) -> None:
        response = client.get(f"{API}/tariffs/nieznana/curve")

        assert response.status_code == 404

    def test_all_offers_are_listed_with_their_zone_names(self, client: TestClient) -> None:
        response = client.get(f"{API}/tariffs")

        tariffs = {item["id"]: item for item in response.json()}
        assert set(tariffs) == {"tauron_g13s", "pge_g12w", "enea_g13active", "energa_g12r"}
        assert tariffs["pge_g12w"]["zone_labels"] == {"night": "nocna", "day_peak": "dzienna"}
        assert tariffs["energa_g12r"]["zone_labels"] == {
            "day_offpeak": "pozaszczytowa",
            "day_peak": "szczytowa",
        }
        assert len(tariffs["tauron_g13s"]["zone_labels"]) == 3

    def test_curve_uses_the_offer_zone_names(self, client: TestClient) -> None:
        response = client.get(f"{API}/tariffs/enea_g13active/curve", params={"day": "2026-07-15"})

        labels = {point["hour"]: point["zone_label"] for point in response.json()["points"]}
        assert labels[12] == "zalecany pobor"
        assert labels[19] == "zalecane ograniczanie"
        assert labels[2] == "pozostale godziny"

    def test_tariff_definition_has_the_file_format(self, client: TestClient) -> None:
        response = client.get(f"{API}/tariffs/pge_g12w")

        assert response.status_code == 200
        definition = response.json()
        assert definition["fixed_fees"]["network_fixed_monthly"] == pytest.approx(18.43)
        assert definition["price_sets"]["standard"]["rates"]["night"] == {
            "energy": 0.5271,
            "distribution": 0.1039,
        }
        holiday = next(rule for rule in definition["schedule"] if rule["days"] == "holiday")
        assert holiday["hours"] == {"night": ["0-24"]}

    def test_comparison_rejects_unknown_tariff(self, client: TestClient) -> None:
        response = client.post(
            f"{API}/comparisons", json={"tariff_id": "nieznana", "allow_network": False}
        )

        assert response.status_code == 404
        assert "nieznana" in response.json()["detail"]

    def test_strategies_are_baseline_and_optimized(self, client: TestClient) -> None:
        response = client.get(f"{API}/strategies")

        assert response.status_code == 200
        strategies = {item["id"]: item for item in response.json()}
        assert set(strategies) == {BASELINE, OPTIMIZED}
        assert strategies[BASELINE]["optimizing"] is False
        assert strategies[OPTIMIZED]["optimizing"] is True


class TestSimulations:
    def test_batch_run_returns_report(self, client: TestClient) -> None:
        response = client.post(f"{API}/simulations", json=batch_payload())

        assert response.status_code == 201
        payload = response.json()
        assert payload["mode"] == "batch"
        assert payload["status"] == "finished"
        report = payload["report"]
        assert report["cost"]["total_pln"] > 0.0
        assert report["energy"]["import_kwh"] > 0.0
        assert report["comfort"]["is_acceptable"] is True

    def test_report_is_available_after_run(self, client: TestClient) -> None:
        run_id = client.post(f"{API}/simulations", json=batch_payload(seed=11)).json()["run_id"]

        response = client.get(f"{API}/simulations/{run_id}")

        assert response.status_code == 200
        assert response.json()["run_id"] == run_id

    def test_timeseries_is_ordered_and_complete(self, client: TestClient) -> None:
        run_id = client.post(f"{API}/simulations", json=batch_payload(seed=12)).json()["run_id"]

        samples = client.get(f"{API}/simulations/{run_id}/timeseries").json()

        assert len(samples) > 1
        timestamps = [sample["timestamp"] for sample in samples]
        assert timestamps == sorted(timestamps)
        assert samples[0]["timestamp"].startswith(WINTER_START.date().isoformat())

    def test_export_returns_csv_attachment(self, client: TestClient) -> None:
        run_id = client.post(f"{API}/simulations", json=batch_payload(seed=13)).json()["run_id"]

        response = client.get(f"{API}/simulations/{run_id}/export")

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        assert "attachment" in response.headers["content-disposition"]
        header = response.text.splitlines()[0]
        assert "timestamp" in header

    def test_history_lists_newest_first(self, client: TestClient) -> None:
        client.post(f"{API}/simulations", json=batch_payload(seed=14))

        response = client.get(f"{API}/simulations", params={"limit": 5})

        assert response.status_code == 200
        runs = response.json()
        assert len(runs) <= 5
        created = [item["created_at"] for item in runs]
        assert created == sorted(created, reverse=True)

    def test_run_can_be_deleted(self, client: TestClient) -> None:
        run_id = client.post(f"{API}/simulations", json=batch_payload(seed=15)).json()["run_id"]

        deleted = client.delete(f"{API}/simulations/{run_id}")

        assert deleted.status_code == 204
        assert client.get(f"{API}/simulations/{run_id}").status_code == 404
        assert client.delete(f"{API}/simulations/{run_id}").status_code == 404

    def test_unknown_run_returns_404(self, client: TestClient) -> None:
        assert client.get(f"{API}/simulations/nie-istnieje").status_code == 404
        assert client.get(f"{API}/simulations/nie-istnieje/status").status_code == 404
        assert client.get(f"{API}/simulations/nie-istnieje/timeseries").status_code == 404

    def test_invalid_request_is_rejected(self, client: TestClient) -> None:
        response = client.post(f"{API}/simulations", json=batch_payload(days=0))

        assert response.status_code == 422

    def test_unknown_scenario_in_request_returns_404(self, client: TestClient) -> None:
        response = client.post(f"{API}/simulations", json=batch_payload(scenario_id="brak"))

        assert response.status_code == 404

    def test_report_records_the_chosen_comfort_band(self, client: TestClient) -> None:
        response = client.post(
            f"{API}/simulations",
            json=batch_payload(seed=16, comfort_min_c=21.0, comfort_max_c=25.5),
        )

        assert response.status_code == 201
        report = response.json()["report"]
        assert (report["comfort_min_c"], report["comfort_max_c"]) == (21.0, 25.5)

    def test_too_narrow_comfort_band_is_rejected(self, client: TestClient) -> None:
        response = client.post(
            f"{API}/simulations",
            json=batch_payload(comfort_min_c=22.0, comfort_max_c=23.0),
        )

        assert response.status_code == 422
        assert "co najmniej" in str(response.json()["detail"])


class TestComparisons:
    @pytest.fixture(scope="class")
    def comparison(self, client: TestClient) -> dict[str, object]:
        response = client.post(
            f"{API}/comparisons",
            json={
                "scenario_id": "default",
                "start": WINTER_START.isoformat(),
                "days": 1.0,
                "seed": 3,
                "allow_network": False,
            },
        )
        assert response.status_code == 201
        payload: dict[str, object] = response.json()
        return payload

    def test_comparison_contains_both_runs(self, comparison: dict[str, object]) -> None:
        baseline = comparison["baseline"]
        optimized = comparison["optimized"]
        assert isinstance(baseline, dict) and isinstance(optimized, dict)

        assert baseline["strategy"] == BASELINE
        assert optimized["strategy"] == OPTIMIZED
        assert baseline["seed"] == optimized["seed"]
        assert baseline["start"] == optimized["start"]

    def test_savings_are_reported(self, comparison: dict[str, object]) -> None:
        savings = comparison["savings"]
        assert isinstance(savings, dict)

        assert savings["cost_saving_pln"] > 0.0
        assert savings["annual_saving_pln"] > savings["monthly_saving_pln"]
        assert comparison["comparable"] is True

    def test_comparison_can_be_read_back(
        self, client: TestClient, comparison: dict[str, object]
    ) -> None:
        comparison_id = comparison["comparison_id"]

        response = client.get(f"{API}/comparisons/{comparison_id}")

        assert response.status_code == 200
        assert response.json()["comparison_id"] == comparison_id

    def test_comparison_export_is_csv(
        self, client: TestClient, comparison: dict[str, object]
    ) -> None:
        response = client.get(f"{API}/comparisons/{comparison['comparison_id']}/export")

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")

    def test_comparison_history_is_listed(
        self, client: TestClient, comparison: dict[str, object]
    ) -> None:
        response = client.get(f"{API}/comparisons", params={"limit": 10})

        assert response.status_code == 200
        assert any(item["id"] == comparison["comparison_id"] for item in response.json())

    def test_unknown_comparison_returns_404(self, client: TestClient) -> None:
        assert client.get(f"{API}/comparisons/nie-istnieje").status_code == 404


class TestLiveRunAndTelemetry:
    """Przebieg na zywo z bardzo malym tempem, zatrzymywany recznie przez test."""

    @pytest.fixture
    def live_run_id(self, client: TestClient) -> Iterator[str]:
        response = client.post(
            f"{API}/simulations",
            json=batch_payload(
                mode="live",
                days=1.0,
                seed=21,
                speed_minutes_per_second=3600,
            ),
        )
        assert response.status_code == 201
        payload = response.json()
        assert payload["mode"] == "live"
        assert payload["websocket_url"] == f"/ws/simulations/{payload['run_id']}"

        yield str(payload["run_id"])

        client.post(f"{API}/simulations/{payload['run_id']}/stop")

    def test_live_run_reports_progress(self, client: TestClient, live_run_id: str) -> None:
        response = client.get(f"{API}/simulations/{live_run_id}/status")

        assert response.status_code == 200
        view = response.json()
        assert view["run_id"] == live_run_id
        assert 0.0 <= view["progress"] <= 1.0
        assert view["scenario_id"] == "default"

    def test_live_run_is_listed(self, client: TestClient, live_run_id: str) -> None:
        response = client.get(f"{API}/simulations/live")

        assert response.status_code == 200
        assert any(item["run_id"] == live_run_id for item in response.json())

    def test_speed_can_be_changed(self, client: TestClient, live_run_id: str) -> None:
        response = client.post(
            f"{API}/simulations/{live_run_id}/speed", json={"minutes_per_second": 120}
        )

        assert response.status_code == 200
        assert response.json()["speed_minutes_per_second"] == pytest.approx(120.0)

    def test_invalid_speed_is_rejected(self, client: TestClient, live_run_id: str) -> None:
        response = client.post(
            f"{API}/simulations/{live_run_id}/speed", json={"minutes_per_second": 0}
        )

        assert response.status_code == 422

    def test_manual_command_reaches_device(self, client: TestClient, live_run_id: str) -> None:
        response = client.post(
            f"{API}/simulations/{live_run_id}/commands",
            json={"device_id": "blinds", "action": "set_position", "payload": {"position": 0.0}},
        )

        assert response.status_code == 204

    def test_command_for_unknown_device_returns_404(
        self, client: TestClient, live_run_id: str
    ) -> None:
        response = client.post(
            f"{API}/simulations/{live_run_id}/commands",
            json={"device_id": "nie-ma", "action": "start", "payload": {}},
        )

        assert response.status_code == 404

    def test_stop_marks_run_as_stopped(self, client: TestClient, live_run_id: str) -> None:
        response = client.post(f"{API}/simulations/{live_run_id}/stop")

        assert response.status_code == 200
        assert response.json()["run_id"] == live_run_id

    def test_telemetry_sends_hello_and_answers_commands(
        self, client: TestClient, live_run_id: str
    ) -> None:
        with client.websocket_connect(f"/ws/simulations/{live_run_id}") as socket:
            hello = socket.receive_json()
            assert hello["type"] == "hello"
            assert hello["run_id"] == live_run_id
            assert hello["devices"]

            socket.send_json({"type": "ping"})
            assert _next_frame(socket, "pong")["type"] == "pong"

            socket.send_json({"type": "speed", "minutes_per_second": 600})
            speed_ack = _next_frame(socket, "ack")
            assert speed_ack["action"] == "speed"
            assert speed_ack["minutes_per_second"] == pytest.approx(600.0)

            socket.send_json(
                {
                    "type": "command",
                    "device_id": "heat_pump",
                    "action": "set_setpoint",
                    "payload": {"setpoint_c": 21.0},
                }
            )
            assert _next_frame(socket, "ack")["action"] == "set_setpoint"

            socket.send_json({"type": "nieznany"})
            assert "Nieznany typ" in _next_frame(socket, "error")["message"]

    def test_telemetry_rejects_unknown_run(self, client: TestClient) -> None:
        from starlette.websockets import WebSocketDisconnect

        with (
            pytest.raises(WebSocketDisconnect) as error,
            client.websocket_connect("/ws/simulations/nie-istnieje") as socket,
        ):
            socket.receive_json()

        assert error.value.code == 4404


def _next_frame(socket: object, expected: str) -> dict[str, object]:
    """Pomija ramki telemetrii i zwraca pierwsza odpowiedz zadanego typu.

    Serwer rozglasza ramki ``tick`` niezaleznie od polecen klienta, wiec odpowiedz na
    komende moze byc poprzedzona dowolna ich liczba.
    """
    for _ in range(200):
        frame: dict[str, object] = socket.receive_json()  # type: ignore[attr-defined]
        if frame.get("type") == expected:
            return frame
    raise AssertionError(f"Nie otrzymano ramki typu {expected!r}")


def test_live_and_batch_share_the_same_window(client: TestClient) -> None:
    """Ten sam wniosek uruchomiony wsadowo i na zywo opisuje identyczne okno czasu."""
    payload = batch_payload(days=0.5, seed=31)
    batch = client.post(f"{API}/simulations", json=payload).json()
    live = client.post(f"{API}/simulations", json={**payload, "mode": "live"}).json()

    status = client.get(f"{API}/simulations/{live['run_id']}/status").json()
    client.post(f"{API}/simulations/{live['run_id']}/stop")

    assert status["start"] == batch["report"]["start"]
    expected_end = WINTER_START + timedelta(days=0.5)
    assert status["end"] == expected_end.isoformat()
