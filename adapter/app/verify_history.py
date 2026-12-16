"""Read-only inventory of domestic XPENG history routes.

Run after the collector-account REST check succeeds:

```bash
docker compose exec xpeng-adapter-login python /app/verify_history.py
```

The report contains business codes, response key names and array lengths only.
Trip coordinates, charge samples and report values are not printed.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from xpeng_adapter.account import HISTORY_ENDPOINTS  # noqa: E402
from xpeng_adapter.session import RestSession, SessionError, LoginRequired  # noqa: E402


def main() -> int:
    session = RestSession()
    session.select_vehicle()
    results: list[dict] = []

    for endpoint in HISTORY_ENDPOINTS:
        try:
            results.append(session.history_probe(endpoint))
        except Exception as exc:  # noqa: BLE001 - keep one failed endpoint from blocking the inventory
            results.append({
                "category": endpoint.category,
                "path": endpoint.path,
                "transport_error": f"{type(exc).__name__}: {exc}",
            })

    report = {
        "session": session.audit(),
        "history": results,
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
        print(json.dumps({"ok": False, "stage": "history", "error": str(exc)}, ensure_ascii=False))
        raise SystemExit(1)
