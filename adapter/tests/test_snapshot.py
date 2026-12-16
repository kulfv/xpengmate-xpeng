import json
from pathlib import Path

from xpeng_adapter.snapshot import (
    build_rest_snapshot,
    deep_merge,
    merge_mqtt_snapshot,
    mqtt_state_body,
    widget_to_snapshot,
)


def test_widget_sections_are_mapped_and_none_values_are_dropped() -> None:
    payload = {
        "data": {
            "charge": {"battery_soc": 89, "max_range_charge": 417},
            "odometer": {"total_mileage": 70670},
            "hvac": None,
            "door": {"driver_door_lock_st": 0},
        }
    }

    snapshot = widget_to_snapshot(payload)
    assert snapshot["instant"]["charge"]["battery_soc"] == 89
    assert snapshot["instant"]["odometer"]["total_mileage"] == 70670
    assert "hvac" not in snapshot["instant"]
    assert snapshot["instant"]["door"]["driver_door_lock_st"] == 0


def test_deep_merge_preserves_nested_live_values_and_unknown_sections() -> None:
    base = {
        "instant": {"charge": {"battery_soc": 50}},
        "interval": {"drive": {"latitude": 34.4, "longitude": 112.4}},
        "unknown": {"kept": True},
    }
    override = {
        "instant": {"charge": {"max_range_charge": 417}},
    }

    merged = deep_merge(base, override)
    assert merged["instant"]["charge"]["battery_soc"] == 50
    assert merged["instant"]["charge"]["max_range_charge"] == 417
    assert merged["interval"]["drive"]["latitude"] == 34.4
    assert merged["unknown"]["kept"] is True


def test_partial_mqtt_frame_does_not_erase_previous_drive_interval() -> None:
    previous = {
        "meta": {"source": "mqtt", "mqtt_connected": True, "timestamp_ms": 111},
        "instant": {"charge": {"battery_soc": 84}, "door": {"locked": True}},
        "interval": {"drive": {"latitude": 34.4, "longitude": 112.4, "speed": 0, "angle": 208}},
    }
    partial = {
        "meta": {"source": "mqtt", "mqtt_connected": True, "timestamp_ms": 222},
        "instant": {"trunkPower": {"power_state": 1}},
        "interval": {},
    }

    merged = merge_mqtt_snapshot(previous, partial)
    assert merged["interval"]["drive"]["latitude"] == 34.4
    assert merged["interval"]["drive"]["longitude"] == 112.4
    assert merged["interval"]["drive"]["speed"] == 0
    assert merged["instant"]["charge"]["battery_soc"] == 84
    assert merged["instant"]["door"]["locked"] is True
    assert merged["instant"]["trunkPower"]["power_state"] == 1
    assert merged["meta"]["timestamp_ms"] == 222


def test_mqtt_state_body_extracts_msg_content_and_rejects_control_ack() -> None:
    state = {
        "msg_id": "1017390886176570000000001",
        "msg_content": {
            "instant": {"charge": {"battery_soc": 89}},
            "interval": {"drive": {"speed": 0}},
        },
    }
    body = mqtt_state_body(state)
    assert body is not None
    assert body["instant"]["charge"]["battery_soc"] == 89

    ack = {"msg_content": {"code": 200, "driver_door_lock_st": 0}}
    assert mqtt_state_body(ack) is None

    string_payload = json.dumps(state)
    assert mqtt_state_body(string_payload)["interval"]["drive"]["speed"] == 0


def test_rest_snapshot_carries_vehicle_metadata() -> None:
    vehicle = {"vin": "LSJXP00000000000", "vehicle_id": "vehicle-001"}
    snapshot = build_rest_snapshot(vehicle, {"data": {"odometer": {"total_mileage": 70670}}})
    assert snapshot["vehicle"]["vin"] == vehicle["vin"]
    assert snapshot["meta"]["source"] == "rest-widget"
    assert snapshot["meta"]["mqtt_connected"] is False
    assert snapshot["instant"]["odometer"]["total_mileage"] == 70670
