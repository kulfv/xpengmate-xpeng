"""Snapshot shaping for domestic REST widget blocks and MQTT state frames.

This module stays free of network, database and Home Assistant dependencies.
It converts raw XPENG payloads into the internal shape expected by
``mapping.normalize``; unknown sections are preserved instead of dropped.
"""

from __future__ import annotations

import json
import time
from copy import deepcopy
from typing import Any, Mapping, MutableMapping

REST_SECTION_MAP = {
    "charge": "charge",
    "odometer": "odometer",
    "hvac": "hvac",
    "door": "door",
    "window": "window",
    "ext": "ext",
    "tpms": "tpms",
    "power": "power",
    "seat": "seat",
    "solarRoof": "solarRoof",
    "trunkPower": "trunkPower",
    "protectMode": "protectMode",
}

COMMAND_STATE_SECTIONS = {
    3: "hvac",
    4: "charge",
    9: "door",
    12: "window",
    30: "seat",
    31: "steerWheel",
    33: "protectMode",
}

COMMAND_EXCLUDED_FIELDS = {"code", "msg", "cmd_type", "cmd_value", "mode"}
MQTT_SECTIONS = (
    "ext", "door", "window", "hvac", "charge", "protectMode", "seat",
    "steerWheel", "tail", "tpms", "power", "odometer", "trunkPower",
)
SEAT_STATE_KEYS = {
    "driver_seat_heat",
    "passenger_seat_heat",
    "driver_seat_ventilation",
    "passenger_seat_ventilation",
    "left_rear_seat_heat",
    "right_rear_seat_heat",
}


def _clean_section(values: Any) -> dict[str, Any]:
    if not isinstance(values, Mapping):
        return {}
    return {key: value for key, value in values.items() if value is not None}


