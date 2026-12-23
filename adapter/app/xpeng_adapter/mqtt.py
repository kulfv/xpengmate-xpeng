"""Domestic XPENG MQTT collector.

The collector subscribes to the account's vehicle-state topics, merges ``st=19``
frames into the latest snapshot, and sends only read-only ``service_type=19``
full-status requests. Locking, climate, windows, charging control, sentry and
camera commands remain disabled until a later authorized stage.
"""

from __future__ import annotations

import json
import os
import random
import ssl
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from . import freshness, snapshot

try:  # pragma: no cover - import depends on container requirements
    import paho.mqtt.client as mqtt  # type: ignore
except ImportError:  # pragma: no cover
    mqtt = None  # type: ignore

TAKEOVER_SERVICE_TYPE = 17


def _optional_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None
TAKEOVER_CODE = 4003007
LIVE_DIR = Path(os.environ.get("XPENG_MAIN_LIVE_DIR", "/data/engine/data/main"))
FRAME_DIR = LIVE_DIR / "mqtt-frames"
DIAG_DIR = LIVE_DIR / "diag-mqtt"
FRAME_RETENTION = max(0, int(os.environ.get("XPENG_MQTT_FRAME_RETENTION", "500")))
DIAG_RETENTION = max(0, int(os.environ.get("XPENG_MQTT_DIAG_RETENTION", "200")))


def _prune_payload_dir(directory: Path, retention: int) -> None:
    """Keep only the newest diagnostic/raw frame files to avoid unbounded growth."""
    if retention <= 0 or not directory.exists():
        return
    try:
        files = sorted(path for path in directory.iterdir() if path.is_file())
        for old_path in files[: max(0, len(files) - retention)]:
            old_path.unlink(missing_ok=True)
    except OSError:
        return


