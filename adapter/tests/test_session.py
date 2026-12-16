from xpeng_adapter.session import RestSession


class RecordingSession(RestSession):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, dict]] = []

    def post(self, path: str, payload: dict | None = None) -> dict:
        self.calls.append((path, dict(payload or {})))
        if path.endswith("/userinfoMask"):
            return {"uid": "17390886", "type": 1}
        if path.endswith("/myVehicles"):
            return {"vehicles": [{
                "vin": self.vin,
                "vehicleId": "vehicle-001",
                "vehicleTypeCode": "FA",
                "plateNo": "京A00000",
            }]}
        if path.endswith("/widget/vehicle/state"):
            return {"charge": {"battery_soc": 89}}
        if path.endswith("/remoteCapabilities"):
            return {"capabilities": ["SENTINEL_MODE"]}
        if path.endswith("/createMqttAccount/app"):
            return {"mqttAccount": {
                "clientId": "xmart:app:17390886:device",
                "username": "xmart:app:17390886:device",
                "password": "secret",
                "serverSsl": "iot-app.xiaopeng.com:8883",
                "expireTime": 1793961437564,
            }}
        return {}


def test_rest_endpoint_paths_and_bodies(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XPENG_MAIN_DATA_DIR", str(tmp_path))
    session = RecordingSession()
    userinfo = session.userinfo()
    session.select_vehicle()
    widget = session.widget_state(session.vehicle_type_code())
    capabilities = session.remote_capabilities()
    mqtt = session.mqtt_account()

    paths = [path for path, _ in session.calls]
    assert paths == [
        "/resource/app/v3/userinfoMask",
        "/biz/v5/vehicle/v2/myVehicles",
        "/biz/v5/widget/vehicle/state",
        "/biz/v5/vehicle/remoteCapabilities",
        "/biz/v5/mqtt/createMqttAccount/app",
    ]

    widget_body = dict(session.calls[2][1])
    assert widget_body["vin"] == session.vin
    assert widget_body["vehicleTypeCode"] == "FA"
    assert session.calls[3][1] == {"vin": session.vin}

    assert userinfo["type"] == 1
    assert widget["charge"]["battery_soc"] == 89
    assert capabilities["capabilities"] == ["SENTINEL_MODE"]
    assert mqtt["client_id"] == "xmart:app:17390886:device"
    assert mqtt["expires_at"] == 1793961437.564
