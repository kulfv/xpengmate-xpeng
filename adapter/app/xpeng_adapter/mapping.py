"""Normalize XPENG REST/MQTT snapshots into a Tesla-compatible Provider shape.

This module is deliberately pure Python and has no Home Assistant, XPENG SDK,
network or database dependency. The adapter keeps domestic protocol details
inside this layer; XPengMate receives only the standard vehicle_data sections.
"""

from __future__ import annotations

import json
import time
from typing import Any, Mapping

KM_PER_MILE = 1.609344
KM_PER_MPH = KM_PER_MILE
KPA_PER_BAR = 100.0

#: Above this measured charger kW, treat the session as DC. Mirrors upstream.
DC_POWER_THRESHOLD_KW = 20.0

CHARGING_STATE_NAMES = {
    0: "Disconnected",
    1: "Connected",
    2: "Charging",
    3: "Complete",
    4: "Error",
    8: "Stopped",
    15: "Unknown",
}

#: Raw XPENG connector codes treated as a cable attached. Mirrors the upstream
#: engine's ``CHARGE_CONNECTOR_ATTACHED`` tuple; codes outside this set are not
#: cable evidence even when the parked REST/port flags remain non-zero.
CHARGE_CONNECTOR_ATTACHED = (1, 2, 3, 4, 5, 6)


def dig(data: Any, *path: str, default: Any = None) -> Any:
    node: Any = data
    for key in path:
        if not isinstance(node, Mapping) or key not in node:
            return default
        node = node[key]
    return node


def as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def as_int(value: Any) -> int | None:
    number = as_float(value)
    return None if number is None else int(round(number))


def as_enabled(value: Any) -> bool | None:
    """Treat a 0–3 heater level as enabled; only zero means off."""

    number = as_int(value)
    return None if number is None else number != 0


def as_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def positive_float(value: Any) -> float | None:
    number = as_float(value)
    return None if number is None or number <= 0 else number


def positive_int(value: Any) -> int | None:
    number = positive_float(value)
    return None if number is None else int(round(number))


def status_flag(value: Any) -> int:
    return 1 if as_int(value) == 1 else 0


def km_to_miles(km: float | None, precision: int = 2) -> float | None:
    return None if km is None else round(km / KM_PER_MILE, precision)


def kmh_to_mph(kmh: float | None, precision: int = 1) -> float | None:
    return None if kmh is None else round(kmh / KM_PER_MPH, precision)


def valid_position(latitude: Any, longitude: Any, coord_valid: Any = None) -> tuple[float | None, float | None]:
    if coord_valid is False:
        return None, None
    lat = as_float(latitude)
    lng = as_float(longitude)
    if lat is None or lng is None or lat == 0 or lng == 0:
        return None, None
    return lat, lng


def charging_state_name(value: Any) -> str:
    if isinstance(value, str) and value:
        return value
    code = as_int(value)
    return CHARGING_STATE_NAMES.get(code, "Unknown")


def _charge_power_kw(charge_rate: Any, voltage: Any, current: Any,
                     battery_power: Any = None) -> float | None:
    # interval.charge.power is the measured charger kW. charge_rate is a range
    # replenishment rate (km/min here), not kW, so it must only be a fallback.
    power = positive_float(battery_power) or positive_float(charge_rate)
    if power is not None:
        return round(power, 2)
    volts = positive_float(voltage)
    amps = positive_float(current)
    if volts is not None and amps is not None:
        return round(volts * amps / 1000.0, 2)
    return None


def kpa_to_bar(kpa: Any) -> float | None:
    pressure = positive_float(kpa)
    return None if pressure is None else round(pressure / KPA_PER_BAR, 2)


def parse_ota(raw: Mapping[str, Any]) -> dict[str, Any]:
    digital = raw.get("digital_vehicle") or {}
    ota = digital.get("ota")
    if isinstance(ota, str):
        try:
            ota = json.loads(ota)
        except (TypeError, ValueError):
            ota = {}
    return ota if isinstance(ota, Mapping) else {}


