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


ACTIVE_CHARGE_STATES = {"Connected", "Starting", "Charging"}
INACTIVE_CHARGE_STATES = {"Disconnected", "Complete", "Error", "Stopped", "Unknown"}
USABLE_BATTERY_ENV = "XPENG_USABLE_BATTERY_KWH"


def _optional_float_safe(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


class AdapterService:
    def __init__(self, session: RestSession, store: SnapshotStore | None = None) -> None:
        self.session = session
        self.store = store or SnapshotStore()
        self.rest_snapshot: dict[str, Any] = {}
        self.collector: mqtt.MqttCollector | None = None
        self.mqtt_credentials: dict[str, Any] | None = None
        self._collector_lock = threading.Lock()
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
        self._usable_battery_kwh: float | None = self._resolve_usable_battery_kwh()
        self._session_active: bool = False
        self._session_start_soc: int | None = None
        self._session_start_range_km: float | None = None
        self._session_start_ms: int | None = None
        self._session_energy_source: str | None = None
        # Path 1: wall-side energy integrated from the raw decimal charger power
        # (not the legacy integer charger_power column). Kept in session memory;
        # it is not written to the TeslaMate charges/processes tables.
        self._session_wall_energy_kwh_raw: float = 0.0
        self._session_last_frame_ms: int | None = None

    @staticmethod
    def _resolve_usable_battery_kwh() -> float | None:
        """Read configured usable battery capacity; no hardcoded fallback.

        The vehicle MQTT/REST frames audited do not expose a usable-kWh field.
        Capacity therefore comes only from the explicit environment variable;
        when it is absent or non-positive the session estimate stays disabled
        rather than guessing a default pack size.
        """
        raw = os.environ.get(USABLE_BATTERY_ENV, "").strip()
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None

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
            "mqtt_credential_expires_at": (
                self.mqtt_credentials.get('expires_at') if self.mqtt_credentials else None
            ),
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
            "mqtt_charge_session": {
                "active": self._session_active,
                "start_soc": self._session_start_soc,
                "start_range_km": self._session_start_range_km,
                "energy_source": self._session_energy_source,
                "energy_used_kwh_raw": round(self._session_wall_energy_kwh_raw, 2),
                "usable_battery_kwh": self._usable_battery_kwh,
                "capacity_source": (
                    "env-config" if self._usable_battery_kwh is not None else "unavailable"
                ),
            },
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

    @staticmethod
    def _frame_soc(live: Mapping[str, Any]) -> int | None:
        instant = live.get("instant") if isinstance(live.get("instant"), Mapping) else {}
        charge = instant.get("charge") if isinstance(instant.get("charge"), Mapping) else {}
        return mapping.as_int(charge.get("battery_soc"))

    @staticmethod
    def _frame_range_km(live: Mapping[str, Any]) -> float | None:
        instant = live.get("instant") if isinstance(live.get("instant"), Mapping) else {}
        odometer = instant.get("odometer") if isinstance(instant.get("odometer"), Mapping) else {}
        charge = instant.get("charge") if isinstance(instant.get("charge"), Mapping) else {}
        return mapping.as_float(
            odometer.get("avalible_driving_distance") or charge.get("max_range_charge")
        )

    @staticmethod
    def _frame_timestamp_ms(live: Mapping[str, Any]) -> int | None:
        meta = live.get("meta") if isinstance(live.get("meta"), Mapping) else {}
        value = mapping.as_int(meta.get("timestamp_ms"))
        return value

    @staticmethod
    def _stats_block(live: Mapping[str, Any]) -> Mapping[str, Any] | None:
        instant = live.get("instant") if isinstance(live.get("instant"), Mapping) else {}
        charge = instant.get("charge") if isinstance(instant.get("charge"), Mapping) else {}
        stats = instant.get("chargeStatistics") or charge.get("chargeStatistics")
        return stats if isinstance(stats, Mapping) else None

    @staticmethod
    def _reset_stats_block(live: dict[str, Any]) -> None:
        instant = live.setdefault("instant", {})
        charge = instant.setdefault("charge", {})
        instant["chargeStatistics"] = {"usageElectricity": 0.0, "addedRange": 0.0}
        charge.pop("chargeStatistics", None)

    def _estimate_session_energy(self, soc: int | None) -> tuple[float, str]:
        if (
            self._usable_battery_kwh is None
            or self._session_start_soc is None
            or soc is None
        ):
            return 0.0, "capacity-unavailable"
        soc_delta = max(0, soc - self._session_start_soc)
        energy = round(soc_delta / 100.0 * self._usable_battery_kwh, 2)
        return energy, "soc-estimate"

    def _update_session_stats(self, live: dict[str, Any], soc: int | None) -> None:
        stats = self._stats_block(live)
        vehicle_energy = mapping.as_float(stats.get("usageElectricity")) if stats else None
        vehicle_range = mapping.as_float(stats.get("addedRange")) if stats else None

        # A retained previous-session block keeps its old completeTime. Treat a
        # completeTime older than this session's start frame as stale and drop
        # it instead of letting the deep merge resurrect the last session value.
        stale = False
        if stats and self._session_start_ms is not None:
            complete_ms = mapping.as_float(stats.get("completeTime"))
            if complete_ms is not None and complete_ms < self._session_start_ms:
                stale = True

        instant = live.setdefault("instant", {})
        charge = instant.setdefault("charge", {})
        previous_source = self._session_energy_source
        # A vehicle session block is trusted only when it carries its own
        # completeTime; a block without one is our session baseline or a
        # partial frame, so the SOC-delta estimate owns that baseline.
        fresh_vehicle = bool(stats and stats.get("completeTime") is not None)

        if stale:
            instant.pop("chargeStatistics", None)
            charge.pop("chargeStatistics", None)
            energy, source = self._estimate_session_energy(soc)
            added_range = 0.0
        elif fresh_vehicle and vehicle_energy is not None:
            energy, source = vehicle_energy, "vehicle"
            added_range = vehicle_range if vehicle_range is not None else 0.0
        else:
            energy, source = self._estimate_session_energy(soc)
            added_range = 0.0

        self._session_energy_source = source
        instant["chargeStatistics"] = {
            "usageElectricity": round(float(energy), 2),
            "addedRange": None if added_range is None else round(float(added_range), 2),
            "energy_source": source,
        }
        if source != previous_source:
            print(
                f"XPENG charge session energy source={source}; "
                f"energy_kwh={energy} start_soc={self._session_start_soc} soc={soc} "
                f"usable_kwh={self._usable_battery_kwh}",
                flush=True,
            )

    def _integrate_raw_wall_energy(
        self, live: Mapping[str, Any], frame_ms: int | None
    ) -> None:
        """Accumulate wall-side kWh from raw decimal charger power in session memory.

        The legacy integer ``charger_power`` column must not be used for this
        integral. The result is exposed on the health snapshot only; TeslaMate's
        DB-side ``charge_energy_used`` remains computed by the upstream Elixir
        process from the stored legacy charge rows.
        """
        interval = live.get("interval") if isinstance(live.get("interval"), Mapping) else {}
        charge_x = interval.get("charge") if isinstance(interval.get("charge"), Mapping) else {}
        current_a = mapping.positive_float(charge_x.get("electricity"))
        voltage = mapping.positive_float(charge_x.get("voltage"))
        power_kw = mapping._charge_power_kw(
            charge_x.get("charge_rate"), voltage, current_a, charge_x.get("power")
        )
        now_ms = frame_ms or int(time.time() * 1000)
        last_ms = self._session_last_frame_ms
        if last_ms is not None and power_kw is not None:
            dt_s = max(0.0, (now_ms - last_ms) / 1000.0)
            if dt_s <= 600.0:
                self._session_wall_energy_kwh_raw = round(
                    self._session_wall_energy_kwh_raw + power_kw * dt_s / 3600.0, 2
                )
        self._session_last_frame_ms = now_ms

    def on_live_snapshot(self, live: dict[str, Any]) -> None:
        current_state = self._live_charge_state(live)
        soc = self._frame_soc(live)
        range_km = self._frame_range_km(live)
        frame_ms = self._frame_timestamp_ms(live)
        previous_state = self._previous_charge_state

        entering_session = (
            current_state in ACTIVE_CHARGE_STATES
            and previous_state in INACTIVE_CHARGE_STATES | {None}
        )
        connected_to_charging = (
            previous_state == "Connected" and current_state == "Charging"
        )

        if entering_session:
            self._session_start_soc = soc
            self._session_start_range_km = range_km
            self._session_start_ms = frame_ms
            self._session_active = True
            self._session_energy_source = None
            self._session_wall_energy_kwh_raw = 0.0
            self._session_last_frame_ms = None
            self._reset_stats_block(live)
            print(
                f"XPENG charge session start: {previous_state}->{current_state}; "
                f"reset usageElectricity/addedRange; start_soc={soc} start_range_km={range_km}",
                flush=True,
            )
        elif connected_to_charging:
            # The session baseline was already reset on the Connected entry;
            # this transition only records the state change and must not wipe
            # a fresh vehicle stats block that arrived on this frame.
            print(
                f"XPENG charge session transition Connected->Charging; "
                f"start_soc={self._session_start_soc}",
                flush=True,
            )

        if self._session_active and current_state in ACTIVE_CHARGE_STATES:
            self._update_session_stats(live, soc)
            self._integrate_raw_wall_energy(live, frame_ms)
        elif current_state in INACTIVE_CHARGE_STATES:
            if self._session_active:
                print(
                    f"XPENG charge session end: {previous_state}->{current_state}; "
                    f"energy_source={self._session_energy_source} "
                    f"energy_used_kwh_raw={self._session_wall_energy_kwh_raw}",
                    flush=True,
                )
            self._session_active = False
            self._session_start_soc = None
            self._session_start_range_km = None
            self._session_start_ms = None
            self._session_energy_source = None
            self._session_last_frame_ms = None

        if current_state is not None:
            self._previous_charge_state = current_state

        with self._store_lock:
            previous = self.store.raw
            merged_live = snapshot.merge_mqtt_snapshot(previous, live)
            merged = snapshot.merge_rest_into_live(merged_live, self.rest_snapshot)
            self.store.update(merged)

    def start_mqtt(self) -> None:
        self.mqtt_credentials = dict(self.session.mqtt_account())
        self._start_mqtt_collector(self.mqtt_credentials)
        self._start_background_tasks()

    def _mqtt_renew_margin_seconds(self) -> float:
        return max(0.0, float(os.environ.get("XPENG_MQTT_RENEW_MARGIN_SECONDS", "300")))

    @staticmethod
    def _same_mqtt_credentials(
        old: Mapping[str, Any] | None, new: Mapping[str, Any]
    ) -> bool:
        if not old:
            return False
        fields = ("client_id", "username", "password", "server")
        return all(str(old.get(field)) == str(new.get(field)) for field in fields)

    def _start_mqtt_collector(self, credentials: Mapping[str, Any]) -> None:
        with self._collector_lock:
            old_collector = self.collector
            self.collector = mqtt.MqttCollector(
                dict(credentials),
                uid=self.session.uid,
                vin=self.session.vin,
                on_snapshot=self.on_live_snapshot,
            )
        if old_collector is not None:
            old_collector.stop()
        self.collector.start()
        self.collector.request_full_status()

    def _ensure_mqtt_credentials(self) -> None:
        """Refresh MQTT credentials before expiry; rebuild the collector only on change."""
        if not self.session.mqtt_credentials_expiring(self._mqtt_renew_margin_seconds()):
            return

        credentials = self.session.mqtt_account(force=True)
        with self._collector_lock:
            old_collector = self.collector
            old_credentials = self.mqtt_credentials
            self.mqtt_credentials = dict(credentials)
            changed = not self._same_mqtt_credentials(old_credentials, credentials)
            if changed:
                self.collector = mqtt.MqttCollector(
                    dict(credentials),
                    uid=self.session.uid,
                    vin=self.session.vin,
                    on_snapshot=self.on_live_snapshot,
                )
        if changed:
            if old_collector is not None:
                old_collector.stop()
            self.collector.start()
            self.collector.request_full_status()
        print(
            "XPENG MQTT credentials refreshed; "
            f"client_id_present={bool(credentials.get('client_id'))} "
            f"expires_at={credentials.get('expires_at')}",
            flush=True,
        )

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
            self.last_error = None
        except Exception as exc:  # keep Provider HTTP API available
            self.last_error = f"{type(exc).__name__}: {exc}"

    def _active_status_interval(self) -> int:
        """Fast MQTT cadence while driving, charging or HVAC/climate on."""
        return max(5, int(os.environ.get("XPENG_FULL_STATUS_INTERVAL_SECONDS", "5")))

    def _parked_status_interval(self) -> int:
        """Slow MQTT cadence while parked: P gear, speed ~0, not charging, climate off."""
        return max(30, int(os.environ.get("XPENG_PARKED_STATUS_INTERVAL_SECONDS", "120")))

    def _is_vehicle_active(self) -> bool:
        latest = self.store.snapshot()
        drive_state = latest.get("drive_state") or {}
        charge_state = latest.get("charge_state") or {}
        climate_state = latest.get("climate_state") or {}

        shift = drive_state.get("shift_state")
        # collector keeps raw km/h; drive_state.speed is mph-normalized, prefer km/h.
        speed = _optional_float_safe(getattr(self.collector, "last_speed_kmh", None))
        charging = charge_state.get("charging_state") in {"Starting", "Charging"}
        climate_on = bool(climate_state.get("is_climate_on"))

        if shift in {"D", "R", "N"}:
            return True
        if speed is not None and speed > 0.5:
            return True
        if charging:
            return True
        if climate_on:
            return True
        return False

    def _mqtt_retry_loop(self) -> None:
        retry_interval = max(5.0, float(os.environ.get("XPENG_MQTT_RETRY_INTERVAL_SECONDS", "5")))
        stale_after = max(60.0, float(os.environ.get("XPENG_MESSAGE_STALE_AFTER_SECONDS", "180")))
        reconnect_after = max(stale_after * 3.0, 600.0)
        next_status_at = time.monotonic()
        prev_active = False
        last_transition_at = 0.0
        while not self._stop.wait(retry_interval):
            try:
                self._ensure_mqtt_credentials()
            except Exception as exc:  # keep the Provider HTTP API available
                self.last_error = f"{type(exc).__name__}: {exc}"
            collector = self.collector
            if collector and collector.connected:
                message_age = None
                if collector.last_message_ms is not None:
                    message_age = time.time() - collector.last_message_ms / 1000.0
                if collector.messages > 0 and message_age is not None and message_age > reconnect_after:
                    print(
                        f"XPENG MQTT no accepted frame for {message_age:.1f}s; reconnecting",
                        flush=True,
                    )
                    old_collector = collector
                    try:
                        self._ensure_mqtt_credentials()
                    except Exception as exc:  # keep the Provider HTTP API available
                        self.last_error = f"{type(exc).__name__}: {exc}"
                    collector = self.collector
                    if collector is not old_collector:
                        next_status_at = time.monotonic()
                        prev_active = False
                        continue
                    collector.reconnect()
                    next_status_at = time.monotonic()
                    prev_active = False
                    continue
                active = self._is_vehicle_active()
                interval = self._active_status_interval() if active else self._parked_status_interval()
                now = time.monotonic()
                if active and not prev_active and (now - last_transition_at) >= max(interval, 15.0):
                    collector.request_full_status()
                    next_status_at = now + interval
                    last_transition_at = now
                    print(
                        "XPENG active transition parked->driving: immediate full-status request",
                        flush=True,
                    )
                elif collector.messages == 0 or now >= next_status_at:
                    collector.request_full_status()
                    next_status_at = now + interval
                prev_active = active
