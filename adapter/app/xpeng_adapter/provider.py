"""Standard Provider HTTP skeleton for the XPENG domestic adapter.

The remote XPengMate engine can run in ``provider`` mode and relay this HTTP
API. Only this adapter knows domestic REST signatures, TEE envelopes, MQTT
topics and frame decoding; the record side receives Tesla-compatible JSON.
"""

from __future__ import annotations

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Mapping

from .mapping import normalize

VEHICLE_ROUTE = re.compile(r"^/api/1/vehicles/(?P<vehicle_id>[^/]+)/?$")
VEHICLE_DATA_ROUTE = re.compile(
    r"^/api/1/vehicles/(?P<vehicle_id>[^/]+)/vehicle_data/?$"
)


class SnapshotStore:
    """Holds the latest normalized source snapshot for the HTTP layer."""

    def __init__(self, raw: Mapping[str, Any] | None = None) -> None:
        self.raw: dict[str, Any] = dict(raw or {})

    def update(self, raw: Mapping[str, Any]) -> None:
        self.raw = dict(raw)

    def snapshot(self) -> dict[str, Any]:
        return normalize(self.raw)


class AdapterHandler(BaseHTTPRequestHandler):
    server_version = "xpeng-adapter/0.1"

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        token = getattr(self.server, "provider_token", "")
        if not token:
            return True
        return self.headers.get("Authorization", "") == f"Bearer {token}"

    def do_POST(self) -> None:
        if not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return

        parsed_path = self.path.split("?", 1)[0]
        if parsed_path.endswith("/token"):
            token = getattr(self.server, "provider_token", "") or "local-provider-token"
            self._send_json(200, {
                "access_token": token,
                "token_type": "bearer",
                "expires_in": 3600,
                "refresh_token": "",
                "created_at": int(time.time()),
            })
            return

        self._send_json(404, {"error": "not_found", "path": parsed_path})

    def do_GET(self) -> None:
        parsed_path = self.path.split("?", 1)[0]
        if parsed_path.startswith("/streaming/"):
            self._send_json(501, {
                "error": "websocket-streaming-not-implemented-in-offline-skeleton",
                "note": "MQTT frames are exposed through the polling Provider REST API.",
            })
            return
        if parsed_path != "/healthz" and not self._authorized():
            self._send_json(401, {"error": "unauthorized"})
            return

        snapshot = self.server.store.snapshot()

        if parsed_path == "/healthz":
            service = getattr(self.server, "adapter_service", None)
            health = service.health() if service is not None else {
                "ready": bool(snapshot["vehicle_id"]),
                "source": snapshot["meta"]["source"],
                "mqtt_connected": snapshot["meta"]["mqtt_connected"],
                "vehicle_id": snapshot["vehicle_id"],
                "vin": snapshot["vin"],
            }
            self._send_json(200, {"ok": True, **health})
            return

        if parsed_path == "/api/1/products":
            product = {key: snapshot[key] for key in (
                "id", "vehicle_id", "vin", "display_name", "state",
                "api_version", "in_service", "option_codes", "color",
                "access_type", "tokens", "backseat_token",
                "backseat_token_updated_at",
            )}
            self._send_json(200, {"response": [product]})
            return

        match = VEHICLE_DATA_ROUTE.match(parsed_path)
        if match:
            if match.group("vehicle_id") != str(snapshot["vehicle_id"]):
                self._send_json(404, {"error": "vehicle_not_found"})
                return
            self._send_json(200, {"response": snapshot})
            return

        match = VEHICLE_ROUTE.match(parsed_path)
        if match:
            if match.group("vehicle_id") != str(snapshot["vehicle_id"]):
                self._send_json(404, {"error": "vehicle_not_found"})
                return
            self._send_json(200, {"response": snapshot})
            return

        self._send_json(404, {"error": "not_found", "path": parsed_path})


def create_server(store: SnapshotStore, host: str = "127.0.0.1", port: int = 0,
                  provider_token: str = "", service: Any = None) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), AdapterHandler)
    server.store = store  # type: ignore[attr-defined]
    server.provider_token = provider_token  # type: ignore[attr-defined]
    server.adapter_service = service  # type: ignore[attr-defined]
    server.serve_thread = threading.Thread(  # type: ignore[attr-defined]
        target=server.serve_forever, daemon=True
    )
    server.serve_thread.start()  # type: ignore[attr-defined]
    return server