def _sentry_camera(ext_i: Mapping[str, Any]) -> int | None:
    return as_int(ext_i.get("soldier_camera_status"))


def _sentry_protect(protect_i: Mapping[str, Any]) -> int | None:
    return as_int(protect_i.get("protect_mode_status"))


def _sentry_mode(ext_i: Mapping[str, Any], protect_i: Mapping[str, Any]) -> bool:
    camera = _sentry_camera(ext_i)
    protect = _sentry_protect(protect_i)
    if camera == 1 or protect == 1:
        return True
    if camera == 0 and protect == 0:
        return False
    return False


def _sentry_source(ext_i: Mapping[str, Any], protect_i: Mapping[str, Any]) -> str:
    if _sentry_camera(ext_i) is not None:
        return "mqtt-ext"
    if _sentry_protect(protect_i) is not None:
        return "mqtt-protect"
    return "default"


def normalize(raw: Mapping[str, Any]) -> dict[str, Any]:
    instant = raw.get("instant") or {}
    interval = raw.get("interval") or {}
    vehicle = raw.get("vehicle") or {}
    meta = raw.get("meta") or {}

    charge_i = instant.get("charge") or {}
    odometer_i = instant.get("odometer") or {}
    hvac_i = instant.get("hvac") or {}
    door_i = instant.get("door") or {}
    window_i = instant.get("window") or {}
    tpms_i = instant.get("tpms") or {}
    drive_i = instant.get("drive") or {}
    seat_i = instant.get("seat") or {}
    steering_i = instant.get("steerWheel") or {}
    tail_i = instant.get("tail") or {}
    ota = parse_ota(raw)
    car_version = as_str(ota.get("osVersion"))

    charge_x = interval.get("charge") or {}
    drive_x = interval.get("drive") or {}
    stats = charge_i.get("chargeStatistics") or instant.get("chargeStatistics") or {}

    lat, lng = valid_position(
        drive_x.get("latitude"),
        drive_x.get("longitude"),
        drive_x.get("coordValid"),
    )

    soc = as_int(charge_i.get("battery_soc"))
    range_km = as_float(odometer_i.get("avalible_driving_distance"))
    if range_km is None:
        range_km = as_float(charge_i.get("max_range_charge"))
    odometer_km = as_float(odometer_i.get("total_mileage"))
    current_a = positive_float(charge_x.get("electricity"))
    voltage = positive_float(charge_x.get("voltage"))
    power_kw = _charge_power_kw(
        charge_x.get("charge_rate"), voltage, current_a, charge_x.get("power")
    )

    added_range_km = as_float(stats.get("addedRange"))
    added_energy_kwh = as_float(stats.get("usageElectricity"))
    minutes_to_complete = positive_int(stats.get("completeTime") or charge_i.get("time_to_complete_charge_min"))
    if minutes_to_complete is not None and minutes_to_complete > 10080:
        # Real frames use an epoch timestamp in completeTime; do not treat it as charging minutes.
        minutes_to_complete = None
    time_to_full_hours = as_float(charge_i.get("time_to_complete_charge"))
    if time_to_full_hours is None and minutes_to_complete is not None:
        time_to_full_hours = round(minutes_to_complete / 60.0, 2)
    if time_to_full_hours is not None and time_to_full_hours <= 0:
        time_to_full_hours = None

    gun_status = as_int(charge_i.get("charge_gun_status"))
    connector_status = as_int(charge_i.get("charge_connector_status"))
    charging_state = charging_state_name(charge_i.get("charging_state"))
    if (
        charging_state == "Unknown"
        and gun_status in (0, None)
        and connector_status not in CHARGE_CONNECTOR_ATTACHED
    ):
        charging_state = "Disconnected"
    is_charging = charging_state in ("Starting", "Charging")
    if is_charging:
        added_range_km = 0.0 if added_range_km is None else added_range_km
        added_energy_kwh = 0.0 if added_energy_kwh is None else added_energy_kwh
    # REST port-status flags are not enough by themselves: they can remain 2 when
    # the gun has been removed. Use charging state, gun and connector as the cable
    # attachment sources.
    plugged = (
        charging_state in ("Connected", "Charging", "Complete")
        or gun_status not in (0, None)
        or connector_status in (1, 2, 3, 4, 5, 6)
    )
    fast_charge = bool(power_kw is not None and power_kw >= DC_POWER_THRESHOLD_KW)
    charge_limit = as_int(charge_i.get("max_range_charge"))
    lock_status = as_int(charge_i.get("charge_gun_lock_status"))
    charge_latch = "Engaged" if lock_status == 1 else "Disengaged" if lock_status == 0 else None
    schedule_pending = as_int(charge_i.get("repeat_type")) not in (0, None)
    # TeslaMate stores drive power in drive_state.power. The domestic XPENG MQTT
    # subset does not expose instantaneous traction motor kW; mirror the upstream
    # integration: driving reports 0, while measured charger power is reported with
    # Tesla's negative charging convention.
    drive_power = 0
    if is_charging and power_kw is not None:
        drive_power = -int(round(power_kw))

    speed_kmh = as_float(drive_x.get("speed"))
    shift_code = as_int(drive_i.get("shift_state"))
    ext_i = instant.get("ext") or {}
    protect_i = instant.get("protectMode") or {}
    vehicle_mode = as_int(ext_i.get("vehicleMode"))
    # Field-calibrated on 2026-12-15 with stationary R/N/D/P samples: 1=D, 2=N,
    # 3=R, 4=P. Code 0 has not appeared and must not be guessed. When the gear
    # field itself is absent, ext.vehicleMode 2=Driving and 0=Parked provide the
    # upstream fallback; speed remains the last inference layer for an empty gear.
    shift_state = {1: "D", 2: "N", 3: "R", 4: "P"}.get(shift_code)
    if shift_state is None:
        if vehicle_mode == 2:
            shift_state = "D"
        elif vehicle_mode == 0:
            shift_state = "P"
    if speed_kmh is not None:
        if speed_kmh > 0.5 and shift_state in (None, "P"):
            shift_state = "D"
        elif shift_state is None:
            shift_state = "P"

    timestamp_ms = as_int(meta.get("timestamp_ms")) or int(time.time() * 1000)
    coord_type = as_int(drive_x.get("coordType"))
    coordinate_system = "GCJ-02" if coord_type == 2 else None

    charge_state = {
        "battery_level": soc,
        "usable_battery_level": soc,
        "battery_range": km_to_miles(range_km),
        "ideal_battery_range": km_to_miles(range_km),
        "est_battery_range": km_to_miles(range_km),
        "charging_state": charging_state,
        "charge_port_door_open": gun_status not in (0, None),
        "charge_port_latch": charge_latch,
        "charger_power": None if power_kw is None else int(round(power_kw)),
        "charger_voltage": None if voltage is None else int(round(voltage)),
        "charger_actual_current": None if current_a is None else int(round(current_a)),
        # Path 1: raw decimal samples kept alongside the legacy integer columns.
        # These keys are not consumed by TeslaMate's Ecto Charge schema and must
        # not be coerced into the integer legacy fields above.
        "charger_power_kw_raw": None if power_kw is None else round(power_kw, 2),
        "charger_voltage_raw": None if voltage is None else round(voltage, 2),
        "charger_current_raw": None if current_a is None else round(current_a, 2),
        "charge_miles_added": km_to_miles(added_range_km),
        "charge_miles_added_rated": km_to_miles(added_range_km),
        "charge_miles_added_ideal": km_to_miles(added_range_km),
        "charge_energy_added": added_energy_kwh,
        "minutes_to_complete": minutes_to_complete,
        "time_to_full_charge": time_to_full_hours,
        "charge_current_request": as_int(charge_i.get("electric_current_limit")),
        "charge_current_request_max": as_int(charge_i.get("electric_current_limit")),
        "charge_limit_soc": charge_limit,
        "charge_limit_soc_std": charge_limit,
        "charge_limit_soc_min": charge_limit,
        "charge_limit_soc_max": charge_limit,
        "charge_enable_request": is_charging,
        "user_charge_enable_request": is_charging,
        "charge_to_max_range": bool(charge_limit is not None and charge_limit >= 100),
        "max_range_charge_counter": 0,
        "scheduled_charging_pending": schedule_pending,
        "trip_charging": False,
        "fast_charger_present": fast_charge,
        "fast_charger_brand": "XPENG" if fast_charge else None,
        "fast_charger_type": "CCS" if fast_charge else None,
        "conn_charge_cable": "CCS" if plugged else None,
        "battery_heater_on": False,
        "not_enough_power_to_heat": False,
        "timestamp": timestamp_ms,
    }

    climate_state = {
        "inside_temp": as_float(hvac_i.get("hvac_inner_temp_float")),
        # Ambient outside temperature is not present in this domestic MQTT HVAC frame;
        # upstream fills it from a weather service or Home Assistant outside-temp entity.
        "outside_temp": as_float(hvac_i.get("outside_temp")),
        "is_climate_on": as_int(hvac_i.get("hvac_on")) == 1,
        "is_auto_conditioning_on": as_int(hvac_i.get("hvac_auto")) == 1,
        "is_preconditioning": False,
        "climate_keeper_mode": "off",
        "battery_heater": False,
        "battery_heater_no_power": False,
        "fan_status": as_int(hvac_i.get("hvac_wind_speed")),
        "driver_temp_setting": as_float(hvac_i.get("hvac_temp_float")),
        "passenger_temp_setting": as_float(hvac_i.get("hvac_temp_float")),
        "is_front_defroster_on": (
            as_int(hvac_i.get("hvac_defrost")) == 1
            or as_int(hvac_i.get("hvac_front_glass_heat_mode")) == 1
        ),
        "is_rear_defroster_on": False,
        "side_mirror_heaters": as_enabled(hvac_i.get("hvac_mirror_heat_mode")),
        "seat_heater_left": as_enabled(seat_i.get("driver_seat_heat")),
        "seat_heater_right": as_enabled(seat_i.get("passenger_seat_heat")),
        "seat_ventilation_left": as_enabled(seat_i.get("driver_seat_ventilation")),
        "seat_ventilation_right": as_enabled(seat_i.get("passenger_seat_ventilation")),
        "steering_wheel_heater": as_enabled(steering_i.get("steering_wheel_heat")),
        "quick_warm_on": as_int(hvac_i.get("hvac_quick_warm_mode")) == 1,
        "quick_cool_on": as_int(hvac_i.get("hvac_quick_cool_mode")) == 1,
        "timestamp": timestamp_ms,
    }

    drive_state = {
        "latitude": lat,
        "longitude": lng,
        "heading": as_float(drive_x.get("angle")),
        "speed": kmh_to_mph(as_float(drive_x.get("speed"))),
        "power": drive_power,
        "shift_state": shift_state,
        "timestamp": timestamp_ms,
    }

    vehicle_state = {
        "odometer": km_to_miles(odometer_km),
        "locked": as_int(door_i.get("driver_door_lock_st")) == 1,
        "driver_door_open": as_int(door_i.get("driver_door_ajar_st")) == 1,
        "passenger_door_open": as_int(door_i.get("passenger_door_ajar_st")) == 1,
        "rear_left_door_open": as_int(door_i.get("rear_left_door_ajar_st")) == 1,
        "rear_right_door_open": as_int(door_i.get("rear_right_door_ajar_st")) == 1,
        "trunk_open": as_int(tail_i.get("tail_status")) == 2,
        "frunk_open": as_int(door_i.get("bonnet_ajar_st")) == 1,
        "windows_open": any(
            as_int(window_i.get(key)) == 1
            for key in ("driver_window_st", "passenger_window_st", "rear_left_window_st", "rear_right_window_st")
        ),
        "fd_window": status_flag(window_i.get("driver_window_st")),
        "fp_window": status_flag(window_i.get("passenger_window_st")),
        "rd_window": status_flag(window_i.get("rear_left_window_st")),
        "rp_window": status_flag(window_i.get("rear_right_window_st")),
        "rt": 1 if as_int(tail_i.get("tail_status")) == 2 else 0,
        "sentry_camera_status": _sentry_camera(ext_i),
        "sentry_protect_mode_status": _sentry_protect(protect_i),
        "sentry_mode": _sentry_mode(ext_i, protect_i),
        "sentry_source": _sentry_source(ext_i, protect_i),
        "is_user_present": False,
        "tpms_pressure_fl": kpa_to_bar(tpms_i.get("tpms_pressure_fl")),
        "tpms_pressure_fr": kpa_to_bar(tpms_i.get("tpms_pressure_fr")),
        "tpms_pressure_rl": kpa_to_bar(tpms_i.get("tpms_pressure_rl")),
        "tpms_pressure_rr": kpa_to_bar(tpms_i.get("tpms_pressure_rr")),
        "tpms_soft_warning_fl": as_int(tpms_i.get("tpms_pressure_fl_warn")) == 1,
        "tpms_soft_warning_fr": as_int(tpms_i.get("tpms_pressure_fr_warn")) == 1,
        "tpms_soft_warning_rl": as_int(tpms_i.get("tpms_pressure_rl_warn")) == 1,
        "tpms_soft_warning_rr": as_int(tpms_i.get("tpms_pressure_rr_warn")) == 1,
        "car_version": car_version,
        "software_update": {
            "status": as_str(ota.get("status")) or "",
            "version": car_version,
            "download_perc": None,
            "install_perc": None,
            "expected_duration_sec": None,
            "scheduled_time_ms": None,
        },
        "timestamp": timestamp_ms,
    }

    vehicle_id = str(vehicle.get("vehicle_id") or vehicle.get("vid") or "1")
    eid = str(vehicle.get("eid") or vehicle_id)
    appearance = vehicle.get("vehicleAppearance") or {}
    functions = vehicle.get("function") or {}
    wheel_type = None
    if functions.get("WHEEL_SIZE_20"):
        wheel_type = "20-inch"
    elif functions.get("WHEEL_SIZE_18"):
        wheel_type = "18-inch"

    vehicle_config = {
        "car_type": vehicle.get("vehicleTypeCode") or "XPENG",
        "trim_badging": vehicle.get("trim") or vehicle.get("vehicleTypeName") or "G6",
        "eu_vehicle": False,
        "exterior_color": as_str(appearance.get("vehicleColorCode")),
        "wheel_type": wheel_type,
        "spoiler_type": None,
        "timestamp": timestamp_ms,
    }

    return {
        "id": int(eid) if eid.isdigit() else eid,
        "vehicle_id": int(vehicle_id) if vehicle_id.isdigit() else vehicle_id,
        "vin": vehicle.get("vin"),
        "display_name": vehicle.get("display_name") or vehicle.get("vin") or "XPENG",
        "state": meta.get("state") or "online",
        "api_version": 1,
        "in_service": False,
        "option_codes": "",
        "color": None,
        "access_type": "OWNER",
        "tokens": [],
        "backseat_token": None,
        "backseat_token_updated_at": None,
        "charge_state": charge_state,
        "climate_state": climate_state,
        "drive_state": drive_state,
        "vehicle_state": vehicle_state,
        "vehicle_config": vehicle_config,
        "gui_settings": {
            "gui_distance_units": "mi/hr",
            "gui_temperature_units": "C",
            "gui_charge_rate_units": "mi/hr",
            "gui_24_hour_time": True,
            "gui_range_display": "Rated",
            "timestamp": timestamp_ms,
        },
        "meta": {
            "source": meta.get("source") or "fixture",
            "mqtt_connected": bool(meta.get("mqtt_connected", False)),
            "data_timestamp": meta.get("data_timestamp"),
            "timestamp_ms": meta.get("timestamp_ms"),
            "coordinate_system": coordinate_system,
        },
    }
