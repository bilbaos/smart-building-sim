"""Testy katalogu urzadzen, przeliczen z certyfikatow, kreatora budynku i jego API.

Przeliczenia sa sprawdzane na wartosciach z dokumentow (etykieta, karta EN 14511),
a kreator na tym, ze standard sredni odtwarza budynki referencyjne i ze bledny dobor
urzadzen konczy sie czytelnym bledem, a nie cichym pominieciem.
"""

from __future__ import annotations

from typing import Any

import pytest
from conftest import WINTER_START  # katalog testow jest w sciezce importu pytest
from fastapi.testclient import TestClient

from app.catalog import converters
from app.catalog.catalog import DeviceCatalog
from app.catalog.composer import (
    BuildingKind,
    BuildingSpec,
    InsulationStandard,
    compose_scenario,
    describe_scenario,
)
from app.catalog.errors import BuildingCompositionError
from app.catalog.models import (
    COMMON_FIELDS,
    DEVICE_CLASSES,
    DeviceCategory,
    DHWTank,
    Dishwasher,
    ElectricVehicle,
    HeatPump,
    Refrigerator,
    RobotVacuum,
    TumbleDryer,
    Wallbox,
    WashingMachine,
    describe_categories,
    parse_device,
)
from app.services.catalog_service import make_id
from app.simulation.scenario import ScenarioConfig

API = "/api"

HOUSE_DEVICES: dict[str, str] = {
    "washing_machine": "bosch-wgh24409pl",
    "dishwasher": "bosch-sms6eci12e",
    "refrigerator": "samsung-rb38c7agws9",
    "heat_pump": "panasonic-tcap-9",
    "dhw_tank": "galmet-sgws-maxi-250",
}
APARTMENT_DEVICES: dict[str, str] = {
    "washing_machine": "bosch-wgh24409pl",
    "dhw_tank": "generic-dhw-150",
}


def house_spec(**overrides: Any) -> BuildingSpec:
    data: dict[str, Any] = {
        "id": "test-house",
        "name": "Dom testowy",
        "kind": "house",
        "floor_area_m2": 140.0,
        "residents": 3,
        "devices": dict(HOUSE_DEVICES),
    }
    data.update(overrides)
    return BuildingSpec.model_validate(data)


def apartment_spec(**overrides: Any) -> BuildingSpec:
    data: dict[str, Any] = {
        "id": "test-flat",
        "name": "Mieszkanie testowe",
        "kind": "apartment",
        "floor_area_m2": 62.0,
        "residents": 2,
        "devices": dict(APARTMENT_DEVICES),
    }
    data.update(overrides)
    return BuildingSpec.model_validate(data)


