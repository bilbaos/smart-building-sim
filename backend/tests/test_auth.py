"""Konta, sesje, CSRF, limit prob logowania i sesja goscia.

Sesja goscia nie moze zostawic sladu w bazie - sprawdza to licznik wierszy wszystkich
tabel przed i po pelnym scenariuszu goscia (urzadzenie, budynek, przebieg, porownanie,
eksport).
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from conftest import (
    ADMIN_LOGIN,
    API,
    CSRF_HEADER,
    USER_PASSWORD,
    WINTER_START,
    start_session,
    unique_login,
)
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from test_catalog import HOUSE_DEVICES, USER_FRIDGE

from app.auth.errors import InvalidCredentialsError, RateLimitedError
from app.auth.passwords import (
    hash_password,
    login_problems,
    needs_rehash,
    normalize_login,
    password_problems,
    verify_password,
)
from app.auth.rate_limit import SlidingWindowLimiter
from app.core.config import Settings
from app.services.auth_service import AuthService
from app.storage.database import session_scope
from app.storage.models import Base


# ----------------------------------------------------------------------
# Polityka hasel i skroty
# ----------------------------------------------------------------------
class TestPasswordPolicy:
    def test_strong_password_is_accepted(self) -> None:
        assert password_problems(USER_PASSWORD, "jan.kowalski") == []

    @pytest.mark.parametrize(
        ("password", "fragment"),
        [
            ("Krotkie1!", "co najmniej 10"),
            ("tylkomalelitery", "grup"),
            ("Jan.Kowalski-2026", "loginu"),
            ("Password123!", "najczesciej"),
            ("Aa1!Aa1!Aa1!", "roznych"),
        ],
    )
    def test_weak_password_is_rejected(self, password: str, fragment: str) -> None:
        problems = password_problems(password, "jan.kowalski")

        assert any(fragment in problem for problem in problems), problems

    def test_login_is_normalized_and_validated(self) -> None:
        assert normalize_login("  Jan.Kowalski ") == "jan.kowalski"
        assert login_problems("jan.kowalski") == []
        assert login_problems("a") != []
        assert login_problems("zly login") != []

    def test_hash_is_salted_argon2(self) -> None:
        first, second = hash_password(USER_PASSWORD), hash_password(USER_PASSWORD)

        assert first.startswith("$argon2id$")
        assert first != second
        assert verify_password(first, USER_PASSWORD)
        assert not verify_password(first, USER_PASSWORD + "x")
        assert not verify_password(None, USER_PASSWORD)
        assert not needs_rehash(first)


class TestSlidingWindowLimiter:
    def test_limit_resets_after_window(self) -> None:
        now = [0.0]
        limiter = SlidingWindowLimiter(2, 60, clock=lambda: now[0])

        limiter.hit("k")
        limiter.hit("k")
        assert limiter.retry_after("k") == 60
        assert limiter.retry_after("inny") == 0

        now[0] = 61.0
        assert limiter.retry_after("k") == 0

    def test_reset_forgets_failures(self) -> None:
        limiter = SlidingWindowLimiter(1, 60)
        limiter.hit("k")

        limiter.reset("k")

        assert limiter.retry_after("k") == 0


class TestLoginRateLimit:
    def test_login_is_blocked_after_repeated_failures(self, client: TestClient) -> None:
        service = AuthService(Settings(login_max_failures=3, login_window_seconds=600))
        login = unique_login("limit")
        service.register(login, USER_PASSWORD, "10.0.0.1")

        for _ in range(3):
            with pytest.raises(InvalidCredentialsError):
                service.login(login, "Zle-Haslo-Testowe-9", "10.0.0.1")

        # Po przekroczeniu limitu nawet poprawne haslo jest odrzucane.
        with pytest.raises(RateLimitedError) as blocked:
            service.login(login, USER_PASSWORD, "10.0.0.1")
        assert blocked.value.retry_after_s > 0

    def test_successful_login_resets_the_counter(self, client: TestClient) -> None:
        service = AuthService(Settings(login_max_failures=2, login_window_seconds=600))
        login = unique_login("limit")
        service.register(login, USER_PASSWORD, "10.0.0.2")

        with pytest.raises(InvalidCredentialsError):
            service.login(login, "Zle-Haslo-Testowe-9", "10.0.0.2")
        service.login(login, USER_PASSWORD, "10.0.0.2")

        with pytest.raises(InvalidCredentialsError):
            service.login(login, "Zle-Haslo-Testowe-9", "10.0.0.2")

    def test_api_answers_429_with_retry_after(
        self, new_client: Callable[[], TestClient], make_user: Callable[[], TestClient]
    ) -> None:
        login = make_user().get(f"{API}/auth/me").json()["login"]
        anonymous = new_client()
        headers = {CSRF_HEADER: "nowa"}
        wrong = {"login": login, "password": "Zle-Haslo-Testowe-9"}

        codes = [
            anonymous.post(f"{API}/auth/login", json=wrong, headers=headers).status_code
            for _ in range(5)
        ]
        blocked = anonymous.post(
            f"{API}/auth/login", json={**wrong, "password": USER_PASSWORD}, headers=headers
        )

        assert codes == [401] * 5
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) > 0


# ----------------------------------------------------------------------
# Rejestracja, logowanie, wylogowanie
# ----------------------------------------------------------------------
class TestAccounts:
    def test_register_sets_httponly_session_cookie(
        self, new_client: Callable[[], TestClient]
    ) -> None:
        anonymous = new_client()
        login = unique_login()

        response = anonymous.post(
            f"{API}/auth/register",
            json={"login": login, "password": USER_PASSWORD},
            headers={CSRF_HEADER: "nowa"},
        )

        assert response.status_code == 201
        assert response.json()["role"] == "user"
        assert response.json()["csrf_token"]
        cookie = response.headers["set-cookie"].lower()
        assert "sbs_session=" in cookie
        assert "httponly" in cookie
        assert "samesite=lax" in cookie
        assert "max-age=" in cookie

    def test_weak_password_and_duplicate_login_are_rejected(
        self, new_client: Callable[[], TestClient]
    ) -> None:
        anonymous = new_client()
        headers = {CSRF_HEADER: "nowa"}
        login = unique_login()

        weak = anonymous.post(
            f"{API}/auth/register", json={"login": login, "password": "haslo"}, headers=headers
        )
        anonymous.post(
            f"{API}/auth/register",
            json={"login": login, "password": USER_PASSWORD},
            headers=headers,
        )
        duplicate = new_client().post(
            f"{API}/auth/register",
            json={"login": login.upper(), "password": USER_PASSWORD},
            headers=headers,
        )

        assert weak.status_code == 422
        assert duplicate.status_code == 409

    def test_wrong_password_gives_generic_401(self, new_client: Callable[[], TestClient]) -> None:
        headers = {CSRF_HEADER: "nowa"}
        wrong_password = new_client().post(
            f"{API}/auth/login",
            json={"login": ADMIN_LOGIN, "password": "Zle-Haslo-Testowe-9"},
            headers=headers,
        )
        unknown_login = new_client().post(
            f"{API}/auth/login",
            json={"login": unique_login("brak"), "password": "Zle-Haslo-Testowe-9"},
            headers=headers,
        )

        assert wrong_password.status_code == unknown_login.status_code == 401
        assert wrong_password.json() == unknown_login.json()

    def test_admin_logs_in_with_admin_role(self, admin_client: TestClient) -> None:
        me = admin_client.get(f"{API}/auth/me").json()

        assert me["role"] == "admin"
        assert me["login"] == ADMIN_LOGIN

    def test_logout_invalidates_the_session(self, make_user: Callable[[], TestClient]) -> None:
        user = make_user()
        stolen_cookie = dict(user.cookies)

        assert user.post(f"{API}/auth/logout").status_code == 204

        assert user.get(f"{API}/auth/me").status_code == 401
        replay = TestClient(user.app, cookies=stolen_cookie)
        assert replay.get(f"{API}/scenarios").status_code == 401

    def test_api_requires_a_session(self, new_client: Callable[[], TestClient]) -> None:
        anonymous = new_client()

        assert anonymous.get(f"{API}/scenarios").status_code == 401
        assert anonymous.get(f"{API}/simulations").status_code == 401
        assert anonymous.get(f"{API}/admin/users").status_code == 401
        assert anonymous.get("/health").status_code == 200


class TestCsrf:
    def test_state_change_without_token_is_rejected(
        self, make_user: Callable[[], TestClient]
    ) -> None:
        user = make_user()
        token = user.headers.pop(CSRF_HEADER)

        missing = user.post(f"{API}/catalog/devices", json=USER_FRIDGE)
        forged = user.post(
            f"{API}/catalog/devices", json=USER_FRIDGE, headers={CSRF_HEADER: "falszywy"}
        )
        valid = user.post(f"{API}/catalog/devices", json=USER_FRIDGE, headers={CSRF_HEADER: token})

        assert missing.status_code == 403
        assert forged.status_code == 403
        assert valid.status_code == 201
        # Odczyty nie wymagaja tokenu.
        assert user.get(f"{API}/catalog/devices").status_code == 200

    def test_token_is_bound_to_the_session(self, make_user: Callable[[], TestClient]) -> None:
        first, second = make_user(), make_user()

        response = first.post(
            f"{API}/catalog/devices",
            json=USER_FRIDGE,
            headers={CSRF_HEADER: second.headers[CSRF_HEADER]},
        )

        assert response.status_code == 403

    def test_session_endpoints_require_the_header(
        self, new_client: Callable[[], TestClient]
    ) -> None:
        anonymous = new_client()

        guest = anonymous.post(f"{API}/auth/guest")
        login = anonymous.post(
            f"{API}/auth/login", json={"login": ADMIN_LOGIN, "password": "cokolwiek"}
        )

        assert guest.status_code == 403
        assert login.status_code == 403
        assert "set-cookie" not in guest.headers


# ----------------------------------------------------------------------
# Gosc
# ----------------------------------------------------------------------
def _row_counts() -> dict[str, int]:
    with session_scope() as session:
        return {
            table.name: session.scalar(select(func.count()).select_from(table)) or 0
            for table in Base.metadata.sorted_tables
        }


def _draft(devices: dict[str, str]) -> dict[str, object]:
    return {
        "name": "Dom goscia",
        "kind": "house",
        "floor_area_m2": 110.0,
        "insulation": "new",
        "residents": 2,
        "devices": devices,
    }


class TestGuest:
    def test_guest_session_cookie_expires_with_the_browser(
        self, new_client: Callable[[], TestClient]
    ) -> None:
        anonymous = new_client()

        response = anonymous.post(f"{API}/auth/guest", headers={CSRF_HEADER: "nowa"})

        assert response.status_code == 201
        assert response.json()["role"] == "guest"
        assert response.json()["login"] is None
        assert "max-age" not in response.headers["set-cookie"].lower()

    def test_full_guest_workflow_writes_nothing_to_the_database(
        self, make_guest: Callable[[], TestClient]
    ) -> None:
        before = _row_counts()
        guest = make_guest()

        device = guest.post(f"{API}/catalog/devices", json=USER_FRIDGE)
        assert device.status_code == 201
        fridge = device.json()["id"]
        assert any(item["id"] == fridge for item in guest.get(f"{API}/catalog/devices").json())

        building = guest.post(
            f"{API}/buildings", json=_draft({**HOUSE_DEVICES, "refrigerator": fridge})
        )
        assert building.status_code == 201
        building_id = building.json()["id"]

        run = guest.post(
            f"{API}/simulations",
            json={
                "scenario_id": building_id,
                "start": WINTER_START.isoformat(),
                "days": 0.25,
                "allow_network": False,
            },
        )
        assert run.status_code == 201
        run_id = run.json()["run_id"]

        comparison = guest.post(
            f"{API}/comparisons",
            json={
                "scenario_id": "default",
                "start": WINTER_START.isoformat(),
                "days": 0.25,
                "allow_network": False,
            },
        )
        assert comparison.status_code == 201
        comparison_id = comparison.json()["comparison_id"]

        # Jedyna trwalosc goscia: lokalny eksport wynikow.
        csv = guest.get(f"{API}/simulations/{run_id}/export")
        json_export = guest.get(f"{API}/simulations/{run_id}/export", params={"format": "json"})
        comparison_csv = guest.get(f"{API}/comparisons/{comparison_id}/export")
        comparison_json = guest.get(
            f"{API}/comparisons/{comparison_id}/export", params={"format": "json"}
        )
        assert csv.status_code == 200 and "timestamp" in csv.text.splitlines()[0]
        assert json_export.status_code == 200 and json_export.json()
        assert comparison_csv.status_code == 200
        assert comparison_json.json()["comparison_id"] == comparison_id
        assert "attachment" in json_export.headers["content-disposition"]

        assert guest.get(f"{API}/simulations/{run_id}").status_code == 200
        assert guest.get(f"{API}/simulations/{run_id}/timeseries").json()

        assert _row_counts() == before

    def test_guest_has_no_history_or_admin_panel(self, guest_client: TestClient) -> None:
        assert guest_client.get(f"{API}/simulations").status_code == 403
        assert guest_client.get(f"{API}/comparisons").status_code == 403
        assert guest_client.get(f"{API}/admin/runs").status_code == 403

    def test_guest_sees_global_devices_and_default_buildings(
        self, guest_client: TestClient
    ) -> None:
        devices = guest_client.get(f"{API}/catalog/devices").json()
        scenarios = {item["id"] for item in guest_client.get(f"{API}/scenarios").json()}

        assert any(item["id"] == "bosch-wgh24409pl" for item in devices)
        assert {"default", "house_pv", "apartment"} <= scenarios

    def test_guests_are_isolated_from_each_other(
        self, make_guest: Callable[[], TestClient]
    ) -> None:
        owner, stranger = make_guest(), make_guest()
        fridge = owner.post(f"{API}/catalog/devices", json=USER_FRIDGE).json()["id"]
        run_id = owner.post(
            f"{API}/simulations",
            json={"start": WINTER_START.isoformat(), "days": 0.25, "allow_network": False},
        ).json()["run_id"]

        assert all(item["id"] != fridge for item in stranger.get(f"{API}/catalog/devices").json())
        assert stranger.delete(f"{API}/catalog/devices/{fridge}").status_code == 404
        assert stranger.get(f"{API}/simulations/{run_id}").status_code == 404
        assert stranger.get(f"{API}/simulations/{run_id}/export").status_code == 404

    def test_guest_cannot_submit_devices_for_approval(self, guest_client: TestClient) -> None:
        fridge = guest_client.post(f"{API}/catalog/devices", json=USER_FRIDGE).json()["id"]

        assert guest_client.post(f"{API}/catalog/devices/{fridge}/submit").status_code == 403

    def test_guest_data_disappears_after_logout(self, make_guest: Callable[[], TestClient]) -> None:
        guest = make_guest()
        cookies = dict(guest.cookies)
        guest.post(f"{API}/catalog/devices", json=USER_FRIDGE)

        assert guest.post(f"{API}/auth/logout").status_code == 204

        replay = TestClient(guest.app, cookies=cookies)
        assert replay.get(f"{API}/catalog/devices").status_code == 401
        fresh = TestClient(guest.app)
        start_session(fresh, "guest")
        names = [item["name"] for item in fresh.get(f"{API}/catalog/devices").json()]
        assert USER_FRIDGE["name"] not in names