class MqttCollector:
    def __init__(
        self,
        credentials: Mapping[str, Any],
        *,
        uid: str,
        vin: str,
        device_id: str = "",
        on_snapshot: Callable[[dict[str, Any]], None],
    ) -> None:
        self.credentials = dict(credentials)
        self.uid = uid
        self.vin = vin
        self.device_id = device_id or self._device_id_from_client_id(
            self.credentials.get("client_id", "")
        )
        self.on_snapshot = on_snapshot
        self._client: Any = None
        self.tracker = freshness.FreshnessTracker()
        self.connected = False
        self.messages = 0
        self.last_message_ms: int | None = None
        self.last_drive_ms: int | None = None
        self.last_latitude: float | None = None
        self.last_longitude: float | None = None
        self.last_speed_kmh: float | None = None
        self._subscribed = threading.Event()
        self._pending_subscriptions: dict[int, str] = {}

    @staticmethod
    def _device_id_from_client_id(client_id: str) -> str:
        parts = client_id.split(":")
        return parts[3] if len(parts) >= 4 else ""

    def _topics(self) -> list[str]:
        # Proven domestic downlink topics from the independent reference: the exact
        # user topics and the device push topic. Wildcards and guessed exact VIN/device
        # subtopics are rejected by this broker ACL and are not retained.
        topics = [
            f"Xmart/Msg/User/{self.uid}",
            f"Mona/Msg/User/{self.uid}",
        ]
        if self.device_id:
            topics.append(f"Xp/Msg/Push/{self.device_id}")
        return topics

    def _tls_context(self) -> ssl.SSLContext:
        # The domestic broker reference probes skip server-certificate chain
        # verification; authentication is handled by the MQTT username/password.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        return context

    def start(self) -> Any:
        if mqtt is None:
            raise RuntimeError("paho-mqtt 未安装；请在容器 requirements 中启用 paho-mqtt")

        host, _, raw_port = self.credentials.get("server", "iot-app.xiaopeng.com:8883").partition(":")
        # The deployed domestic credential advertises 8887; the standalone diagnostic on
        # 8887 received accepted vehicle frames, while forcing 8883 connected but stayed
        # silent. Keep the credential port unless XPENG_MQTT_PORT explicitly overrides it.
        port = os.environ.get("XPENG_MQTT_PORT") or raw_port or "8883"
        client_id = self.credentials.get("client_id", "") + ":2.0:V5.19.0:com.xiaopeng.probe"
        self._client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=client_id,
            protocol=mqtt.MQTTv311,
        )
        self._client.username_pw_set(
            self.credentials.get("username", ""),
            self.credentials.get("password", ""),
        )
        print(f"XPENG MQTT broker={host}:{port}", flush=True)
        self._client.tls_set_context(self._tls_context())
        self._client.tls_insecure_set(True)
        self._client.on_connect = self._on_connect
        self._client.on_subscribe = self._on_subscribe
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message
        self._client.reconnect_delay_set(min_delay=5, max_delay=30)
        self._client.connect(host, int(port or 8883), keepalive=30)
        self._client.loop_start()
        return self._client

    def _on_connect(self, client: Any, _userdata: Any, _flags: Any, rc: Any, _properties: Any = None) -> None:
        rc_value = int(getattr(rc, "value", rc))
        self.connected = rc_value == 0
        self._subscribed.clear()
        print(f"XPENG MQTT connect rc={rc_value} connected={self.connected}", flush=True)
        if self.connected:
            self._pending_subscriptions.clear()
            for topic in self._topics():
                subscribe_result = client.subscribe(topic, qos=1)
                if subscribe_result and subscribe_result[0] == mqtt.MQTT_ERR_SUCCESS:
                    self._pending_subscriptions[subscribe_result[1]] = topic
            self.request_full_status()

    def _on_subscribe(self, _client: Any, _userdata: Any, mid: int, granted_qos: Any, _properties: Any = None) -> None:
        topic = self._pending_subscriptions.pop(mid, "<unknown>")
        self._subscribed.set()
        print(f"XPENG MQTT subscribed mid={mid} topic={topic} qos={list(granted_qos)}", flush=True)

    def _on_disconnect(self, _client: Any, _userdata: Any, _flags: Any, rc: int, _properties: Any = None) -> None:
        self.connected = False
        print(f"XPENG MQTT disconnect rc={rc}", flush=True)

    def _on_message(self, _client: Any, _userdata: Any, message: Any) -> None:
        print(
            f"XPENG MQTT callback topic={message.topic} bytes={len(message.payload)}",
            flush=True,
        )
        try:
            body = snapshot.mqtt_state_body(message.payload)
        except Exception as exc:
            body = None
            print(f"XPENG MQTT body parse error: {type(exc).__name__}: {exc}", flush=True)
        decoded: Any = None
        try:
            decoded = json.loads(message.payload.decode("utf-8"))
            top_keys = sorted(decoded.keys()) if isinstance(decoded, dict) else []
            service_type = decoded.get("service_type") if isinstance(decoded, dict) else None
            msg_id = decoded.get("msg_id") if isinstance(decoded, dict) else None
            msg_ref = decoded.get("msg_ref") if isinstance(decoded, dict) else None
        except (ValueError, UnicodeDecodeError) as exc:
            top_keys, service_type, msg_id, msg_ref = [], type(exc).__name__, None, None
        print(
            f"XPENG MQTT message topic={message.topic} bytes={len(message.payload)} "
            f"service={service_type} msg_id={msg_id} msg_ref={msg_ref} keys={top_keys} "
            f"accepted={body is not None}",
            flush=True,
        )
        if isinstance(decoded, Mapping) and isinstance(decoded.get("msg_content"), Mapping):
            rejected_content = decoded["msg_content"]
            compact = {
                key: value
                for key, value in rejected_content.items()
                if not isinstance(value, (dict, list))
            }
            print(f"XPENG rejected msg_content={compact}", flush=True)
        if not body:
            msg_content = decoded.get("msg_content") if isinstance(decoded, Mapping) else None
            is_ack = (
                isinstance(msg_content, Mapping)
                and not any(isinstance(value, (dict, list)) for value in msg_content.values())
                and set(msg_content).issubset({"code", "msg", "mode"})
            )
            if not is_ack:
                try:
                    DIAG_DIR.mkdir(parents=True, exist_ok=True)
                    diag_path = DIAG_DIR / f"rejected-{time.strftime('%Y%m%d-%H%M%S')}-{self.messages:03d}.json"
                    diag_path.write_bytes(message.payload)
                except OSError as exc:
                    print(f"XPENG MQTT rejected frame save failed: {type(exc).__name__}: {exc}", flush=True)
                else:
                    print(f"XPENG MQTT rejected frame saved: {diag_path.name}", flush=True)
            _prune_payload_dir(DIAG_DIR, DIAG_RETENTION)
            return
        self.messages += 1

        if not self.tracker.accept(body):
            return

        frame_path: Path | None = None
        try:
            FRAME_DIR.mkdir(parents=True, exist_ok=True)
            frame_path = FRAME_DIR / f"{time.strftime('%Y%m%d-%H%M%S')}-{self.messages:03d}.json"
            frame_path.write_bytes(message.payload)
        except OSError as exc:
            print(f"XPENG MQTT frame save failed: {type(exc).__name__}: {exc}", flush=True)
            frame_path = None
        _prune_payload_dir(FRAME_DIR, FRAME_RETENTION)

        instant = body.get("instant") if isinstance(body.get("instant"), Mapping) else {}
        interval = body.get("interval") if isinstance(body.get("interval"), Mapping) else {}
        drive_interval = interval.get("drive") if isinstance(interval.get("drive"), Mapping) else {}
        now_ms = int(time.time() * 1000)
        self.last_message_ms = now_ms
        last_lat = _optional_float(drive_interval.get("latitude"))
        last_lng = _optional_float(drive_interval.get("longitude"))
        if last_lat is not None and last_lng is not None:
            self.last_drive_ms = now_ms
            self.last_latitude = last_lat
            self.last_longitude = last_lng
            self.last_speed_kmh = _optional_float(drive_interval.get("speed"))
        print(
            f"XPENG MQTT body keys={sorted(body.keys())} "
            f"instant_keys={sorted(instant.keys())} interval_keys={sorted(interval.keys())} "
            f"interval_drive_keys={sorted(drive_interval.keys())} "
            f"frame={frame_path.name if frame_path else '-'}",
            flush=True,
        )

        service_type = body.get("service_type")
        code = body.get("code")
        if service_type == TAKEOVER_SERVICE_TYPE and code == TAKEOVER_CODE:
            # Another holder signed in with the same account. Do not mint a
            # competing credential; surface the takeover through the snapshot meta.
            self.on_snapshot({
                "vehicle": {"vin": self.vin},
                "meta": {"source": "mqtt", "mqtt_connected": False, "account_takeover": True},
                "instant": {},
                "interval": {},
            })
            return

        self.on_snapshot({
            "vehicle": {"vin": self.vin},
            "meta": {
                "source": "mqtt",
                "mqtt_connected": True,
                "timestamp_ms": int(time.time() * 1000),
            },
            "instant": body.get("instant") or {},
            "interval": body.get("interval") or {},
            "digital_vehicle": body.get("digital_vehicle") or {},
        })

    def request_full_status(self) -> None:
        """Publish the read-only ``st=19 / cmd_type=2`` vehicle-status request."""

        if not self._client or not self.connected:
            return
        self._subscribed.wait(timeout=3)
        msg_id = "10" + self.uid + str(int(time.time() * 1000)) + f"{random.randint(10, 99)}"
        self.tracker.mark_request(msg_id)
        payload = {
            "protocol_ver": "2.0",
            "msg_id": msg_id,
            "target_id": self.vin,
            "service_type": 19,
            "msg_type": 2,
            "msg_content": {"cmd_type": 2},
        }
        info = self._client.publish(
            f"Xmart/Send/User/{self.uid}",
            json.dumps(payload, separators=(",", ":")),
            qos=1,
        )
        info.wait_for_publish(timeout=10)
        print(f"XPENG MQTT full-status request msg_id={msg_id} publish_rc={info.rc}", flush=True)

    def reconnect(self) -> None:
        """Close the current MQTT client and establish a fresh broker session."""
        self.stop()
        self.start()

    def stop(self) -> None:
        if self._client is not None:
            self._client.loop_stop()
            self._client.disconnect()
            self._client = None
        self.connected = False