# ----------------------------------------------------------------------
# Przeliczenia z certyfikatow
# ----------------------------------------------------------------------
class TestConverters:
    @pytest.mark.parametrize(
        ("device_id", "kind"),
        [
            ("bosch-wgh24409pl", WashingMachine),
            ("bosch-wrb247cxpl", TumbleDryer),
            ("bosch-sms6eci12e", Dishwasher),
        ],
    )
    def test_appliance_cycle_matches_label(
        self, catalog: DeviceCatalog, device_id: str, kind: type[Any]
    ) -> None:
        device = catalog.get(device_id)
        assert isinstance(device, kind)

        config = converters.to_shiftable_config(device, device_id="washing_machine")

        assert len(config.phases) == 1
        assert config.duration_minutes == device.program_duration_min
        assert config.cycle_energy_kwh == pytest.approx(device.energy_per_100_cycles_kwh / 100)
        assert config.standby_kw == pytest.approx(device.standby_w / 1000)

    def test_carnot_fit_for_tcap_matches_datasheet(self, catalog: DeviceCatalog) -> None:
        heat_pump = catalog.get("panasonic-tcap-9")
        assert isinstance(heat_pump, HeatPump)

        efficiency = converters.fit_carnot_efficiency(converters.heat_pump_cop_points(heat_pump))

        assert efficiency == pytest.approx(0.436, abs=0.003)

    def test_carnot_fit_recovers_exact_efficiency(self) -> None:
        points = [(t, 0.45 * converters.carnot_cop(t, 35.0)) for t in (7.0, 2.0, -7.0)]

        assert converters.fit_carnot_efficiency(points) == pytest.approx(0.45)

    def test_heat_pump_config_uses_model_constants(self, catalog: DeviceCatalog) -> None:
        heat_pump = catalog.get("panasonic-tcap-9")
        assert isinstance(heat_pump, HeatPump)

        config = converters.to_heat_pump_config(heat_pump)

        assert (config.cop_min, config.cop_max) == (1.0, 8.0)
        assert config.supply_temp_c == 35.0
        assert config.min_thermal_kw == 5.4
        assert config.standby_kw == pytest.approx(0.009)
        assert config.max_thermal_at(-15.0) == pytest.approx(9.0)

    def test_missing_capacity_takes_warmer_point(self, catalog: DeviceCatalog) -> None:
        heat_pump = catalog.get("panasonic-tcap-9")
        assert isinstance(heat_pump, HeatPump)
        reduced = heat_pump.model_copy(
            update={"heating_kw_a2": 8.0, "heating_kw_am7": None, "heating_kw_am15": None}
        )

        points = converters.heat_pump_capacity_points(reduced)

        assert points == [(7.0, 9.0), (2.0, 8.0), (-7.0, 8.0)]

    def test_dhw_standing_loss_is_converted_per_kelvin(self, catalog: DeviceCatalog) -> None:
        tank = catalog.get("galmet-sgws-maxi-250")
        assert isinstance(tank, DHWTank)

        config = converters.to_dhw_config(tank)

        assert config.standing_loss_w_per_k == pytest.approx(46.0 / 45.0)
        assert config.heated_by_heat_pump

    def test_fridge_has_constant_average_power(self, catalog: DeviceCatalog) -> None:
        fridge = catalog.get("samsung-rb38c7agws9")
        assert isinstance(fridge, Refrigerator)

        assert converters.fridge_average_kw(fridge) == pytest.approx(87.0 / 8760.0)

    def test_ev_session_energy_follows_daily_distance(self, catalog: DeviceCatalog) -> None:
        vehicle = catalog.get("vw-id3-pro-58")
        wallbox = catalog.get("zaptec-go-2")
        assert isinstance(vehicle, ElectricVehicle)
        assert isinstance(wallbox, Wallbox)

        energy = converters.ev_session_energy_kwh(vehicle, 37.0)

        assert energy == pytest.approx(10.2, abs=0.05)
        assert converters.wallbox_min_power_kw(wallbox) == pytest.approx(4.14)

    def test_short_robot_cleaning_shortens_charging(self, catalog: DeviceCatalog) -> None:
        robot = catalog.get("irobot-roomba-combo-j7")
        assert isinstance(robot, RobotVacuum)

        config = converters.to_robot_config(robot, cleaning_minutes=45)

        cleaning, charging = config.phases
        assert (cleaning.minutes, charging.minutes) == (45, 90)
        charge_kwh = charging.power_kw * charging.minutes / 60
        assert charge_kwh == pytest.approx(0.0642 * 45 / 75 / 0.85)


# ----------------------------------------------------------------------
# Opis kategorii
# ----------------------------------------------------------------------
class TestCategories:
    def test_every_category_is_described(self) -> None:
        described = {item.category for item in describe_categories()}

        assert described == set(DeviceCategory)

    def test_description_matches_model_fields(self) -> None:
        for description in describe_categories():
            model = DEVICE_CLASSES[description.category]
            expected = [key for key in model.model_fields if key not in COMMON_FIELDS]
            assert [field.key for field in description.fields] == expected
            for field in description.fields:
                assert field.label and field.source, f"{description.category}.{field.key}"

    def test_ranges_and_choices_are_exposed(self) -> None:
        tank = next(item for item in describe_categories() if item.category == "dhw_tank")
        fields = {field.key: field for field in tank.fields}

        assert fields["volume_l"].minimum == 10.0
        assert fields["volume_l"].unit == "l"
        assert [option.value for option in fields["heating"].options] == [
            "heat_pump",
            "electric",
        ]

    def test_out_of_range_value_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            parse_device(
                {"category": "refrigerator", "id": "zla", "name": "Zla", "annual_energy_kwh": -1}
            )

    def test_make_id_is_ascii_and_unique(self) -> None:
        assert make_id("Pompa ciepła Żółta 9 kW", []) == "pompa-ciepla-zolta-9-kw"
        assert make_id("Dom", ["dom"]) == "dom-2"


