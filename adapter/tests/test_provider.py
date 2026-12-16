import json
import urllib.error
import urllib.request
from pathlib import Path

from xpeng_adapter.provider import SnapshotStore, create_server

FIXTURE = Path(__file__).with_name("fixtures") / "rest_widget_snapshot.json"


def request(server, path, token=None, method="GET"):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"http://127.0.0.1:{server.server_port}{path}", headers=headers, method=method
    )
    try:
        with urllib.request.urlopen(req, timeout=2) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_provider_routes_authenticate_and_expose_snapshot() -> None:
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    store = SnapshotStore(raw)
    token = "local-test-token"
    server = create_server(store, host="127.0.0.1", port=0, provider_token=token)
    try:
        status, body = request(server, "/healthz")
        assert status == 200
        assert body["vin"] == raw["vehicle"]["vin"]

        status, body = request(server, "/healthz", token)
        assert status == 200
        assert body["ready"] is True
        assert body["vin"] == "LSJXP00000000000"

        status, body = request(server, "/api/1/products", token)
        assert status == 200
        assert body["response"][0]["vin"] == raw["vehicle"]["vin"]

        vehicle_id = raw["vehicle"]["vehicle_id"]
        status, body = request(server, f"/api/1/vehicles/{vehicle_id}/vehicle_data", token)
        assert status == 200
        assert body["response"]["vehicle_id"] == str(vehicle_id)
        assert isinstance(body["response"]["vehicle_config"], dict)
        assert body["response"]["climate_state"] is not None
        assert body["response"]["drive_state"] is not None
        assert body["response"]["vehicle_state"] is not None
        assert body["response"]["vehicle_state"]["locked"] is True
        assert body["response"]["vehicle_state"]["software_update"]["version"] is None
        assert body["response"]["charge_state"]["charging_state"] == "Disconnected"
        assert body["response"]["charge_state"]["ideal_battery_range"] is not None
        assert body["response"]["charge_state"]["est_battery_range"] is not None
        assert body["response"]["charge_state"]["usable_battery_level"] is not None

        status, body = request(server, "/api/1/vehicles/does-not-exist", token)
        assert status == 404
        assert body["error"] == "vehicle_not_found"

        status, body = request(server, "/auth/token", token, method="POST")
        assert status == 200
        assert body["token_type"] == "bearer"
        assert body["access_token"] == token

        status, body = request(server, "/missing-route", token)
        assert status == 404
        assert body["error"] == "not_found"
    finally:
        server.server_close()
