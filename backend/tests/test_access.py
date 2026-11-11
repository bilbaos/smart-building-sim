"""Autoryzacja: izolacja kont, przeplyw statusow urzadzen, wersje cennikow, usuwanie kont.

Zasada 404/403: cudzy albo nieistniejacy zasob daje 404 z identycznym komunikatem
(zgadniety identyfikator niczego nie zdradza); zasob widoczny, ale tylko do odczytu,
oraz funkcja innej roli daja 403.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from conftest import API, WINTER_START
from fastapi.testclient import TestClient
from test_catalog import HOUSE_DEVICES, USER_FRIDGE


def run_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "scenario_id": "default",
        "start": WINTER_START.isoformat(),
        "days": 0.25,
        "seed": 0,
        "allow_network": False,
    }
    payload.update(overrides)
    return payload


def draft(devices: dict[str, str] | None = None, name: str = "Dom testowy") -> dict[str, Any]:
    return {
        "name": name,
        "kind": "house",
        "floor_area_m2": 120.0,
        "insulation": "new",
        "residents": 2,
        "devices": devices or dict(HOUSE_DEVICES),
    }


def device_ids(client: TestClient) -> set[str]:
    return {item["id"] for item in client.get(f"{API}/catalog/devices").json()}


def add_fridge(client: TestClient, name: str = "Lodowka testowa XL") -> str:
    response = client.post(f"{API}/catalog/devices", json={**USER_FRIDGE, "name": name})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def me(client: TestClient) -> dict[str, Any]:
    payload: dict[str, Any] = client.get(f"{API}/auth/me").json()
    return payload


# ----------------------------------------------------------------------
# Izolacja danych miedzy kontami
# ----------------------------------------------------------------------
class TestIsolation:
    @pytest.fixture(scope="class")
    def owner_data(self, make_user: Callable[[], TestClient]) -> dict[str, Any]:
        owner = make_user()
        fridge = add_fridge(owner)
        building = owner.post(
            f"{API}/buildings", json=draft({**HOUSE_DEVICES, "refrigerator": fridge})
        ).json()["id"]
        run_id = owner.post(f"{API}/simulations", json=run_payload(scenario_id=building)).json()[
            "run_id"
        ]
        comparison_id = owner.post(f"{API}/comparisons", json=run_payload()).json()["comparison_id"]
        return {
            "client": owner,
            "fridge": fridge,
            "building": building,
            "run": run_id,
            "comparison": comparison_id,
        }

    @pytest.fixture(scope="class")
    def stranger(self, make_user: Callable[[], TestClient]) -> TestClient:
        return make_user()

    def test_owner_sees_own_resources(self, owner_data: dict[str, Any]) -> None:
        owner: TestClient = owner_data["client"]

        assert owner_data["fridge"] in device_ids(owner)
        scenarios = {item["id"] for item in owner.get(f"{API}/scenarios").json()}
        assert {owner_data["building"], "default", "house_pv", "apartment"} <= scenarios
        history = [item["id"] for item in owner.get(f"{API}/simulations").json()]
        assert owner_data["run"] in history

    def test_foreign_device_is_invisible(
        self, owner_data: dict[str, Any], stranger: TestClient
    ) -> None:
        fridge = owner_data["fridge"]

        assert fridge not in device_ids(stranger)
        update = {key: value for key, value in USER_FRIDGE.items() if key != "category"}
        assert stranger.put(f"{API}/catalog/devices/{fridge}", json=update).status_code == 404
        assert stranger.delete(f"{API}/catalog/devices/{fridge}").status_code == 404
        assert stranger.post(f"{API}/catalog/devices/{fridge}/submit").status_code == 404

    def test_foreign_device_cannot_be_used_in_a_building(
        self, owner_data: dict[str, Any], stranger: TestClient
    ) -> None:
        devices = {**HOUSE_DEVICES, "refrigerator": owner_data["fridge"]}

        for path in ("/buildings", "/buildings/preview"):
            response = stranger.post(f"{API}{path}", json=draft(devices))
            assert response.status_code in (400, 404), response.text

    def test_foreign_building_is_invisible(
        self, owner_data: dict[str, Any], stranger: TestClient
    ) -> None:
        building = owner_data["building"]

        assert stranger.get(f"{API}/scenarios/{building}").status_code == 404
        assert stranger.put(f"{API}/buildings/{building}", json=draft()).status_code == 404
        assert stranger.delete(f"{API}/buildings/{building}").status_code == 404
        response = stranger.post(f"{API}/simulations", json=run_payload(scenario_id=building))
        assert response.status_code == 404

    def test_foreign_run_is_invisible(
        self, owner_data: dict[str, Any], stranger: TestClient
    ) -> None:
        run_id = owner_data["run"]

        for suffix in ("", "/timeseries", "/export", "/inputs"):
            assert stranger.get(f"{API}/simulations/{run_id}{suffix}").status_code == 404
        assert stranger.delete(f"{API}/simulations/{run_id}").status_code == 404
        assert run_id not in [item["id"] for item in stranger.get(f"{API}/simulations").json()]

    def test_foreign_and_missing_runs_look_the_same(
        self, owner_data: dict[str, Any], stranger: TestClient
    ) -> None:
        run_id = owner_data["run"]
        missing_id = "0" * len(run_id)

        foreign = stranger.get(f"{API}/simulations/{run_id}")
        missing = stranger.get(f"{API}/simulations/{missing_id}")

        assert foreign.status_code == missing.status_code == 404
        assert foreign.json()["detail"].replace(run_id, "?") == missing.json()["detail"].replace(
            missing_id, "?"
        )

    def test_foreign_comparison_is_invisible(
        self, owner_data: dict[str, Any], stranger: TestClient
    ) -> None:
        comparison_id = owner_data["comparison"]

        assert stranger.get(f"{API}/comparisons/{comparison_id}").status_code == 404
        assert stranger.get(f"{API}/comparisons/{comparison_id}/export").status_code == 404
        listed = [item["id"] for item in stranger.get(f"{API}/comparisons").json()]
        assert comparison_id not in listed

    def test_default_resources_are_read_only(self, stranger: TestClient) -> None:
        assert stranger.put(f"{API}/buildings/default", json=draft()).status_code == 403
        assert stranger.delete(f"{API}/buildings/default").status_code == 403
        assert stranger.delete(f"{API}/catalog/devices/bosch-wgh24409pl").status_code == 403

    def test_admin_reads_any_run_but_history_stays_own(
        self, owner_data: dict[str, Any], admin_client: TestClient
    ) -> None:
        run_id = owner_data["run"]
        owner_login = me(owner_data["client"])["login"]

        assert admin_client.get(f"{API}/simulations/{run_id}").status_code == 200
        own_history = [item["id"] for item in admin_client.get(f"{API}/simulations").json()]
        assert run_id not in own_history
        all_runs = {
            item["id"]: item
            for item in admin_client.get(f"{API}/admin/runs", params={"limit": 1000}).json()
        }
        assert all_runs[run_id]["owner_login"] == owner_login

    def test_admin_sees_private_devices_with_owner(
        self, owner_data: dict[str, Any], admin_client: TestClient
    ) -> None:
        devices = {item["id"]: item for item in admin_client.get(f"{API}/admin/devices").json()}

        fridge = devices[owner_data["fridge"]]
        assert fridge["status"] == "private"
        assert fridge["owner_login"] == me(owner_data["client"])["login"]
        # Prywatne urzadzenie uzytkownika nie trafia do katalogu administratora.
        assert owner_data["fridge"] not in device_ids(admin_client)

    def test_admin_panel_requires_admin_role(self, stranger: TestClient) -> None:
        for path in ("/admin/users", "/admin/devices", "/admin/runs", "/admin/comparisons"):
            assert stranger.get(f"{API}{path}").status_code == 403
        assert stranger.delete(f"{API}/admin/users/1").status_code == 403
        assert stranger.post(f"{API}/admin/devices/bosch-wgh24409pl/revoke").status_code == 403


class TestLiveRunIsolation:
    def test_foreign_live_run_is_invisible(
        self, client: TestClient, make_user: Callable[[], TestClient]
    ) -> None:
        stranger = make_user()
        live = client.post(
            f"{API}/simulations",
            json=run_payload(mode="live", days=1.0, speed_minutes_per_second=60),
        ).json()["run_id"]
        try:
            assert stranger.get(f"{API}/simulations/{live}/status").status_code == 404
            assert stranger.post(f"{API}/simulations/{live}/stop").status_code == 404
            speed = stranger.post(
                f"{API}/simulations/{live}/speed", json={"minutes_per_second": 600}
            )
            assert speed.status_code == 404
            assert live not in [
                item["run_id"] for item in stranger.get(f"{API}/simulations/live").json()
            ]
            assert client.get(f"{API}/simulations/{live}/status").status_code == 200
        finally:
            client.post(f"{API}/simulations/{live}/stop")

    def test_websocket_requires_a_session(self, client: TestClient) -> None:
        from starlette.websockets import WebSocketDisconnect

        anonymous = TestClient(client.app)
        with (
            pytest.raises(WebSocketDisconnect) as error,
            anonymous.websocket_connect("/ws/simulations/cokolwiek") as socket,
        ):
            socket.receive_json()

        assert error.value.code == 4401


# ----------------------------------------------------------------------
# Przeplyw statusow urzadzen
# ----------------------------------------------------------------------
class TestDeviceReview:
    def test_full_review_cycle(
        self,
        make_user: Callable[[], TestClient],
        admin_client: TestClient,
    ) -> None:
        author, other = make_user(), make_user()
        fridge = add_fridge(author, "Lodowka do zatwierdzenia")

        submitted = author.post(f"{API}/catalog/devices/{fridge}/submit").json()
        assert submitted["status"] == "pending"
        withdrawn = author.post(f"{API}/catalog/devices/{fridge}/withdraw").json()
        assert withdrawn["status"] == "private"
        author.post(f"{API}/catalog/devices/{fridge}/submit")

        pending = [
            item["id"]
            for item in admin_client.get(
                f"{API}/admin/devices", params={"status": "pending"}
            ).json()
        ]
        assert fridge in pending

        rejected = admin_client.post(
            f"{API}/admin/devices/{fridge}/reject", json={"note": "Brak numeru EPREL w zrodle"}
        ).json()
        assert rejected["status"] == "rejected"
        assert rejected["review_note"] == "Brak numeru EPREL w zrodle"
        assert author.post(f"{API}/catalog/devices/{fridge}/submit").json()["status"] == "pending"

        approved = admin_client.post(f"{API}/admin/devices/{fridge}/approve").json()
        assert approved["status"] == "approved"
        assert approved["built_in"] is True
        assert approved["owner_login"] is None
        assert approved["author_login"] == me(author)["login"]

        # Globalne: widza je wszyscy, ale zmienia tylko administrator.
        assert fridge in device_ids(other)
        update = {"name": "Zmieniona", "values": USER_FRIDGE["values"]}
        assert author.put(f"{API}/catalog/devices/{fridge}", json=update).status_code == 403
        assert author.delete(f"{API}/catalog/devices/{fridge}").status_code == 403

        revoked = admin_client.post(f"{API}/admin/devices/{fridge}/revoke").json()
        assert revoked["status"] == "private"
        assert fridge not in device_ids(other)
        assert fridge in device_ids(author)

    def test_user_edit_resets_the_submission(self, make_user: Callable[[], TestClient]) -> None:
        user = make_user()
        fridge = add_fridge(user)
        user.post(f"{API}/catalog/devices/{fridge}/submit")

        update = {"name": "Lodowka poprawiona", "values": {"annual_energy_kwh": 140.0}}
        edited = user.put(f"{API}/catalog/devices/{fridge}", json=update)

        assert edited.status_code == 200
        assert edited.json()["status"] == "private"
        assert edited.json()["values"]["annual_energy_kwh"] == 140.0

    def test_invalid_transitions_are_refused(
        self, make_user: Callable[[], TestClient], admin_client: TestClient
    ) -> None:
        user = make_user()
        fridge = add_fridge(user)

        assert admin_client.post(f"{API}/admin/devices/{fridge}/approve").status_code == 403
        assert user.post(f"{API}/catalog/devices/{fridge}/withdraw").status_code == 403
        user.post(f"{API}/catalog/devices/{fridge}/submit")
        assert user.post(f"{API}/catalog/devices/{fridge}/submit").status_code == 403
        assert admin_client.post(f"{API}/admin/devices/{fridge}/revoke").status_code == 403
        assert admin_client.post(f"{API}/admin/devices/brak-takiego/approve").status_code == 404
        assert admin_client.post(f"{API}/admin/devices/{fridge}/zatwierdz").status_code == 422

    def test_revoke_is_refused_while_others_use_the_device(
        self, make_user: Callable[[], TestClient], admin_client: TestClient
    ) -> None:
        author, other = make_user(), make_user()
        fridge = add_fridge(author, "Lodowka wspolna")
        author.post(f"{API}/catalog/devices/{fridge}/submit")
        admin_client.post(f"{API}/admin/devices/{fridge}/approve")
        building = other.post(
            f"{API}/buildings", json=draft({**HOUSE_DEVICES, "refrigerator": fridge})
        )
        assert building.status_code == 201

        revoke = admin_client.post(f"{API}/admin/devices/{fridge}/revoke")

        assert revoke.status_code == 409
        assert building.json()["id"] in revoke.json()["detail"]

    def test_system_device_cannot_be_revoked(self, admin_client: TestClient) -> None:
        response = admin_client.post(f"{API}/admin/devices/samsung-rb38c7agws9/revoke")

        assert response.status_code == 403

    def test_admin_device_is_global_immediately(
        self, admin_client: TestClient, make_user: Callable[[], TestClient]
    ) -> None:
        created = admin_client.post(
            f"{API}/catalog/devices", json={**USER_FRIDGE, "name": "Lodowka administratora"}
        ).json()

        assert created["status"] == "approved"
        assert created["built_in"] is True
        assert created["id"] in device_ids(make_user())


# ----------------------------------------------------------------------
# Wersje cennikow
# ----------------------------------------------------------------------
TARIFF = "pge_g12w"


@pytest.fixture
def original_tariff(admin_client: TestClient) -> Iterator[dict[str, Any]]:
    """Po tescie przywraca stawki z pliku (jako kolejna wersja) - inne moduly ich oczekuja."""
    definition: dict[str, Any] = admin_client.get(f"{API}/tariffs/{TARIFF}").json()
    yield copy.deepcopy(definition)
    current = admin_client.get(f"{API}/tariffs/{TARIFF}").json()
    if current != definition:
        restored = admin_client.post(
            f"{API}/admin/tariffs/{TARIFF}/versions",
            json={"definition": definition, "note": "Przywrocenie stawek po tescie"},
        )
        assert restored.status_code == 201, restored.text


class TestTariffVersions:
    def test_new_version_does_not_change_old_runs(
        self, client: TestClient, admin_client: TestClient, original_tariff: dict[str, Any]
    ) -> None:
        old_run = client.post(f"{API}/simulations", json=run_payload(tariff_id=TARIFF)).json()
        old_report = old_run["report"]
        old_version = client.get(f"{API}/simulations/{old_run['run_id']}/inputs").json()

        changed = copy.deepcopy(original_tariff)
        changed["price_sets"]["standard"]["rates"]["night"]["energy"] *= 2
        published = admin_client.post(
            f"{API}/admin/tariffs/{TARIFF}/versions",
            json={"definition": changed, "note": "Podwyzka strefy nocnej"},
        )
        assert published.status_code == 201, published.text
        new_version = published.json()["version"]
        assert new_version == old_version["tariff_version"] + 1
        assert published.json()["created_by"] == "admin"

        tariffs = {item["id"]: item for item in client.get(f"{API}/tariffs").json()}
        assert tariffs[TARIFF]["version"] == new_version

        new_run = client.post(f"{API}/simulations", json=run_payload(tariff_id=TARIFF)).json()
        assert new_run["report"]["cost"]["total_pln"] > old_report["cost"]["total_pln"]

        # Stary przebieg: ten sam raport i odwolanie do starej wersji cennika.
        stored = client.get(f"{API}/simulations/{old_run['run_id']}").json()
        assert stored["cost"]["total_pln"] == pytest.approx(old_report["cost"]["total_pln"])
        inputs = client.get(f"{API}/simulations/{old_run['run_id']}/inputs").json()
        assert inputs["tariff_version"] == old_version["tariff_version"]
        assert inputs["tariff_definition"] == original_tariff
        history = {item["id"]: item for item in client.get(f"{API}/simulations").json()}
        assert history[old_run["run_id"]]["tariff_version"] == old_version["tariff_version"]
        assert history[new_run["run_id"]]["tariff_version"] == new_version

        versions = client.get(f"{API}/tariffs/{TARIFF}/versions").json()
        assert [item["version"] for item in versions][:2] == [
            new_version,
            old_version["tariff_version"],
        ]
        first = client.get(f"{API}/tariffs/{TARIFF}/versions/{old_version['tariff_version']}")
        assert first.json() == original_tariff

    def test_identical_or_mismatched_definition_is_rejected(
        self, admin_client: TestClient, original_tariff: dict[str, Any]
    ) -> None:
        same = admin_client.post(
            f"{API}/admin/tariffs/{TARIFF}/versions", json={"definition": original_tariff}
        )
        other_id = admin_client.post(
            f"{API}/admin/tariffs/tauron_g13s/versions", json={"definition": original_tariff}
        )
        unknown = admin_client.post(
            f"{API}/admin/tariffs/nie-ma-takiej/versions",
            json={"definition": {**original_tariff, "id": "nie-ma-takiej"}},
        )

        assert same.status_code == 422
        assert other_id.status_code == 422
        assert unknown.status_code == 404

    def test_only_admin_publishes_prices(
        self, client: TestClient, original_tariff: dict[str, Any]
    ) -> None:
        response = client.post(
            f"{API}/admin/tariffs/{TARIFF}/versions", json={"definition": original_tariff}
        )

        assert response.status_code == 403


# ----------------------------------------------------------------------
# Usuwanie kont
# ----------------------------------------------------------------------
class TestUserDeletion:
    def test_delete_cascades_private_data_and_keeps_global_devices(
        self,
        make_user: Callable[[], TestClient],
        admin_client: TestClient,
    ) -> None:
        doomed, neighbour = make_user(), make_user()
        account = me(doomed)
        private = add_fridge(doomed, "Lodowka prywatna")
        shared = add_fridge(doomed, "Lodowka zatwierdzona")
        doomed.post(f"{API}/catalog/devices/{shared}/submit")
        admin_client.post(f"{API}/admin/devices/{shared}/approve")
        building = doomed.post(
            f"{API}/buildings", json=draft({**HOUSE_DEVICES, "refrigerator": private})
        ).json()["id"]
        neighbour_building = neighbour.post(
            f"{API}/buildings", json=draft({**HOUSE_DEVICES, "refrigerator": shared})
        )
        assert neighbour_building.status_code == 201
        run_id = doomed.post(f"{API}/simulations", json=run_payload(scenario_id=building)).json()[
            "run_id"
        ]
        comparison = doomed.post(f"{API}/comparisons", json=run_payload()).json()

        users = {item["id"]: item for item in admin_client.get(f"{API}/admin/users").json()}
        assert users[account["user_id"]]["devices"] == 1
        assert users[account["user_id"]]["runs"] == 3

        deleted = admin_client.delete(f"{API}/admin/users/{account['user_id']}")

        assert deleted.status_code == 200
        assert deleted.json() == {
            "login": account["login"],
            "private_devices": 1,
            "kept_global_devices": 1,
            "configurations": 1,
            "runs": 3,
            "comparisons": 1,
        }
        assert doomed.get(f"{API}/auth/me").status_code == 401
        assert admin_client.get(f"{API}/simulations/{run_id}").status_code == 404
        assert (
            admin_client.get(f"{API}/comparisons/{comparison['comparison_id']}").status_code == 404
        )
        devices = {item["id"]: item for item in admin_client.get(f"{API}/admin/devices").json()}
        assert private not in devices
        assert devices[shared]["status"] == "approved"
        assert devices[shared]["author_login"] is None
        # Budynek sasiada nadal sie sklada z zatwierdzonego urzadzenia.
        scenario = neighbour.get(f"{API}/scenarios/{neighbour_building.json()['id']}")
        assert scenario.status_code == 200
        assert account["user_id"] not in {
            item["id"] for item in admin_client.get(f"{API}/admin/users").json()
        }

    def test_admin_cannot_delete_himself(self, admin_client: TestClient) -> None:
        response = admin_client.delete(f"{API}/admin/users/{me(admin_client)['user_id']}")

        assert response.status_code == 403
        assert admin_client.get(f"{API}/auth/me").status_code == 200

    def test_missing_user_returns_404(self, admin_client: TestClient) -> None:
        assert admin_client.delete(f"{API}/admin/users/999999").status_code == 404