# ----------------------------------------------------------------------
# Kreator budynku
# ----------------------------------------------------------------------
class TestComposer:
    def test_medium_house_reproduces_reference_building(self, catalog: DeviceCatalog) -> None:
        building = compose_scenario(house_spec(), catalog).building

        assert building.heat_loss_kw_per_k == pytest.approx(0.22)
        assert building.ventilation_kw_per_k == pytest.approx(0.05)
        assert building.thermal_capacity_kwh_per_k == pytest.approx(12.0)
        assert building.window_area_m2 == pytest.approx(22.0)

    def test_medium_apartment_reproduces_reference(self, catalog: DeviceCatalog) -> None:
        building = compose_scenario(apartment_spec(), catalog).building

        assert building.heat_loss_kw_per_k == pytest.approx(0.09)
        assert building.ventilation_kw_per_k == pytest.approx(0.03)
        assert building.thermal_capacity_kwh_per_k == pytest.approx(6.5)
        assert building.window_area_m2 == pytest.approx(9.0)

    def test_insulation_standard_orders_heat_loss(self, catalog: DeviceCatalog) -> None:
        losses = [
            compose_scenario(house_spec(insulation=standard), catalog).building.heat_loss_kw_per_k
            for standard in (
                InsulationStandard.OLD,
                InsulationStandard.MEDIUM,
                InsulationStandard.NEW,
            )
        ]

        assert losses[0] > losses[1] > losses[2]

    def test_household_follows_residents(self, catalog: DeviceCatalog) -> None:
        scenario = compose_scenario(house_spec(residents=4), catalog)

        assert scenario.household.daily_hot_water_l == pytest.approx(4 * 53.0)
        rules = {rule.device_id: rule.runs_per_week for rule in scenario.requests.appliances}
        assert rules["washing_machine"] == 5.0
        assert rules["dishwasher"] == 6.0
        assert scenario.devices.base_load.fridge_duty_cycle == 1.0

    def test_settings_override_default_cycles(self, catalog: DeviceCatalog) -> None:
        spec = house_spec(settings={"washing_runs_per_week": 2.0})

        rules = {
            rule.device_id: rule for rule in compose_scenario(spec, catalog).requests.appliances
        }

        assert rules["washing_machine"].runs_per_week == 2.0

    def test_grid_limit_defaults_by_kind(self, catalog: DeviceCatalog) -> None:
        assert compose_scenario(house_spec(), catalog).grid.connection_limit_kw == 11.0
        assert compose_scenario(apartment_spec(), catalog).grid.connection_limit_kw == 7.0
        custom = compose_scenario(house_spec(grid_limit_kw=14.0), catalog)
        assert custom.grid.connection_limit_kw == 14.0

    def test_apartment_uses_district_heating(self, catalog: DeviceCatalog) -> None:
        devices = compose_scenario(apartment_spec(), catalog).devices

        assert devices.district_heating.enabled
        assert devices.district_heating.max_thermal_kw > 4.0
        assert not devices.heat_pump.enabled
        assert not devices.dhw.heated_by_heat_pump

    def test_wallbox_standby_enters_base_load(self, catalog: DeviceCatalog) -> None:
        without = compose_scenario(house_spec(), catalog).devices.base_load.always_on_kw
        devices = {**HOUSE_DEVICES, "wallbox": "zaptec-go-2", "electric_vehicle": "vw-id3-pro-58"}

        scenario = compose_scenario(house_spec(devices=devices), catalog)

        assert scenario.devices.base_load.always_on_kw == pytest.approx(without + 0.0025)
        assert scenario.charger("ev_charger").max_power_kw == 11.0

    @pytest.mark.parametrize(
        ("spec_factory", "message"),
        [
            (lambda: house_spec(devices={"dhw_tank": "galmet-sgws-maxi-250"}), "heat_pump"),
            (
                lambda: house_spec(devices={**HOUSE_DEVICES, "dhw_tank": "generic-dhw-150"}),
                "pompa ciepla",
            ),
            (
                lambda: apartment_spec(
                    devices={**APARTMENT_DEVICES, "heat_pump": "panasonic-tcap-9"}
                ),
                "heat_pump",
            ),
            (
                lambda: apartment_spec(
                    devices={**APARTMENT_DEVICES, "pv_module": "jinko-jkm430n-54hl4r-v"}
                ),
                "pv_module",
            ),
            (lambda: house_spec(devices={**HOUSE_DEVICES, "battery": "byd-hvs-10-2"}), "PV"),
            (
                lambda: house_spec(
                    devices={**HOUSE_DEVICES, "pv_module": "jinko-jkm430n-54hl4r-v"}
                ),
                "modulow",
            ),
            (lambda: house_spec(devices={**HOUSE_DEVICES, "wallbox": "zaptec-go-2"}), "Wallbox"),
            (
                lambda: house_spec(
                    devices={
                        **HOUSE_DEVICES,
                        "tumble_dryer": "bosch-wrb247cxpl",
                        "washing_machine": "bosch-sms6eci12e",
                    }
                ),
                "kategorii",
            ),
            (
                lambda: house_spec(devices={**HOUSE_DEVICES, "lighting": "nie-ma-takiej"}),
                "nie-ma-takiej",
            ),
        ],
    )
    def test_invalid_selection_is_reported(
        self, catalog: DeviceCatalog, spec_factory: Any, message: str
    ) -> None:
        with pytest.raises(BuildingCompositionError, match=message):
            compose_scenario(spec_factory(), catalog)

    def test_builtin_buildings_keep_simulation_ids(
        self, scenarios: dict[str, ScenarioConfig]
    ) -> None:
        assert set(scenarios) == {"default", "house_pv", "apartment"}
        default = scenarios["default"]
        assert [item.id for item in default.devices.shiftables] == [
            "washing_machine",
            "dryer",
            "dishwasher",
            "roomba",
        ]
        assert [item.id for item in default.devices.chargers] == ["ev_charger", "smart_plugs"]
        assert scenarios["house_pv"].devices.pv.peak_kw == pytest.approx(6.02)
        assert scenarios["house_pv"].devices.battery.enabled

    def test_preview_lists_derived_parameters(self, catalog: DeviceCatalog) -> None:
        parameters = describe_scenario(compose_scenario(house_spec(), catalog))

        labels = {parameter.label for parameter in parameters}
        assert "Wspolczynnik strat UA" in labels
        assert "Sprawnosc wzgledem Carnota" in labels


