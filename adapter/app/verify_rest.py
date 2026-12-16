"""Read-only REST verification for the deployed collector-account session.

Run this inside the adapter container after the browser login has saved tokens:

```bash
docker compose exec xpeng-adapter-login python /app/verify_rest.py
```

The report lists endpoint field names and credential presence only. Token,
TEE material and MQTT password values are not printed.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from xpeng_adapter.session import RestSession, SessionError, LoginRequired  # noqa: E402


def main() -> int:
    session = RestSession()
    session.select_vehicle()
    vehicle_type_code = session.vehicle_type_code()
    userinfo = session.userinfo()

    widget = session.widget_state(vehicle_type_code) if vehicle_type_code else {}
    capabilities = session.remote_capabilities()
    mqtt = session.mqtt_account()

    report = {
        "session": session.audit(),
        "vehicle_type_code": vehicle_type_code,
        "userinfo_keys": sorted(userinfo.keys()),
        "widget_keys": sorted(widget.keys()),
        "capabilities_keys": sorted(capabilities.keys()),
        "mqtt": {
            "client_id": mqtt.get("client_id", ""),
            "username": mqtt.get("username", ""),
            "server": mqtt.get("server", ""),
            "expires_at": mqtt.get("expires_at", 0),
            "password_present": bool(mqtt.get("password")),
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except LoginRequired as exc:
        print(json.dumps({"ok": False, "stage": "login", "error": str(exc)}, ensure_ascii=False))
        raise SystemExit(2)
    except SessionError as exc:
        print(json.dumps({"ok": False, "stage": "rest", "error": str(exc)}, ensure_ascii=False))
        raise SystemExit(1)
