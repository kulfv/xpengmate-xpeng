import copy
import json
import pathlib
import urllib.error
import urllib.request

from xpeng_adapter.mapping import km_to_miles, normalize
from xpeng_adapter.provider import SnapshotStore, create_server

FIXTURE_DIR = pathlib.Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def test_rest_widget_mapping_has_no_position() -> None:
    snapshot = normalize(load_fixture("rest_widget_snapshot.json"))

    assert snapshot["vin"] == "LSJXP00000000000"
    assert snapshot["vehicle_id"] == "vehicle-001"
    assert snapshot["charge_state"]["battery_level"] == 36
    assert snapshot["charge_state"]["charging_state"] == "Disconnected"
    assert snapshot["charge_state"]["battery_range"] is not None
    assert snapshot["vehicle_state"]["odometer"] is not None
    assert snapshot["drive_state"]["latitude"] is None
    assert snapshot["drive_state"]["longitude"] is None
    assert snapshot["meta"]["source"] == "rest-widget"
    assert snapshot["meta"]["mqtt_connected"] is False


def test_mqtt_mapping_carries_position_and_charge_samples() -> None:
    snapshot = normalize(load_fixture("mqtt_live_snapshot.json"))

    charge = snapshot["charge_state"]
    drive = snapshot["drive_state"]
    climate = snapshot["climate_state"]

    assert charge["battery_level"] == 58
    assert charge["charging_state"] == "Charging"
    assert charge["charger_power"] == 27
    assert charge["charger_voltage"] == 330
    assert charge["charger_actual_current"] == 82
    assert charge["charge_energy_added"] == 12.34
    assert charge["charge_miles_added"] is not None
    assert charge["charge_miles_added_rated"] == charge["charge_miles_added"]
    assert charge["charge_miles_added_ideal"] == charge["charge_miles_added"]

    assert drive["latitude"] == 34.6123
    assert drive["longitude"] == 112.4567
    assert drive["heading"] == 92
    assert drive["speed"] == 26.4
    assert climate["outside_temp"] == 8.5
    assert climate["fan_status"] == 3
    assert climate["driver_temp_setting"] == 24.0
    assert climate["passenger_temp_setting"] == 24.0
    assert climate["seat_heater_left"] is True
    assert climate["seat_heater_right"] is False
    assert climate["steering_wheel_heater"] is False
    assert snapshot["vehicle_state"]["car_version"] == "5.10.6.8902"
    assert snapshot["vehicle_state"]["software_update"]["version"] == "5.10.6.8902"
    assert snapshot["vehicle_config"]["exterior_color"] == "1B"
    assert snapshot["vehicle_config"]["wheel_type"] == "18-inch"
    assert charge["charge_current_request"] == 27
    assert charge["charge_current_request_max"] == 27
    assert charge["charge_limit_soc"] == 100
    assert snapshot["meta"]["mqtt_connected"] is True
    assert snapshot["meta"]["coordinate_system"] is None


def test_gcj02_coordinate_type_is_labeled_without_coordinate_transform() -> None:
    raw = copy.deepcopy(load_fixture("mqtt_live_snapshot.json"))
    raw["interval"]["drive"]["coordType"] = 2

    snapshot = normalize(raw)

    assert snapshot["meta"]["coordinate_system"] == "GCJ-02"
    assert snapshot["drive_state"]["latitude"] == 34.6123
    assert snapshot["drive_state"]["longitude"] == 112.4567


def test_widget_range_preferred_and_parked_zero_charge_values_are_null() -> None:
    raw = copy.deepcopy(load_fixture("mqtt_live_snapshot.json"))
    raw["instant"]["odometer"]["avalible_driving_distance"] = 408
    raw["interval"]["charge"] = {"electricity": -1, "voltage": 0, "charge_rate": -1}
    raw["instant"]["chargeStatistics"]["completeTime"] = 0

    snapshot = normalize(raw)
    charge = snapshot["charge_state"]

    assert charge["battery_range"] == km_to_miles(408)
    assert charge["charger_power"] is None
    assert charge["charger_voltage"] is None
    assert charge["charger_actual_current"] is None
    assert charge["minutes_to_complete"] is None


def test_zero_coordinates_are_dropped() -> None:
    raw = load_fixture("mqtt_live_snapshot.json")
    raw["interval"]["drive"]["latitude"] = 0
    raw["interval"]["drive"]["longitude"] = 0

    snapshot = normalize(raw)
    assert snapshot["drive_state"]["latitude"] is None
    assert snapshot["drive_state"]["longitude"] is None


def test_provider_routes_and_bearer_auth() -> None:
    store = SnapshotStore(load_fixture("mqtt_live_snapshot.json"))
    server = create_server(store, host="127.0.0.1", port=0, provider_token="test-token")
    host, port = server.server_address

    try:
        base = f"http://{host}:{port}"

        req = urllib.request.Request(base + "/healthz")
        health = json.loads(urllib.request.urlopen(req, timeout=2).read())
        assert health["vin"] == "LSJXP00000000000"

        req = urllib.request.Request(base + "/healthz", headers={"Authorization": "Bearer test-token"})
        health = json.loads(urllib.request.urlopen(req, timeout=2).read())
        assert health["ok"] is True
        assert health["vin"] == "LSJXP00000000000"

        req = urllib.request.Request(base + "/api/1/products", headers={"Authorization": "Bearer test-token"})
        products = json.loads(urllib.request.urlopen(req, timeout=2).read())
        assert len(products["response"]) == 1
        assert products["response"][0]["vehicle_id"] == "vehicle-001"

        req = urllib.request.Request(
            base + "/api/1/vehicles/vehicle-001/vehicle_data",
            headers={"Authorization": "Bearer test-token"},
        )
        vehicle_data = json.loads(urllib.request.urlopen(req, timeout=2).read())
        assert vehicle_data["response"]["charge_state"]["charging_state"] == "Charging"
        assert vehicle_data["response"]["drive_state"]["latitude"] == 34.6123
    finally:
        server.server_close()
