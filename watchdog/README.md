# XPengMate watchdog and wake observer

`watchdog/xpeng_watchdog.py` is an optional local Python watchdog. It checks
required containers, adapter and engine health endpoints, MQTT freshness, token
remaining lifetime, and pushes alerts to an Ntfy topic.

The wake observer checks fresh driving, charging, unlocked, climate-on, sentry
and security-change signals, then asks the Elixir logging process to resume when
activity appears after parked/idle state.

## Configuration

The watchdog reads an env file. Default paths are:

- Env file: `/data/engine/secrets/ntfy-watchdog.env`
- Health state: `/data/engine/state/watchdog-state.json`
- Wake state: `/data/engine/state/wake-watchdog-state.json`
- Log: `/data/engine/logs/xpeng-watchdog.log`

Override paths with `XPENG_WATCHDOG_ENV`, `XPENG_WATCHDOG_STATE`,
`WAKE_STATE_PATH` and `XPENG_WATCHDOG_LOG`.

Main environment variables:

| Variable | Purpose |
| --- | --- |
| `NTFY_BASE_URL` | Ntfy server URL. |
| `NTFY_TOPIC` | Ntfy topic for alerts. |
| `NTFY_USER`, `NTFY_PASSWORD` | Optional Ntfy basic-auth credentials. |
| `ADAPTER_URL` | Adapter collector health URL; default `http://127.0.0.1:8210/healthz`. |
| `ENGINE_URL` | Engine health URL; default `http://127.0.0.1:8201/healthz`. |
| `WAKE_RESUME_ENABLED` | Enable or disable the Elixir resume action. |
| `WAKE_CHECK_INTERVAL_SECONDS` | Wake observer loop interval; default `1`. |
| `WAKE_FRESH_MAX_SECONDS` | Maximum accepted MQTT section/frame age; default `60`. |
| `WAKE_RESUME_RECHECK_SECONDS` | Minimum delay before another Elixir resume attempt; default `10`. |
| `WAKE_CLIMATE_OFF_GRACE_SECONDS` | Grace period after climate turns off before idle sleep may resume; default `180`. |
| `WAKE_SPEED_THRESHOLD_KMH` | Driving speed threshold; default `0.5`. |
| `WAKE_CHARGE_POWER_FLOOR_KW` | Charging power fallback threshold; default `0.2`. |
| `REQUIRED_CONTAINERS` | Comma-separated Docker container names checked by the watchdog. |
| `XPENGMATE_CONTAINER` | Container name used for the wake/resume action. |

## Manual checks

```bash
python3 watchdog/xpeng_watchdog.py
python3 watchdog/xpeng_watchdog.py --test-push
python3 watchdog/xpeng_watchdog.py --wake-check
python3 watchdog/xpeng_watchdog.py --wake-daemon
```

Container names in `REQUIRED_CONTAINERS` match the deployment's Compose
project. Adjust them if the main stack uses a different Compose project name.

## Security

Ntfy credentials live only in the env file. The script does not print Ntfy
passwords. Do not commit the watchdog env file, token JSON or MQTT credential
files.
