"""Account isolation and read-only history endpoint registry.

The owner/main account session must be stored separately from the retained
sub-account session. Shared install-bound material (tenant key pool, client
secret, mTLS certificate and device fingerprint) may be reused; access token,
refresh token, uid, MQTT credentials and history database must not be mixed
inside one adapter process or one token file.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


TOKEN_FIELDS = ("accessToken", "refreshToken", "uid")
SHA_PREFIX_LENGTH = 12


def paths_for_data_dir(base: str | Path) -> dict[str, dict[str, Path]]:
    """Return sub-account, main-account and shared credential paths.

    ``base`` corresponds to the engine data directory on the remote host, for
    example ``/data/engine``. The layout keeps every account-specific token
    under its own directory while leaving tenant, secret and client certificate
    shared as install-bound identity material.
    """

    root = Path(base)
    secrets = root / "secrets"
    main_secrets = secrets / "main"
    main_data = root / "data" / "main"

    return {
        "sub": {
            "token": secrets / "xpeng_tokens.json",
            "mqtt": secrets / "xpeng_mqtt.json",
            "history_db": root / "data" / "sub" / "history.sqlite3",
        },
        "main": {
            "token": main_secrets / "xpeng_tokens.json",
            "mqtt": main_secrets / "mqtt.json",
            "history_db": main_data / "history.sqlite3",
            "trace_dir": main_data / "trace",
        },
        "shared": {
            "tenant": secrets / "xpeng_tenant.json",
            "secret": secrets / "xpeng_secret.txt",
            "cert_dir": root / "certs",
            "cert": root / "certs" / "client-cert-0.pem",
            "key": root / "certs" / "client-key.pem",
        },
    }


def require_distinct_token_paths(sub_token: Path, main_token: Path) -> None:
    """Fail early if the two account token files would overwrite each other."""

    if sub_token.resolve() == main_token.resolve():
        raise ValueError("sub-account and main-account token paths must differ")


def load_login_tokens(path: str | Path) -> dict[str, Any]:
    """Load the existing wrapper shape: ``{"json": ...}`` or ``{"jsonText": ...}``."""

    raw = Path(path).read_text(encoding="utf-8")
    wrapper = json.loads(raw)
    if isinstance(wrapper.get("json"), dict):
        tokens = wrapper["json"]
    else:
        text = wrapper.get("jsonText") or wrapper.get("plaintext") or ""
        start = text.find("{")
        if start < 0:
            raise ValueError(f"No JSON token object found in {path}")
        tokens = json.loads(text[start:])

    missing = [field for field in TOKEN_FIELDS if not tokens.get(field)]
    if missing:
        raise ValueError(f"token file missing required fields: {', '.join(missing)}")
    return tokens


def _hash_prefix(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:SHA_PREFIX_LENGTH]


def summarize_tokens(tokens: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """Return non-sensitive token audit metadata only.

    Logs and reports must never contain AT/RT plaintext, appSecret, TEE keys,
    mTLS private key or MQTT password. This helper exposes presence, Python type,
    length and a short SHA-256 prefix for change detection.
    """

    summary: dict[str, dict[str, Any]] = {}
    for field in TOKEN_FIELDS + ("accessJwt", "refreshJwt"):
        value = tokens.get(field)
        entry: dict[str, Any] = {
            "present": value is not None and value != "",
            "type": type(value).__name__ if value is not None else "NoneType",
        }
        if entry["present"]:
            text = str(value)
            entry["length"] = len(text)
            entry["sha256_prefix"] = _hash_prefix(text)
        summary[field] = entry
    for field in ("expiresIn", "minted_at"):
        if tokens.get(field) is not None:
            summary[field] = {"present": True, "value": tokens[field]}
    return summary


def jwt_expiry_claim(token: str) -> dict[str, Any]:
    """Return JWT time claims when the value is already a decoded JWT.

    A WEEB/TEE envelope is not a JWT and must not be decoded here; the login
    response unwrapping happens separately in the account session client.
    """

    parts = token.split(".")
    if len(parts) != 3:
        return {"is_jwt": False}
    try:
        payload = parts[1]
        padding = "=" * (-len(payload) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload + padding))
    except (ValueError, json.JSONDecodeError, UnicodeDecodeError):
        return {"is_jwt": False}

    result: dict[str, Any] = {"is_jwt": True}
    for claim in ("iat", "exp", "refreshExpiresAt", "refresh_expires_at"):
        if claim in claims:
            result[claim] = claims[claim]
    if "exp" in claims:
        result["seconds_remaining"] = max(0, int(claims["exp"]) - int(time.time()))
    return result


@dataclass(frozen=True)
class HistoryEndpoint:
    category: str
    method: str
    path: str
    subaccount_status: str
    note: str
    main_account_action: str


HISTORY_ENDPOINTS: tuple[HistoryEndpoint, ...] = (
    HistoryEndpoint(
        category="trip_overview",
        method="POST",
        path="/flow/cv2/h5/adTripsReport/driveOverview",
        subaccount_status="SUBACCOUNT_404_OR_BIZ300",
        note="Sub-account session returned gateway 404 / business code 300.",
        main_account_action="Read-only probe after owner login; record HTTP status, code, top-level keys and array lengths.",
    ),
    HistoryEndpoint(
        category="trip_list",
        method="POST",
        path="/flow/cv2/h5/adTripsReport/trips/list",
        subaccount_status="SUBACCOUNT_404_OR_BIZ300",
        note="Sub-account session returned gateway 404 / business code 300.",
        main_account_action="Probe date-range pagination and trip identifier fields before recording trips.",
    ),
    HistoryEndpoint(
        category="charging_history",
        method="POST",
        path="/vmp-charging/cv2/charging/chargingRecord/latest",
        subaccount_status="SUBACCOUNT_EMPTY_BODY_OR_BIZ300",
        note="Only a latest-record route was present; body was empty under the sub-account session.",
        main_account_action="Check whether owner session returns latest session and discover list/history route from response links or official App traffic.",
    ),
    HistoryEndpoint(
        category="energy_report",
        method="POST",
        path="/flow/cv2/h5/energyReport/report/day/detail",
        subaccount_status="SUBACCOUNT_404_OR_BIZ300",
        note="Sub-account session returned gateway 404 / business code 300.",
        main_account_action="Probe daily detail fields and date parameters after owner login.",
    ),
    HistoryEndpoint(
        category="energy_aggregate",
        method="POST",
        path="/flow/cv2/app/vehicle/energy/simpleReport",
        subaccount_status="AGGREGATE_ONLY",
        note="Returned seven-day aggregate energy/report URL and VIN; not per-trip or per-charge detail.",
        main_account_action="Keep as aggregate check only; do not map aggregate report rows to historical trips or charge sessions.",
    ),
    HistoryEndpoint(
        category="charge_rest_state",
        method="POST",
        path="/biz/v5/vehicles/state/charge",
        subaccount_status="HANDLER_NOT_FOUND",
        note="Returned handler-not-found business code 11001105; live charge samples are expected from MQTT interval.charge.",
        main_account_action="Do not retry as a history source; reserve REST widget for snapshot and MQTT for charging samples.",
    ),
)


def endpoints_by_category(category: str) -> tuple[HistoryEndpoint, ...]:
    return tuple(endpoint for endpoint in HISTORY_ENDPOINTS if endpoint.category == category)
