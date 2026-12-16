"""Persistent, account-isolated token storage for the XPENG adapter.

Only non-sensitive audit metadata is returned to callers. Access tokens, refresh
tokens, TEE material and MQTT passwords must never be copied into logs, reports
or chat messages.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping

from .account import paths_for_data_dir, summarize_tokens


def _data_dir() -> Path:
    return Path(os.environ.get("XPENG_MAIN_DATA_DIR", "/data/engine"))


def paths() -> dict[str, dict[Path, Any]]:
    return paths_for_data_dir(_data_dir())


def token_path(account: str = "main") -> Path:
    return paths()[account]["token"]


def mqtt_path(account: str = "main") -> Path:
    return paths()[account]["mqtt"]


def save_tokens(tokens: Mapping[str, Any], account: str = "main") -> dict[str, Any]:
    """Save AT/RT/uid under the selected account directory and return an audit summary."""

    missing = [field for field in ("accessToken", "refreshToken", "uid") if not tokens.get(field)]
    if missing:
        raise ValueError(f"token payload missing: {', '.join(missing)}")

    path = token_path(account)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "accessToken": str(tokens["accessToken"]),
        "refreshToken": str(tokens["refreshToken"]),
        "uid": str(tokens["uid"]),
    }
    for extra in ("accessJwt", "refreshJwt", "expiresIn", "minted_at"):
        if tokens.get(extra) is not None:
            payload[extra] = tokens[extra]
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    path.chmod(0o600)
    return summarize_tokens(payload)


def load_tokens(account: str = "main") -> dict[str, Any]:
    path = token_path(account)
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw.get("json"), dict):
        return raw["json"]
    if isinstance(raw.get("jsonText"), str):
        text = raw["jsonText"]
        start = text.find("{")
        return json.loads(text[start:]) if start >= 0 else {}
    return raw


def save_mqtt(credentials: Mapping[str, Any], account: str = "main") -> None:
    path = mqtt_path(account)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(credentials), ensure_ascii=False, indent=2), encoding="utf-8")
    path.chmod(0o600)


def load_mqtt(account: str = "main") -> dict[str, Any]:
    path = mqtt_path(account)
    if not path.exists():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


def token_audit(account: str = "main") -> dict[str, Any]:
    tokens = load_tokens(account)
    if not tokens:
        return {"logged_in": False, "tokens": {}}
    return {"logged_in": True, "tokens": summarize_tokens(tokens)}