def test_building_kind_values_are_stable() -> None:
    """Wartosci trafiaja do bazy i frontendu - zmiana zerwalaby zapisane budynki."""
    assert [kind.value for kind in BuildingKind] == ["house", "apartment"]
    assert [standard.value for standard in InsulationStandard] == ["old", "medium", "new"]


# ----------------------------------------------------------------------
# API katalogu i budynkow
# ----------------------------------------------------------------------
USER_FRIDGE = {
    "category": "refrigerator",
    "name": "Lodowka testowa XL",
    "eprel": "123456",
    "source": "EPREL 123456",
    "values": {"annual_energy_kwh": 150.0},
}


class TestCatalogApi:
    def test_categories_describe_form_fields(self, client: TestClient) -> None:
        response = client.get(f"{API}/catalog/categories")

        assert response.status_code == 200
        categories = {item["category"]: item for item in response.json()}
        assert set(categories) == {category.value for category in DeviceCategory}
        fields = {field["key"]: field for field in categories["heat_pump"]["fields"]}
        assert fields["cop_a7"]["source"] == "certyfikat Keymark"
        assert fields["heating_kw_am15"]["required"] is False

    def test_builtin_devices_are_listed(self, client: TestClient) -> None:
        devices = {item["id"]: item for item in client.get(f"{API}/catalog/devices").json()}

        washer = devices["bosch-wgh24409pl"]
        assert washer["built_in"] is True
        assert washer["eprel"] == "1958367"
        assert washer["values"]["energy_per_100_cycles_kwh"] == 71.8

    def test_device_lifecycle(self, client: TestClient) -> None:
        created = client.post(f"{API}/catalog/devices", json=USER_FRIDGE)
        assert created.status_code == 201
        device = created.json()
        # Losowy sufiks: po identyfikatorze nie da sie sprawdzic, czy cudze urzadzenie istnieje.
        assert device["id"].startswith("lodowka-testowa-xl-")
        assert device["built_in"] is False
        assert device["status"] == "private"

        explicit = client.post(f"{API}/catalog/devices", json={**USER_FRIDGE, "id": device["id"]})
        assert explicit.status_code == 403

        deleted = client.delete(f"{API}/catalog/devices/{device['id']}")
        assert deleted.status_code == 204
        assert client.delete(f"{API}/catalog/devices/{device['id']}").status_code == 404

    def test_invalid_device_values_are_rejected(self, client: TestClient) -> None:
        payload = {**USER_FRIDGE, "values": {"annual_energy_kwh": -5}}

        response = client.post(f"{API}/catalog/devices", json=payload)

        assert response.status_code == 422
        assert "annual_energy_kwh" in response.json()["detail"]

    def test_builtin_device_cannot_be_overwritten_or_deleted(
        self, client: TestClient, admin_client: TestClient
    ) -> None:
        payload = {**USER_FRIDGE, "id": "samsung-rb38c7agws9"}

        assert client.post(f"{API}/catalog/devices", json=payload).status_code == 403
        assert admin_client.post(f"{API}/catalog/devices", json=payload).status_code == 409
        assert client.delete(f"{API}/catalog/devices/samsung-rb38c7agws9").status_code == 403
        updated = client.put(f"{API}/catalog/devices/samsung-rb38c7agws9", json=USER_FRIDGE)
        assert updated.status_code == 403


