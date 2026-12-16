from xpeng_adapter.adapter_service import AdapterService
from xpeng_adapter.provider import SnapshotStore


class FakeSession:
    def __init__(self) -> None:
        self.uid = "17390886"
        self.vin = "LSJXP00000000000"
        self.vehicle: dict = {}

    def select_vehicle(self) -> None:
        self.vehicle = {"vin": self.vin, "vehicleId": "vehicle-001", "vehicleTypeCode": "FA"}

    def vehicle_type_code(self) -> str:
        return "FA"

    def widget_state(self, _vehicle_type_code: str) -> dict:
        return {"data": {"charge": {"battery_soc": 89}, "odometer": {"total_mileage": 70670}}}


def test_rest_snapshot_is_stored_and_merged_into_live_frame() -> None:
    store = SnapshotStore()
    service = AdapterService(FakeSession(), store)

    service.refresh_rest_snapshot()
    assert store.raw["instant"]["charge"]["battery_soc"] == 89
    health = service.health()
    assert health["ready"] is True
    assert health["vin"] == service.session.vin
    assert health["source"] == "rest-widget"

    live = {
        "vehicle": {"vin": service.session.vin},
        "meta": {"source": "mqtt", "mqtt_connected": True},
        "instant": {},
        "interval": {"drive": {"speed": 34, "angle": 90}},
    }
    service.on_live_snapshot(live)

    assert store.raw["instant"]["odometer"]["total_mileage"] == 70670
    assert store.raw["interval"]["drive"]["speed"] == 34
    assert store.raw["meta"]["mqtt_connected"] is True
    assert store.raw["meta"]["state"] == "online"

    partial = {
        "vehicle": {"vin": service.session.vin},
        "meta": {"source": "mqtt", "mqtt_connected": True},
        "instant": {"trunkPower": {"power_state": 1}},
        "interval": {},
    }
    service.on_live_snapshot(partial)

    assert store.raw["interval"]["drive"]["speed"] == 34
    assert store.raw["interval"]["drive"]["angle"] == 90
    assert store.raw["instant"]["trunkPower"]["power_state"] == 1

    service.refresh_rest_snapshot(keep_live=True)

    assert store.raw["interval"]["drive"]["speed"] == 34
    assert store.raw["interval"]["drive"]["angle"] == 90
