"""Authenticated domestic REST session for the XPENG adapter.

The session owns the main-account AT/RT and performs signed business calls to
``apps.xiaopeng.com``. Vendor modules under ``vendor/`` provide the domestic
signature, key pool and token-refresh protocol; this layer keeps account
isolation, error boundaries and response handling inside the adapter.

Only audit metadata is exposed outside this module. Access/refresh token
strings, TEE material and broker passwords must never be logged or returned to
the Provider response.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Mapping

APP_DIR = Path(__file__).resolve().parent.parent
VENDOR_DIR = APP_DIR / "vendor"
if str(VENDOR_DIR) not in sys.path:
    sys.path.insert(0, str(VENDOR_DIR))

import renew  # noqa: E402
import selfclient  # noqa: E402

from . import history, secrets_store
from .account import HistoryEndpoint

DEFAULT_VIN = os.environ.get("XPENG_VIN", "")
DEFAULT_VEHICLE_ID = os.environ.get("XPENG_VEHICLE_ID", "")
REFRESH_MARGIN_SECONDS = 15 * 60


class SessionError(RuntimeError):
    """Raised when a domestic REST request returns a business error."""


class LoginRequired(SessionError):
    """Raised when the saved session cannot be used or refreshed unattended."""


class RestSession:
    def __init__(self, account: str = "main", vin: str = DEFAULT_VIN) -> None:
        self.account = account
        self.vin = vin
        self.tokens = secrets_store.load_tokens(account)
        self.vehicle: dict[str, Any] = {}

    # -- token lifecycle -------------------------------------------------

    @property
    def uid(self) -> str:
        return str(self.tokens.get("uid") or "")

    @property
    def access_token(self) -> str:
        """Return the JWT used by business requests.

        The browser login helper stores both the WEEB envelope and the unwrapped
        JWT; refresh produces JWTs directly.
        """

        return str(self.tokens.get("accessJwt") or self.tokens.get("accessToken") or "")

    @property
    def refresh_token(self) -> str:
        return str(self.tokens.get("refreshJwt") or self.tokens.get("refreshToken") or "")

    def _require_session(self) -> None:
        if not self.uid or not self.access_token or not self.refresh_token:
            raise LoginRequired("主账号会话缺失；需要重新完成浏览器短信登录")

    def ensure_fresh(self) -> None:
        """Refresh the access token near expiry. Missing expiry data refreshes once."""

        self._require_session()
        expires_in = float(self.tokens.get("expiresIn") or 7200)
        minted_at = float(self.tokens.get("minted_at") or 0)
        if minted_at and time.time() < minted_at + expires_in - REFRESH_MARGIN_SECONDS:
            return
        self.refresh()

    def refresh(self) -> dict[str, Any]:
        self._require_session()
        renew.UID = self.uid
        response, pool = renew._post(
            "/sso/app/v3/token/refresh", "&refreshToken=" + self.refresh_token
        )
        if not isinstance(response, Mapping) or response.get("code") != 200:
            code = response.get("code") if isinstance(response, Mapping) else None
            desc = response.get("desc") or response.get("msg") if isinstance(response, Mapping) else ""
            raise SessionError(f"令牌续期失败: code={code} {desc}")

        data = response.get("data") or {}
        access_jwt, _ = renew.unwrap_weeb(data["accessToken"], pool=pool)
        refresh_jwt, _ = renew.unwrap_weeb(data["refreshToken"], pool=pool)
        refreshed = dict(self.tokens)
        refreshed.update({
            "accessToken": data["accessToken"],
            "refreshToken": data["refreshToken"],
            "accessJwt": access_jwt,
            "refreshJwt": refresh_jwt,
            "expiresIn": data.get("expiresIn") or self.tokens.get("expiresIn") or 7200,
            "minted_at": time.time(),
        })
        self.tokens = refreshed
        secrets_store.save_tokens(refreshed, self.account)
        return secrets_store.token_audit(self.account)

    # -- signed REST calls -----------------------------------------------

    def request_raw(self, path: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Return the signed business response without raising on a non-200 code."""

        self.ensure_fresh()
        body = json.dumps(payload or {}, separators=(",", ":"))
        try:
            response = selfclient.call(
                path,
                body=body,
                token=self.access_token,
                uid=self.uid,
            )
        except (ValueError, json.JSONDecodeError) as exc:
            raise SessionError(f"响应解析失败 {path}: {type(exc).__name__}: {exc}") from exc
        if not isinstance(response, Mapping):
            raise SessionError(f"接口返回格式错误: {path}")
        return dict(response)

    def post(self, path: str, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        response = self.request_raw(path, payload)
        code = response.get("code")
        if code != 200:
            desc = response.get("desc") or response.get("msg") or ""
            raise SessionError(f"{path} 失败: code={code} {desc}")
        data = response.get("data")
        return dict(data) if isinstance(data, Mapping) else {}

    # -- verified domestic endpoints ------------------------------------

    def userinfo(self) -> dict[str, Any]:
        return self.post("/resource/app/v3/userinfoMask", {})

    def my_vehicles(self) -> list[dict[str, Any]]:
        data = self.post("/biz/v5/vehicle/v2/myVehicles", {})
        for key in ("vehicles", "list"):
            rows = data.get(key)
            if isinstance(rows, list):
                return [row for row in rows if isinstance(row, Mapping)]
        return []

    def widget_state(self, vehicle_type_code: str) -> dict[str, Any]:
        return self.post(
            "/biz/v5/widget/vehicle/state",
            {"vin": self.vin, "vehicleTypeCode": vehicle_type_code},
        )

    def remote_capabilities(self) -> dict[str, Any]:
        return self.post("/biz/v5/vehicle/remoteCapabilities", {"vin": self.vin})

    def mqtt_account(self, *, force: bool = False) -> dict[str, Any]:
        saved = secrets_store.load_mqtt(self.account)
        if not force and self._valid_mqtt_credentials(saved):
            return saved

        data = self.post("/biz/v5/mqtt/createMqttAccount/app", {})
        account = data.get("mqttAccount") if isinstance(data.get("mqttAccount"), Mapping) else data
        if not isinstance(account, Mapping) or "clientId" not in account:
            raise SessionError("MQTT 凭据响应中缺少 clientId")

        expire_ms = account.get("expireTime")
        expires_at = 0.0
        if expire_ms:
            try:
                expires_at = float(expire_ms) / 1000.0
            except (TypeError, ValueError):
                expires_at = 0.0
        credentials = {
            "client_id": account.get("clientId", ""),
            "username": account.get("username", ""),
            "password": account.get("password", ""),
            "server": account.get("serverSsl") or "iot-app.xiaopeng.com:8883",
            "expires_at": expires_at,
        }
        secrets_store.save_mqtt(credentials, self.account)
        return credentials

    @staticmethod
    def _valid_mqtt_credentials(credentials: Mapping[str, Any]) -> bool:
        required = ("client_id", "username", "password", "server")
        if not all(credentials.get(field) for field in required):
            return False
        expires_at = credentials.get("expires_at")
        try:
            return not expires_at or float(expires_at) > time.time() + 60
        except (TypeError, ValueError):
            return False

    def mqtt_credentials_expiring(self, margin_seconds: float = 0.0) -> bool:
        """Return True when stored MQTT credentials are invalid, missing, or near expiry."""
        saved = secrets_store.load_mqtt(self.account)
        if not self._valid_mqtt_credentials(saved):
            return True
        expires_at = saved.get("expires_at")
        if not expires_at:
            return False
        try:
            return float(expires_at) <= time.time() + max(0.0, margin_seconds)
        except (TypeError, ValueError):
            return True

    def history_probe(self, endpoint: HistoryEndpoint, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Probe a history route read-only and return a non-sensitive summary."""

        request_payload: dict[str, Any] = {
            "vin": self.vin,
            "vehicleTypeCode": self.vehicle_type_code(),
        }
        if payload:
            request_payload.update(payload)
        response = self.request_raw(endpoint.path, request_payload)
        return history.summarize_endpoint(endpoint, response)

    # -- vehicle selection ----------------------------------------------

    def select_vehicle(self) -> dict[str, Any]:
        vehicles = self.my_vehicles()
        for row in vehicles:
            if row.get("vin") == self.vin:
                self.vehicle = dict(row)
                break
        if not self.vehicle and vehicles:
            self.vehicle = dict(vehicles[0])
        return self.vehicle

    def vehicle_type_code(self) -> str:
        return str(
            self.vehicle.get("vehicleTypeCode")
            or self.vehicle.get("typeCode")
            or ""
        )

    def vehicle_identifier(self) -> str:
        return str(
            self.vehicle.get("vehicleId")
            or self.vehicle.get("vid")
            or self.vehicle.get("eid")
            or self.vehicle.get("id")
            or DEFAULT_VEHICLE_ID
        )

    def audit(self) -> dict[str, Any]:
        vehicle_summary: dict[str, Any] = {}
        if self.vehicle:
            keep = ("vin", "plateNo", "vehicleTypeName", "vehicleTypeCode", "vehicleId", "vid", "eid", "relationType")
            vehicle_summary = {key: self.vehicle.get(key) for key in keep if self.vehicle.get(key) is not None}
            owner_info = self.vehicle.get("ownerInfo")
            if isinstance(owner_info, Mapping):
                vehicle_summary["ownerInfo_present"] = True
            permissions = self.vehicle.get("permissions")
            remote_control = permissions.get("remoteControl") if isinstance(permissions, Mapping) else None
            if isinstance(remote_control, Mapping):
                vehicle_summary["remote_control_permanent"] = remote_control.get("isPermanent")
        return {
            "session": secrets_store.token_audit(self.account),
            "vehicle": vehicle_summary,
        }
