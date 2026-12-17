"""Wire the REST session, MQTT collector and Provider snapshot store together.

This orchestrator keeps the domestic protocol inside the adapter. The Provider
HTTP layer only reads the latest normalized snapshot; it never calls the
vehicle-control methods exposed by the domestic broker.
"""

from __future__ import annotations

import os
import threading
import time
import urllib.error
from typing import Any, Mapping

from . import mapping, mqtt, snapshot
from .provider import SnapshotStore
from .session import RestSession
from .weather import fetch_current_temperature_gcj02


class AdapterService:
    def __init__(self, session: RestSession, store: SnapshotStore | None = None) -> None:
        self.session = session
        self.store = store or SnapshotStore()
        self.rest_snapshot: dict[str, Any] = {}
        self.collector: mqtt.MqttCollector | None = None
        self.last_error: str | None = None
        self._store_lock = threading.Lock()
        self._stop = threading.Event()
        self._rest_thread: threading.Thread | None = None
        self._mqtt_retry_thread: threading.Thread | None = None
        self._weather_thread: threading.Thread | None = None
        self.outside_temp_c: float | None = None
        self.outside_temp_fetched_at: float | None = None
        self.weather_source = "open-meteo"
        self.weather_last_error: str | None = None
        self._previous_charge_state: str | None = None

    @property
    def ready(self) -> bool:
        return bool(self.rest_snapshot) and bool(self.session.vehicle)

    def refresh_rest_snapshot(self, *, keep_live: bool = False) -> dict[str, Any]:
        """Read the latest REST widget snapshot and publish it to the store."""

        self.session.select_vehicle()
        widget = self.session.widget_state(self.session.vehicle_type_code())
        self.rest_snapshot = snapshot.build_rest_snapshot(self.session.vehicle, widget)
        with self._store_lock:
            if keep_live and self.store.raw:
                merged = snapshot.merge_rest_into_live(self.store.raw, self.rest_snapshot)
                self.store.update(merged)
            else:
                self.store.update(self.rest_snapshot)

            # A REST widget poll proves the cloud session returned current state;
            # refresh the snapshot age so the relay does not keep treating a parked
            # panel session as stale merely because the last MQTT push was old.
            now_ms = int(time.time() * 1000)
            meta = self.store.raw.setdefault("meta", {})
            meta["timestamp_ms"] = now_ms
            meta["rest_refresh_ms"] = now_ms
        return self.rest_snapshot

    def _section_ages(self, latest: Mapping[str, Any]) -> dict[str, float | None]:
        meta = latest.get("meta") if isinstance(latest.get("meta"), Mapping) else {}
        sections = meta.get("sections") if isinstance(meta.get("sections"), Mapping) else {}
        now_ms = time.time() * 1000
        ages: dict[str, float | None] = {}
        for section, entry in sections.items():
            if isinstance(entry, Mapping) and entry.get("updated_ms") is not None:
                ages[section] = max(0.0, round((now_ms - float(entry["updated_ms"])) / 1000.0, 1))
            else:
                ages[section] = None
        return ages

    def health(self) -> dict[str, Any]:
        raw = self.store.raw
        latest = self.store.snapshot()
        drive_state = latest.get("drive_state") or {}
        charge_state = latest.get("charge_state") or {}
        charging_state = charge_state.get("charging_state")
        charger_power = charge_state.get("charger_power")
        meta = latest.get("meta") or {}
        timestamp_ms = meta.get("timestamp_ms")
        data_age = None if timestamp_ms is None else max(0.0, round(time.time() - timestamp_ms / 1000.0, 1))

        collector = self.collector
        tcp_connected = bool(collector and collector.connected)
        meta_connected = bool(meta.get("mqtt_connected"))
        mqtt_connected = tcp_connected and meta_connected
        last_message_ms = getattr(collector, "last_message_ms", None)
        last_drive_ms = getattr(collector, "last_drive_ms", None)
        message_age = None if last_message_ms is None else max(0.0, round(time.time() - last_message_ms / 1000.0, 1))
        drive_age = None if last_drive_ms is None else max(0.0, round(time.time() - last_drive_ms / 1000.0, 1))
        rest_age = data_age
        if collector is not None:
            telemetry_age = message_age if tcp_connected and message_age is not None else rest_age
        else:
            telemetry_age = rest_age
        stale_after = int(os.environ.get("XPENG_MESSAGE_STALE_AFTER_SECONDS", "180"))
        mqtt_stale = bool(
            tcp_connected and message_age is not None and message_age > stale_after
        )
        section_ages = self._section_ages(raw)

        return {
            "ready": self.ready,
            "vehicle_id": latest.get("vehicle_id"),
            "vin": latest.get("vin"),
            "source": meta.get("source"),
            "mqtt_connected": mqtt_connected,
            "mqtt_tcp_connected": tcp_connected,
            "mqtt_messages": getattr(collector, "messages", 0),
            "mqtt_message_age_seconds": message_age,
            "mqtt_last_drive_age_seconds": drive_age,
            "mqtt_last_latitude": getattr(collector, "last_latitude", None),
            "mqtt_last_longitude": getattr(collector, "last_longitude", None),
            "mqtt_last_speed_kmh": getattr(collector, "last_speed_kmh", None),
            "mqtt_last_shift_state": drive_state.get("shift_state"),
            "mqtt_charging_state": charging_state,
            "mqtt_is_charging": charging_state in {"Starting", "Charging"},
            "mqtt_charger_power_kw": charger_power,
            "mqtt_stale": mqtt_stale,
            "mqtt_section_ages": section_ages,
            "mqtt_vehicle_state": latest.get("vehicle_state") or {},
            "mqtt_charge_state": latest.get("charge_state") or {},
            "mqtt_climate_state": latest.get("climate_state") or {},
            "state": "online" if mqtt_connected else "offline",
            "rest_data_age_seconds": rest_age,
            "data_age_seconds": telemetry_age,
            "outside_temp_c": self.outside_temp_c,
            "outside_temp_age_seconds": (
                None if self.outside_temp_fetched_at is None
                else max(0.0, round(time.time() - self.outside_temp_fetched_at, 1))
            ),
            "weather_source": self.weather_source,
            "weather_error": self.weather_last_error,
            "last_error": self.last_error,
        }

    @staticmethod
    def _live_charge_state(live: Mapping[str, Any]) -> str | None:
        instant = live.get("instant")
        charge = instant.get("charge") if isinstance(instant, Mapping) else None
        if not isinstance(charge, Mapping) or charge.get("charging_state") is None:
            return None
        return mapping.charging_state_name(charge.get("charging_state"))

    def on_live_snapshot(self, live: dict[str, Any]) -> None:
        current_state = self._live_charge_state(live)
        active_states = {"Connected", "Starting", "Charging"}
        inactive_states = {"Disconnected", "Complete", "Error", "Stopped", "Unknown"}
        if (
            current_state in active_states
            and self._previous_charge_state in inactive_states | {None}
        ):
            instant = live.setdefault("instant", {})
            charge = instant.setdefault("charge", {})
            instant["chargeStatistics"] = {"usageElectricity": 0.0, "addedRange": 0.0}
            charge.pop("chargeStatistics", None)
        if current_state is not None:
            self._previous_charge_state = current_state

        with self._store_lock:
            previous = self.store.raw
            merged_live = snapshot.merge_mqtt_snapshot(previous, live)
            merged = snapshot.merge_rest_into_live(merged_live, self.rest_snapshot)
            self.store.update(merged)

    def start_mqtt(self) -> None:
        credentials = self.session.mqtt_account()
        self.collector = mqtt.MqttCollector(
            credentials,
            uid=self.session.uid,
            vin=self.session.vin,
            on_snapshot=self.on_live_snapshot,
        )
        self.collector.start()
        self.collector.request_full_status()
        self._start_background_tasks()

    def stop_mqtt(self) -> None:
        self._stop.set()
        if self._rest_thread is not None:
            self._rest_thread.join(timeout=2)
        if self._mqtt_retry_thread is not None:
            self._mqtt_retry_thread.join(timeout=2)
        if self._weather_thread is not None:
            self._weather_thread.join(timeout=3)
        self._rest_thread = None
        self._mqtt_retry_thread = None
        self._weather_thread = None
        if self.collector is not None:
            self.collector.stop()
            self.collector = None

    def _start_background_tasks(self) -> None:
        if self._rest_thread is None:
            self._rest_thread = threading.Thread(target=self._rest_loop, daemon=True)
            self._rest_thread.start()
        if self._mqtt_retry_thread is None:
            self._mqtt_retry_thread = threading.Thread(target=self._mqtt_retry_loop, daemon=True)
            self._mqtt_retry_thread.start()
        if self._weather_thread is None and self._weather_enabled():
            self._weather_thread = threading.Thread(target=self._weather_loop, daemon=True)
            self._weather_thread.start()

    @staticmethod
    def _weather_enabled() -> bool:
        return os.environ.get("XPENG_WEATHER_PROVIDER", "open-meteo").strip().lower() in {
            "open-meteo",
            "openmeteo",
            "public",
        }

    def _latest_gcj_position(self) -> tuple[float | None, float | None]:
        with self._store_lock:
            raw = dict(self.store.raw)
        interval = raw.get("interval") or {}
        drive = interval.get("drive") or {}
        latitude = drive.get("latitude")
        longitude = drive.get("longitude")
        coord_valid = drive.get("coordValid")
        if coord_valid is False:
            return None, None
        try:
            lat = float(latitude) if latitude is not None else None
            lng = float(longitude) if longitude is not None else None
        except (TypeError, ValueError):
            return None, None
        if lat is None or lng is None or lat == 0 or lng == 0:
            return None, None
        return lng, lat

    def _refresh_weather_once(self) -> None:
        lng, lat = self._latest_gcj_position()
        if lng is None or lat is None:
            self.weather_last_error = "no_valid_position"
            return
        try:
            temperature = fetch_current_temperature_gcj02(lng, lat)
            if temperature is None:
                raise RuntimeError("weather response did not include temperature_2m")
            self.outside_temp_c = temperature
            self.outside_temp_fetched_at = time.time()
            self.weather_last_error = None
            now_ms = int(self.outside_temp_fetched_at * 1000)
            with self._store_lock:
                raw = dict(self.store.raw)
                instant = raw.setdefault("instant", {})
                hvac = instant.setdefault("hvac", {})
                hvac["outside_temp"] = temperature
                meta = raw.setdefault("meta", {})
                meta["weather_outside_temp_c"] = temperature
                meta["weather_outside_temp_ms"] = now_ms
                meta["weather_source"] = self.weather_source
                self.store.update(raw)
        except (urllib.error.URLError, TimeoutError, RuntimeError, ValueError, TypeError) as exc:
            self.weather_last_error = f"{type(exc).__name__}: {exc}"

    def _weather_loop(self) -> None:
        interval = max(60.0, float(os.environ.get("XPENG_WEATHER_INTERVAL_SECONDS", "600")))
        self._refresh_weather_once()
        while not self._stop.wait(30.0 if self.outside_temp_c is None else interval):
            self._refresh_weather_once()

    def _rest_loop(self) -> None:
        rest_interval = max(10.0, float(os.environ.get("XPENG_REST_INTERVAL_SECONDS", "10")))
        self._refresh_rest_once()
        while not self._stop.wait(rest_interval):
            self._refresh_rest_once()

    def _refresh_rest_once(self) -> None:
        try:
            self.refresh_rest_snapshot(keep_live=True)
        except Exception as exc:  # keep Provider HTTP API available
            self.last_error = f"{type(exc).__name__}: {exc}"

    def _mqtt_retry_loop(self) -> None:
        status_interval = max(5, int(os.environ.get("XPENG_FULL_STATUS_INTERVAL_SECONDS", "60")))
        retry_interval = max(5.0, float(os.environ.get("XPENG_MQTT_RETRY_INTERVAL_SECONDS", "5")))
        next_status_at = time.monotonic()
        while not self._stop.wait(retry_interval):
            collector = self.collector
            if collector and collector.connected:
                if collector.messages == 0 or time.monotonic() >= next_status_at:
                    collector.request_full_status()
                    next_status_at = time.monotonic() + status_interval