def _unwrap_data(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, Mapping):
        return {}
    data = payload.get("data")
    return dict(data) if isinstance(data, Mapping) else dict(payload)


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively merge ``override`` into a copied ``base``.

    A mapping in the source and target is merged key by key. Non-mapping values
    replace the old value; ``None`` override values are kept by the REST section
    cleaner rather than clearing a previous reading.
    """

    merged: dict[str, Any] = deepcopy(dict(base))
    for key, value in override.items():
        current = merged.get(key)
        if isinstance(value, Mapping) and isinstance(current, Mapping):
            merged[key] = deep_merge(current, value)
        else:
            merged[key] = deepcopy(value)
    return merged


def widget_to_snapshot(payload: Any) -> dict[str, Any]:
    """Convert the REST widget response to the internal ``instant`` block."""

    widget = _unwrap_data(payload)
    instant: dict[str, Any] = {}
    for source, target in REST_SECTION_MAP.items():
        section = _clean_section(widget.get(source))
        if section:
            instant[target] = section
    return {"instant": instant}


def _command_section(content: Mapping[str, Any], service_type: Any) -> str | None:
    try:
        mapped = COMMAND_STATE_SECTIONS.get(int(service_type))
    except (TypeError, ValueError):
        mapped = None
    if mapped:
        return mapped

    keys = set(content)
    if "steering_wheel_heat" in keys:
        return "steerWheel"
    if keys & SEAT_STATE_KEYS:
        return "seat"
    return None


def _command_fields(content: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in content.items() if key not in COMMAND_EXCLUDED_FIELDS}


def mqtt_state_body(payload: Any) -> dict[str, Any] | None:
    """Return the state block from an MQTT message, or ``None`` for non-state frames.

    The XPENG app places the full ``st=19`` state at the top level of
    ``msg_content``; control acknowledgements usually contain only the affected
    command fields and no ``instant`` block. Known acknowledgements are unwrapped
    into the same ``instant`` section used by full-state frames.
    """

    body: Any = payload
    if isinstance(body, (str, bytes)):
        body = json.loads(body.decode("utf-8") if isinstance(body, bytes) else body)
    if not isinstance(body, Mapping):
        return None

    content = body.get("msg_content")
    candidate = content if isinstance(content, Mapping) else body
    if not isinstance(candidate, Mapping):
        return None
    if candidate.get("code") not in (None, 200, "200"):
        return None

    if "instant" not in candidate and "interval" not in candidate:
        section = _command_section(candidate, body.get("service_type"))
        nested = candidate.get(section) if section else None
        fields = dict(nested) if isinstance(nested, Mapping) else _command_fields(candidate)
        if not section or not fields:
            return None
        result = dict(body)
        result["instant"] = {section: fields}
        result["interval"] = {}
        for outer_field in ("msg_id", "msg_ref", "service_type", "code"):
            if outer_field in body:
                result.setdefault(outer_field, body[outer_field])
        return result

    result = dict(candidate)
    for outer_field in ("msg_id", "msg_ref", "service_type", "code"):
        if outer_field in body:
            result.setdefault(outer_field, body[outer_field])
    return result


def build_rest_snapshot(
    vehicle: Mapping[str, Any],
    widget_payload: Any,
    *,
    timestamp_ms: int | None = None,
) -> dict[str, Any]:
    """Assemble a REST snapshot with vehicle metadata for the Provider mapper."""

    instant = widget_to_snapshot(widget_payload).get("instant") or {}
    vehicle_out = dict(vehicle)
    vehicle_out.setdefault(
        "display_name",
        vehicle.get("plateNo") or f"XPENG {str(vehicle.get('vin') or '')[-6:]}",
    )
    return {
        "vehicle": vehicle_out,
        "meta": {
            "source": "rest-widget",
            "state": "offline",
            "mqtt_connected": False,
            "timestamp_ms": timestamp_ms or int(time.time() * 1000),
        },
        "instant": instant,
        "interval": {},
    }


def _section_map(body: Mapping[str, Any], parent: str) -> Mapping[str, Any]:
    block = body.get(parent)
    return block if isinstance(block, Mapping) else {}


def update_section_metadata(
    previous: dict[str, Any], frame: Mapping[str, Any], *, now_ms: int | None = None
) -> dict[str, Any]:
    """Record last MQTT timestamp and raw copy for each accepted section."""

    merged = deepcopy(dict(previous))
    now_ms = now_ms or int(time.time() * 1000)
    sections = merged.setdefault("meta", {}).setdefault("sections", {})
    for parent in ("instant", "interval"):
        block = _section_map(frame, parent)
        for section, values in block.items():
            if not isinstance(values, Mapping):
                continue
            entry = sections.setdefault(section, {})
            entry["updated_ms"] = now_ms
            entry["raw"] = deepcopy(dict(values))
    return merged


def merge_mqtt_snapshot(previous: Mapping[str, Any], frame: Mapping[str, Any]) -> dict[str, Any]:
    """Merge a partial MQTT frame into the previous live snapshot.

    A control acknowledgement or partial status frame may carry only one
    instant section and no ``interval`` block. It must not erase the drive
    coordinates, speed, heading or earlier instant sections kept by the
    previous accepted frame.
    """

    merged = deep_merge(previous, frame)
    previous_meta = previous.get("meta") if isinstance(previous, Mapping) else None
    frame_meta = frame.get("meta") if isinstance(frame, Mapping) else None
    if isinstance(frame_meta, Mapping):
        merged["meta"] = deep_merge(previous_meta or {}, frame_meta)
    merged = update_section_metadata(merged, frame)
    return merged


def merge_rest_into_live(live: Mapping[str, Any], rest: Mapping[str, Any]) -> dict[str, Any]:
    """Fill REST instant sections without erasing an existing MQTT interval."""

    merged = deep_merge(live, rest)
    live_meta = live.get("meta")
    rest_meta = rest.get("meta")
    if isinstance(live_meta, Mapping) and live_meta.get("mqtt_connected"):
        if isinstance(rest_meta, Mapping):
            merged["meta"] = deep_merge(rest_meta, live_meta)
        merged["meta"]["state"] = "online"
        merged["meta"]["mqtt_connected"] = True
    elif isinstance(rest_meta, Mapping):
        merged["meta"] = dict(rest_meta)
    live_instant = merged.get("instant")
    if not isinstance(live_instant, MutableMapping):
        merged["instant"] = dict(live_instant or {})

    rest_instant = rest.get("instant")
    sections_meta = (
        merged.get("meta", {}).get("sections")
        if isinstance(merged.get("meta"), Mapping)
        else None
    )
    if isinstance(rest_instant, Mapping):
        target = merged["instant"]
        for section, values in rest_instant.items():
            if isinstance(values, Mapping):
                already_mqtt = isinstance(sections_meta, Mapping) and isinstance(
                    sections_meta.get(section), Mapping
                )
                if not already_mqtt:
                    target.setdefault(section, {}).update(_clean_section(values))
    return merged