class TestBuildingsApi:
    @staticmethod
    def draft(**overrides: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": "Moj dom testowy",
            "kind": "house",
            "floor_area_m2": 120.0,
            "insulation": "new",
            "residents": 2,
            "devices": dict(HOUSE_DEVICES),
        }
        payload.update(overrides)
        return payload

    def test_preview_returns_parameters_without_saving(self, client: TestClient) -> None:
        response = client.post(f"{API}/buildings/preview", json=self.draft())

        assert response.status_code == 200
        preview = response.json()
        assert preview["summary"]["has_heat_pump"] is True
        assert any(item["label"] == "Wspolczynnik strat UA" for item in preview["parameters"])
        ids = [item["id"] for item in client.get(f"{API}/scenarios").json()]
        assert "podglad" not in ids

    def test_invalid_building_returns_400(self, client: TestClient) -> None:
        draft = self.draft(devices={"dhw_tank": "galmet-sgws-maxi-250"})

        response = client.post(f"{API}/buildings/preview", json=draft)

        assert response.status_code == 400
        assert "heat_pump" in response.json()["detail"]

    def test_unknown_building_field_returns_422(self, client: TestClient) -> None:
        assert client.post(f"{API}/buildings", json=self.draft(floors=2)).status_code == 422

    def test_user_building_runs_comparison_and_can_be_deleted(self, client: TestClient) -> None:
        fridge = client.post(f"{API}/catalog/devices", json=USER_FRIDGE)
        assert fridge.status_code == 201
        fridge_id = fridge.json()["id"]
        devices = {**HOUSE_DEVICES, "refrigerator": fridge_id}

        created = client.post(f"{API}/buildings", json=self.draft(devices=devices))
        assert created.status_code == 201
        building_id = created.json()["id"]
        assert created.json()["custom"] is True

        listed = {item["id"]: item for item in client.get(f"{API}/scenarios").json()}
        assert listed[building_id]["custom"] is True
        assert listed["default"]["custom"] is False
        explicit = client.post(f"{API}/buildings", json=self.draft(id=building_id))
        assert explicit.status_code == 403

        comparison = client.post(
            f"{API}/comparisons",
            json={
                "scenario_id": building_id,
                "start": WINTER_START.isoformat(),
                "days": 0.5,
                "seed": 4,
                "allow_network": False,
            },
        )
        assert comparison.status_code == 201
        assert comparison.json()["scenario_id"] == building_id

        in_use = client.delete(f"{API}/catalog/devices/{fridge_id}")
        assert in_use.status_code == 409
        assert building_id in in_use.json()["detail"]

        assert client.delete(f"{API}/buildings/{building_id}").status_code == 204
        assert client.delete(f"{API}/buildings/{building_id}").status_code == 404
        assert client.get(f"{API}/scenarios/{building_id}").status_code == 404
        assert client.delete(f"{API}/catalog/devices/{fridge_id}").status_code == 204

    def test_builtin_building_cannot_be_deleted(self, client: TestClient) -> None:
        assert client.delete(f"{API}/buildings/default").status_code == 403

    def test_buildings_are_listed_with_custom_flag(self, client: TestClient) -> None:
        buildings = {item["spec"]["id"]: item for item in client.get(f"{API}/buildings").json()}

        assert buildings["apartment"]["custom"] is False
        assert buildings["apartment"]["spec"]["kind"] == "apartment"
