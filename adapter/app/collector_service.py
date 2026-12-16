"""Collector + Provider entrypoint for the post-login stage.

The login container remains the browser-assisted first-login service. Once the
collector-account tokens are saved, this entrypoint can run as a separate container
(or replace the login command after the first successful login): it refreshes
the REST widget snapshot, starts the read-only MQTT collector, and exposes the
standard Provider HTTP API to XPengMate.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from xpeng_adapter.adapter_service import AdapterService  # noqa: E402
from xpeng_adapter.provider import create_server  # noqa: E402
from xpeng_adapter.session import RestSession  # noqa: E402


def main() -> int:
    session = RestSession()
    service = AdapterService(session)

    try:
        service.refresh_rest_snapshot()
        service.start_mqtt()
    except Exception as exc:  # MQTT/network failures must not stop the Provider HTTP API
        service.last_error = f"{type(exc).__name__}: {exc}"
        print(f"XPENG collector not ready: {service.last_error}")

    host = os.environ.get("ADAPTER_HOST", "0.0.0.0")
    port = int(os.environ.get("ADAPTER_PORT", "8210"))
    provider_token = os.environ.get("PROVIDER_TOKEN", "")
    server = create_server(
        service.store,
        host=host,
        port=port,
        provider_token=provider_token,
        service=service,
    )

    print(f"XPENG adapter Provider API: http://{host}:{port}/healthz")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        service.stop_mqtt()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
