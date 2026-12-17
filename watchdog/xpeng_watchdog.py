#!/usr/bin/env python3
"""XPengMate local watchdog: push adapter/engine/container/credential alerts to Ntfy.

Configuration and secrets are read from an env file; this script does not log
Ntfy credentials. Default paths match the local `/data/engine` runtime layout.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

DEFAULT_ENV = "/data/engine/secrets/ntfy-watchdog.env"
DEFAULT_STATE = "/data/engine/state/watchdog-state.json"
DEFAULT_WAKE_STATE = "/data/engine/state/wake-watchdog-state.json"
DEFAULT_LOG = "/data/engine/logs/xpeng-watchdog.log"
TOKEN_FILE = "/data/engine/secrets/main/xpeng_tokens.json"
MQTT_FILE = "/data/engine/secrets/main/mqtt.json"

DEFAULT_REQUIRED_CONTAINERS = [
    "xpeng-adapter-collector",
    "xpengmate-engine-1",
    "xpengmate-xpengmate-1",
    "xpengmate-database-1",
    "xpengmate-mosquitto-1",
]

REQUIRED_CONTAINERS = [
    item.strip()
    for item in os.environ.get("REQUIRED_CONTAINERS", "").split(",")
    if item.strip()
] or DEFAULT_REQUIRED_CONTAINERS

XPENGMATE_CONTAINER = os.environ.get(
    "XPENGMATE_CONTAINER", "xpengmate-xpengmate-1"
)
VEHICLE_DB_ID = 1
WAKE_GEARS = frozenset({"D", "N", "R"})
CHARGING_STATES = frozenset({"Starting", "Charging"})


def env_bool(data: dict[str, str], key: str, default: bool) -> bool:
    raw = data.get(key, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on", "enabled"}


def env_float(data: dict[str, str], key: str, default: float) -> float:
    try:
        return float(data.get(key, "").strip() or default)
    except ValueError:
        return default


def load_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, sep, value = line.partition("=")
        if not sep:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        out[key.strip()] = value
    return out


def log(message: str, log_path: Path) -> None:
    timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
    line = f"[{timestamp}] {message}"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    print(line, flush=True)


def fetch_json(url: str, auth: tuple[str, str] | None, timeout: float = 8.0) -> tuple[Any | None, int | None, str | None]:
    request = urllib.request.Request(url, method="GET")
    if auth:
        token = base64.b64encode(f"{auth[0]}:{auth[1]}".encode("utf-8")).decode("ascii")
        request.add_header("Authorization", f"Basic {token}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            return json.loads(body), response.status, None
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:300]
        return None, exc.code, f"HTTP {exc.code}: {body}"
    except Exception as exc:  # network, DNS, JSON, timeout
        return None, None, f"{type(exc).__name__}: {exc}"


def container_status(name: str) -> tuple[str | None, str | None]:
    try:
        result = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Status}}", name],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if result.returncode != 0:
            return None, result.stderr.strip() or f"docker inspect rc={result.returncode}"
        return result.stdout.strip(), None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def load_state(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {"alerts": {}, "last_push": None}


def save_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def send_ntfy(
    base_url: str,
    topic: str,
    auth: tuple[str, str] | None,
    title: str,
    message: str,
    priority: int,
    tags: list[str],
) -> str | None:
    url = base_url.rstrip("/") + "/" + topic.strip("/")
    request = urllib.request.Request(url, data=message.encode("utf-8"), method="POST")
    request.add_header("Content-Type", "text/plain; charset=utf-8")
    request.add_header("Title", title)
    request.add_header("Priority", str(priority))
    request.add_header("Tags", ",".join(tags))
    if auth:
        token = base64.b64encode(":".join(auth).encode("utf-8")).decode("ascii")
        request.add_header("Authorization", f"Basic {token}")
    last_error: str | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                if response.status not in {200, 202}:
                    return f"HTTP {response.status}"
                return None
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            if attempt < 2:
                time.sleep(1)
    return last_error


def token_remaining(path: Path) -> tuple[float | None, str | None]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        minted = float(data.get("minted_at") or 0)
        expires = float(data.get("expiresIn") or 0)
        if minted <= 0 or expires <= 0:
            return None, "缺少 minted_at/expiresIn"
        return minted + expires - time.time(), None
    except FileNotFoundError:
        return None, "令牌文件不存在"
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def mqtt_credential_remaining(path: Path) -> tuple[float | None, str | None]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        expires = float(data.get("expires_at") or 0)
        if expires <= 0:
            return None, "缺少 expires_at"
        return expires - time.time(), None
    except FileNotFoundError:
        return None, "MQTT 凭据文件不存在"
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def resume_elixir_logging() -> tuple[bool, str]:
    """Call TeslaMate's internal resume RPC for the single logged vehicle."""
    expression = f"TeslaMate.Vehicles.resume_logging({VEHICLE_DB_ID})"
    try:
        result = subprocess.run(
            [
                "docker",
                "exec",
                XPENGMATE_CONTAINER,
                "/opt/app/bin/teslamate",
                "rpc",
                expression,
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"

    detail = " | ".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())
    if result.returncode != 0:
        return False, detail or f"docker exec rc={result.returncode}"
    if ":ok" in detail:
        return True, detail
    if "{:error," in detail:
        return False, detail
    return True, detail


def _truthy(value: Any) -> bool:
    return value is True or value == 1 or str(value).lower() in {"true", "on", "1"}


def _charge_plugged(charge: Mapping[str, Any] | None) -> bool:
    if not isinstance(charge, Mapping):
        return False
    connected_state = charge.get("charging_state") in {"Connected", "Starting", "Charging", "Complete"}
    cable = charge.get("conn_charge_cable")
    latch = charge.get("charge_port_latch")
    latch_engaged = latch == "Engaged"
    # Connected state, cable and engaged latch decide plug presence. Port-door
    # status alone is not enough; charger kW remains a fallback only.
    return bool(connected_state or cable or latch_engaged)


def _charge_activity(charge: Mapping[str, Any]) -> tuple[bool, str]:
    charging_state = charge.get("charging_state")
    power = charge.get("charger_power")
    try:
        power_kw = float(power) if power is not None else None
    except (TypeError, ValueError):
        power_kw = None

    plugged = _charge_plugged(charge)
    active_state = charging_state in {"Starting", "Charging"}
    power_active = power_kw is not None and power_kw > CHARGE_POWER_FLOOR_KW
    active = active_state or power_active

    if active:
        reason = f"charging={charging_state}, power={power_kw}, plugged={plugged}"
    elif plugged:
        reason = f"plugged={plugged}, charging={charging_state}, power={power_kw}"
    else:
        reason = f"plugged={plugged}, charging={charging_state}, power={power_kw}"
    return plugged or active, reason


def _section_fresh(ages: Mapping[str, Any], sections: tuple[str, ...], fresh_max: float) -> bool:
    """Return True when at least one referenced section has a recent MQTT timestamp."""

    for section in sections:
        age = ages.get(section)
        if isinstance(age, (int, float)) and 0 <= age <= fresh_max:
            return True
    return False


def _sentry_raw_changed(previous: Mapping[str, Any], current: Mapping[str, Any]) -> bool:
    old_camera = previous.get("sentry_camera_status")
    new_camera = current.get("sentry_camera_status")
    old_protect = previous.get("sentry_protect_mode_status")
    new_protect = current.get("sentry_protect_mode_status")
    return (
        (old_camera is not None and new_camera is not None and old_camera != new_camera)
        or (old_protect is not None and new_protect is not None and old_protect != new_protect)
    )


def _security_changed(previous: Mapping[str, Any], current: Mapping[str, Any]) -> tuple[bool, str]:
    keys = (
        "locked",
        "sentry_mode",
        "driver_door_open",
        "passenger_door_open",
        "rear_left_door_open",
        "rear_right_door_open",
        "trunk_open",
        "frunk_open",
        "windows_open",
    )
    changed = []
    for key in keys:
        old, new = previous.get(key), current.get(key)
        if old is not None and new is not None and old != new:
            changed.append(f"{key}:{old}->{new}")
    if _sentry_raw_changed(previous, current):
        changed.append(
            "sentry_raw:"
            f"{previous.get('sentry_camera_status')}/{previous.get('sentry_protect_mode_status')}->"
            f"{current.get('sentry_camera_status')}/{current.get('sentry_protect_mode_status')}"
        )
    return bool(changed), "; ".join(changed)


def _comfort_enabled(previous: Mapping[str, Any], current: Mapping[str, Any]) -> tuple[bool, str]:
    """Wake only on off -> on transitions; level changes and off transitions do not wake."""

    keys = (
        "is_climate_on",
        "seat_heater_left",
        "seat_heater_right",
        "seat_ventilation_left",
        "seat_ventilation_right",
        "steering_wheel_heater",
        "quick_warm_on",
        "quick_cool_on",
    )
    enabled = []
    for key in keys:
        old, new = previous.get(key), current.get(key)
        if new and not old:
            enabled.append(key)
    return bool(enabled), ", ".join(enabled)


def adapter_activity(
    adapter: dict[str, Any],
    speed_threshold: float,
    charge_power_floor: float = 0.2,
    fresh_max: float = 10.0,
) -> tuple[bool, str, dict[str, Any]]:
    section_ages = adapter.get("mqtt_section_ages") or {}
    gear = adapter.get("mqtt_last_shift_state")
    speed_raw = adapter.get("mqtt_last_speed_kmh")
    charging_state = adapter.get("mqtt_charging_state")
    charge_power_raw = adapter.get("mqtt_charger_power_kw")
    vehicle_state = adapter.get("mqtt_vehicle_state") or {}
    climate = adapter.get("mqtt_climate_state") or {}
    charge = adapter.get("mqtt_charge_state") or {}
    speed = float(speed_raw) if isinstance(speed_raw, (int, float)) else None
    charge_power = float(charge_power_raw) if isinstance(charge_power_raw, (int, float)) else None

    drive_fresh = _section_fresh(section_ages, ("drive",), fresh_max)
    charge_fresh = _section_fresh(section_ages, ("charge",), fresh_max)
    driving = drive_fresh and (gear in WAKE_GEARS or (speed is not None and speed > speed_threshold))
    charge_activity, charge_reason = _charge_activity(charge)
    charge_plugged = charge_fresh and charge_activity
    security_change = False
    security_reason = ""
    comfort_wake = False
    comfort_reason = ""
    vehicle_fresh = _section_fresh(section_ages, ("ext", "door", "window", "tail", "protectMode"), fresh_max)
    climate_fresh = _section_fresh(section_ages, ("hvac", "seat", "steerWheel"), fresh_max)
    sentry_active = vehicle_fresh and _truthy(vehicle_state.get("sentry_mode"))
    climate_active = climate_fresh and _truthy(climate.get("is_climate_on"))
    unlocked = vehicle_fresh and vehicle_state.get("locked") is False

    previous_vehicle_state = adapter.get("_previous_vehicle_state")
    previous_climate = adapter.get("_previous_climate_state")
    if isinstance(previous_vehicle_state, Mapping) and vehicle_fresh:
        security_change, security_reason = _security_changed(previous_vehicle_state, vehicle_state)
    if isinstance(previous_climate, Mapping) and climate_fresh:
        comfort_wake, comfort_reason = _comfort_enabled(previous_climate, climate)

    if driving:
        reason = f"gear={gear}, speed={speed}"
    elif charge_plugged:
        reason = charge_reason
    elif security_change:
        reason = f"vehicle state change: {security_reason}"
    elif comfort_wake:
        reason = f"comfort enabled: {comfort_reason}"
    elif climate_active:
        reason = "climate_on active"
    elif unlocked:
        reason = "vehicle unlocked"
    elif sentry_active:
        reason = "sentry_mode active"
    else:
        reason = f"gear={gear}, speed={speed}, charging={charging_state}, charge={charge_reason}"

    details = {
        "gear": gear,
        "speed": speed,
        "charging_state": charging_state,
        "charge_power_kw": charge_power,
        "charging": charge_plugged,
        "driving": driving,
        "security_change": security_change,
        "security_reason": security_reason,
        "comfort_wake": comfort_wake,
        "comfort_reason": comfort_reason,
        "climate_active": climate_active,
        "unlocked": unlocked,
        "sentry_active": sentry_active,
        "locked": vehicle_state.get("locked"),
        "sentry_mode": vehicle_state.get("sentry_mode"),
        "doors_open": any(
            _truthy(vehicle_state.get(key))
            for key in (
                "driver_door_open",
                "passenger_door_open",
                "rear_left_door_open",
                "rear_right_door_open",
            )
        ),
        "windows_open": _truthy(vehicle_state.get("windows_open")),
        "trunk_open": _truthy(vehicle_state.get("trunk_open")),
    }
    return (
        driving
        or charge_plugged
        or security_change
        or comfort_wake
        or climate_active
        or unlocked
        or sentry_active
    ), reason, details


def wake_once(
    env: dict[str, str],
    state: dict[str, Any],
    log_path: Path,
    base_url: str | None = None,
    topic: str | None = None,
    auth: tuple[str, str] | None = None,
) -> None:
    wake = state.setdefault("wake", {})
    adapter_url = env.get("ADAPTER_URL", "http://127.0.0.1:8210/healthz")
    fresh_max = env_float(env, "WAKE_FRESH_MAX_SECONDS", 60.0)
    speed_threshold = env_float(env, "WAKE_SPEED_THRESHOLD_KMH", 0.5)
    charge_power_floor = env_float(env, "WAKE_CHARGE_POWER_FLOOR_KW", 0.2)
    resume_recheck = env_float(env, "WAKE_RESUME_RECHECK_SECONDS", 10.0)
    climate_grace = env_float(env, "WAKE_CLIMATE_OFF_GRACE_SECONDS", 180.0)
    enabled = env_bool(env, "WAKE_RESUME_ENABLED", True)
    now = time.time()

    adapter, _, error = fetch_json(adapter_url, auth=None)
    if adapter is None:
        if wake.get("active"):
            log(f"Wake watcher reset: adapter unavailable: {error}", log_path)
        wake.update(active=False, resumed=False, last_error=error, last_checked_at=now)
        return

    if not enabled:
        wake.update(active=False, resumed=False, enabled=False, last_checked_at=now)
        return

    age = adapter.get("mqtt_message_age_seconds")
    connected = bool(adapter.get("mqtt_tcp_connected") and adapter.get("mqtt_connected"))
    fresh = connected and isinstance(age, (int, float)) and 0 <= age <= fresh_max
    previous_vehicle_state = wake.get("raw_vehicle_state") if isinstance(wake.get("raw_vehicle_state"), dict) else None
    previous_climate_state = wake.get("climate_state") if isinstance(wake.get("climate_state"), dict) else None
    adapter["_previous_vehicle_state"] = previous_vehicle_state
    adapter["_previous_climate_state"] = previous_climate_state
    climate = adapter.get("mqtt_climate_state") or {}
    activity, reason, details = adapter_activity(
        adapter, speed_threshold, charge_power_floor, fresh_max
    )

    climate_active = bool(details.get("climate_active"))
    last_climate_active_at = wake.get("last_climate_active_at")
    if climate_active:
        last_climate_active_at = now
    elif not isinstance(last_climate_active_at, (int, float)):
        last_climate_active_at = None

    climate_grace_active = climate_active or (
        isinstance(last_climate_active_at, (int, float))
        and now - last_climate_active_at <= climate_grace
    )
    if climate_grace_active and not activity:
        elapsed = now - last_climate_active_at if last_climate_active_at is not None else 0.0
        remaining = max(0.0, climate_grace - elapsed)
        activity = True
        reason = f"climate off grace, {remaining:.0f}s left"

    details["climate_grace_active"] = climate_grace_active
    details["climate_grace_seconds"] = climate_grace
    details["climate_grace_remaining_seconds"] = (
        max(0.0, climate_grace - (now - last_climate_active_at))
        if last_climate_active_at is not None
        else 0.0
    )

    active = connected and activity

    wake.update(
        enabled=True,
        last_checked_at=now,
        last_age=age,
        last_gear=details["gear"],
        last_speed=details["speed"],
        last_charging_state=details["charging_state"],
        last_charge_power_kw=details["charge_power_kw"],
        last_activity=reason,
        last_error=None,
        vehicle_state=details,
        raw_vehicle_state=adapter.get("mqtt_vehicle_state") or {},
        raw_climate_state=climate,
        climate_state=climate,
        last_climate_active_at=last_climate_active_at,
        climate_grace_active=climate_grace_active,
        climate_grace_seconds=climate_grace,
    )

    if not active:
        section_ages = adapter.get("mqtt_section_ages") or {}
        if details.get("security_change") or details.get("comfort_wake"):
            log(
                f"Wake watcher state changed but not resumed: {reason}, connected={connected}, "
                f"fresh={fresh}, age={age}, sections={json.dumps(section_ages, ensure_ascii=False)}",
                log_path,
            )
        elif wake.get("active"):
            log(
                f"Wake watcher reset: {reason}, fresh={fresh}, age={age}, "
                f"sections={json.dumps(section_ages, ensure_ascii=False)}",
                log_path,
            )
        wake.update(active=False, resumed=False)
        return

    if wake.get("resumed"):
        wake["active"] = True
        last_resume = float(wake.get("last_resume_at") or 0)
        if now - last_resume < resume_recheck:
            return

    ok, detail = resume_elixir_logging()
    wake["active"] = True
    wake["resumed"] = ok
    section_ages = adapter.get("mqtt_section_ages") or {}
    if ok:
        wake["last_resume_at"] = now
        log(
            f"Wake watcher: Elixir resume triggered; {reason}, age={age}, "
            f"sections={json.dumps(section_ages, ensure_ascii=False)}",
            log_path,
        )
    else:
        log(
            f"Wake watcher: resume failed; {reason}, age={age}, "
            f"sections={json.dumps(section_ages, ensure_ascii=False)}, error={detail}",
            log_path,
        )
        if base_url and topic:
            send_ntfy(
                base_url, topic, auth,
                "XPengMate 唤醒失败",
                f"看门狗检测到活动，但 Elixir resume 调用失败。\n原因：{reason}\n帧年龄：{age}s\n错误：{detail[:200]}",
                4, ["car", "alert", "error"],
            )
    wake["last_resume_result"] = detail[:300]


def run_wake_daemon(
    env: dict[str, str],
    state_path: Path,
    log_path: Path,
    base_url: str,
    topic: str,
    auth: tuple[str, str] | None,
) -> int:
    interval = max(1.0, env_float(env, "WAKE_CHECK_INTERVAL_SECONDS", 1.0))
    log(f"Wake watcher daemon started, interval={interval:.1f}s", log_path)
    while True:
        try:
            state = load_state(state_path)
            wake_once(env, state, log_path, base_url, topic, auth)
            save_state(state_path, state)
        except Exception as exc:
            log(f"Wake watcher loop error: {type(exc).__name__}: {exc}", log_path)
        time.sleep(interval)


def main(argv: list[str]) -> int:
    env_path = Path(os.environ.get("XPENG_WATCHDOG_ENV", DEFAULT_ENV))
    state_path = Path(os.environ.get("XPENG_WATCHDOG_STATE", DEFAULT_STATE))
    wake_state_path = Path(os.environ.get("WAKE_STATE_PATH", DEFAULT_WAKE_STATE))
    log_path = Path(os.environ.get("XPENG_WATCHDOG_LOG", DEFAULT_LOG))
    env = load_env(env_path)
    auth = None
    if env.get("NTFY_USER") and env.get("NTFY_PASSWORD"):
        auth = (env["NTFY_USER"], env["NTFY_PASSWORD"])
    base_url = env.get("NTFY_BASE_URL", "https://ntfy.example.com")
    topic = env.get("NTFY_TOPIC", "car")

    if "--test-push" in argv:
        error = send_ntfy(
            base_url, topic, auth,
            "XPengMate watchdog test",
            "Ntfy 订阅链路测试成功；后续采集异常、容器掉线或凭据临期会推送到本主题。",
            3, ["car", "test"],
        )
        if error:
            log(f"Ntfy test push failed: {error}", log_path)
            return 1
        log("Ntfy test push sent", log_path)
        return 0

    if "--wake-check" in argv:
        state = load_state(wake_state_path)
        wake_once(env, state, log_path, base_url, topic, auth)
        save_state(wake_state_path, state)
        return 0

    if "--wake-daemon" in argv:
        return run_wake_daemon(env, wake_state_path, log_path, base_url, topic, auth)

    adapter_url = env.get("ADAPTER_URL", "http://127.0.0.1:8210/healthz")
    engine_url = env.get("ENGINE_URL", "http://127.0.0.1:8201/healthz")
    stale_warn = env_float(env, "MQTT_STALE_WARNING_SECONDS", 180)
    stale_crit = env_float(env, "MQTT_STALE_CRITICAL_SECONDS", 600)
    at_warn = env_float(env, "AT_REMAINING_WARNING_SECONDS", 600)
    mqtt_warn = env_float(env, "MQTT_REMAINING_WARNING_SECONDS", 3 * 24 * 3600)
    mqtt_crit = env_float(env, "MQTT_REMAINING_CRITICAL_SECONDS", 24 * 3600)
    repeat_crit_min = env_float(env, "REPEAT_CRITICAL_MINUTES", 30)

    alerts: dict[str, dict[str, Any]] = {}

    def add_alert(code: str, level: str, message: str, detail: str = "") -> None:
        alerts[code] = {"level": level, "message": message, "detail": detail}

    for container in REQUIRED_CONTAINERS:
        status, error = container_status(container)
        if status != "running":
            add_alert(
                f"container:{container}",
                "critical",
                f"容器未运行：{container}",
                error or f"status={status}",
            )

    adapter, status, error = fetch_json(adapter_url, auth=None)
    if error:
        add_alert("adapter:unreachable", "critical", "adapter Provider 无法访问", error)
    else:
        if not adapter.get("ok"):
            add_alert("adapter:not-ok", "critical", "adapter health 返回 not ok", json.dumps(adapter, ensure_ascii=False)[:300])
        if not adapter.get("mqtt_tcp_connected"):
            add_alert("adapter:tcp-down", "critical", "adapter MQTT TCP 未连接", f"state={adapter.get('state')}")
        if not adapter.get("mqtt_connected"):
            add_alert("adapter:mqtt-offline", "warning", "adapter MQTT 快照显示离线", f"state={adapter.get('state')}")
        if adapter.get("mqtt_stale"):
            add_alert("adapter:mqtt-stale", "warning", "MQTT 帧已陈旧", f"age={adapter.get('mqtt_message_age_seconds')}s")
        section_ages = adapter.get("mqtt_section_ages") or {}
        stale_sections = {
            section: round(float(age), 1)
            for section, age in section_ages.items()
            if isinstance(age, (int, float)) and age > stale_warn
        }
        if stale_sections:
            add_alert(
                "adapter:mqtt-section-stale",
                "warning",
                "部分 MQTT 状态分区长时间未更新",
                json.dumps(stale_sections, ensure_ascii=False),
            )
        age = adapter.get("mqtt_message_age_seconds")
        if isinstance(age, (int, float)):
            if age > stale_crit:
                add_alert("adapter:mqtt-age-critical", "critical", "MQTT 帧长时间未更新", f"age={age:.1f}s")
            elif age > stale_warn:
                add_alert("adapter:mqtt-age-warning", "warning", "MQTT 帧更新偏慢", f"age={age:.1f}s")
        if adapter.get("last_error"):
            add_alert("adapter:last-error", "warning", "adapter 记录了最近错误", str(adapter.get("last_error"))[:300])

    engine, _, error = fetch_json(engine_url, auth=None)
    if error:
        add_alert("engine:unreachable", "critical", "engine relay 无法访问", error)
    else:
        if not engine.get("ok"):
            add_alert("engine:not-ok", "critical", "engine health 返回 not ok", json.dumps(engine, ensure_ascii=False)[:300])
        upstream = engine.get("upstream") or {}
        if not upstream.get("ok") or upstream.get("status") != 200:
            add_alert("engine:upstream-down", "critical", "engine 上游 adapter 不可用", json.dumps(upstream, ensure_ascii=False)[:300])
        if engine.get("reported_state") == "offline":
            add_alert("engine:offline", "warning", "engine 上报车辆离线", f"reported_state={engine.get('reported_state')}")

    at_remaining, at_error = token_remaining(Path(TOKEN_FILE))
    if at_error:
        add_alert("auth:token-file", "critical", "访问令牌状态不可读", at_error)
    elif at_remaining is not None and at_remaining < at_warn:
        add_alert("auth:token-expiring", "warning", "访问令牌即将到期，需确认自动续期成功", f"remaining={at_remaining/60:.1f} min")

    mqtt_left, mqtt_error = mqtt_credential_remaining(Path(MQTT_FILE))
    if mqtt_error:
        add_alert("auth:mqtt-file", "critical", "MQTT 凭据状态不可读", mqtt_error)
    elif mqtt_left is not None:
        if mqtt_left < mqtt_crit:
            add_alert("auth:mqtt-expiring-critical", "critical", "MQTT 凭据即将到期", f"remaining={mqtt_left/3600:.1f} h")
        elif mqtt_left < mqtt_warn:
            add_alert("auth:mqtt-expiring", "warning", "MQTT 凭据剩余时间不足 3 天", f"remaining={mqtt_left/3600:.1f} h")

    state = load_state(state_path)
    previous = state.get("alerts") or {}
    now = time.time()
    new_codes = sorted(set(alerts) - set(previous))
    resolved_codes = sorted(set(previous) - set(alerts))
    critical = any(item["level"] == "critical" for item in alerts.values())
    repeat_elapsed = state.get("last_push") is None or now - float(state.get("last_push") or 0) >= repeat_crit_min * 60

    should_push = bool(new_codes) or bool(resolved_codes and not alerts) or (critical and repeat_elapsed)

    if alerts:
        lines = [f"状态：{'严重' if critical else '警告'}", f"时间：{datetime.now().astimezone().isoformat(timespec='seconds')}", ""]
        for code, item in alerts.items():
            level = "严重" if item["level"] == "critical" else "警告"
            lines.append(f"[{level}] {item['message']}")
            if item.get("detail"):
                lines.append(f"  {item['detail']}")
        body = "\n".join(lines)
        title = "XPengMate: collector critical" if critical else "XPengMate: collector warning"
        tags = ["car", "alert", "warning" if not critical else "error"]
    else:
        body = "XPengMate 容器、adapter MQTT、engine 上游和凭据状态均正常。"
        title = "XPengMate: recovered"
        tags = ["car", "checkmark-circle"]

    if should_push:
        send_error = send_ntfy(base_url, topic, auth, title, body, 5 if critical else 3, tags)
        if send_error:
            log(f"Ntfy push failed: {send_error}", log_path)
            return 1
        state["last_push"] = now
        log(f"Ntfy push sent: alerts={len(alerts)} critical={critical}", log_path)
    else:
        log(f"healthy check: alerts={len(alerts)}", log_path)

    state["alerts"] = alerts
    save_state(state_path, state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
