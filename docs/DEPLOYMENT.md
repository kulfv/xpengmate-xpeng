# Deployment guide

## 1. Host layout

The release copy separates source code from runtime data. Runtime data belongs
under `data/engine/` on the host and is mounted into containers:

```text
data/engine/
├── certs/                 # mTLS client certificate and key, if used
├── secrets/
│   ├── main/             # Login tokens, UID, MQTT credentials
│   └── ntfy-watchdog.env # Optional watchdog notification configuration
├── state/                 # Watchdog and runtime state files
└── logs/                  # Local watchdog and service logs
```

Do not place `.env`, certificates, token JSON, MQTT passwords, database dumps
or logs in the source tree.

## 2. Main Compose environment

Copy `.env.example` to `.env` and fill the placeholders.

| Variable | Purpose |
| --- | --- |
| `ENCRYPTION_KEY` | Encrypts provider material stored by the web app. Keep it stable. |
| `SECRET_KEY_BASE` | Phoenix/LiveView socket security secret. |
| `RELEASE_COOKIE` | Distributed Erlang cookie used for headless provider sign-in. |
| `DATABASE_PASS` | PostgreSQL password for the `xpengmate` database/user. |
| `GRAFANA_ADMIN_PASSWORD` | Grafana administrator password. |
| `XPENG_PROVIDER_TOKEN` | Bearer token required by engine provider routes and the web app. |
| `XPENG_VIN` | Vehicle VIN used by the local web/engine configuration. |
| `XPENG_USABLE_BATTERY_KWH` | Usable pack capacity in kWh, not theoretical pack size. |
| `XPENG_CAR_NAME` | Display name in the web UI. |
| `XPENG_SOURCE` | `xpeng`, `ha`, or `provider`. |
| `XPENG_PROVIDER_UPSTREAM_URL` | Upstream provider URL when `XPENG_SOURCE=provider`. |
| `XPENG_PROVIDER_UPSTREAM_TOKEN` | Upstream provider token when relay mode is used. |
| `XPENG_HA_URL`, `XPENG_HA_TOKEN`, `XPENG_HA_ENTITY_PREFIX` | Home Assistant source configuration. |
| `XPENG_ASLEEP_AFTER` | Seconds of telemetry silence before a parked vehicle is treated as asleep. |
| `AMAP_KEY` | Optional Amap Web service key for reverse geocoding. |
| `NOMINATIM_PROXY` | Optional HTTP proxy for the Nominatim/OpenStreetMap client. |
| `XPENGMATE_PORT` | Host port for the web app; default `4100`. |
| `GRAFANA_PORT` | Host port for Grafana; default `3003`. |
| `TZ` | Container timezone; default `Asia/Shanghai`. |

## 3. Adapter environment

The adapter has its own `.env` in `adapter/`. Use a dedicated XPENG account
bound to, or authorized for, the target vehicle. An authorized shared or
secondary account can collect live REST snapshots and MQTT telemetry; cloud
history trip, charging and energy-report endpoints may remain unavailable.

| Variable | Purpose |
| --- | --- |
| `LOGIN_HOST`, `LOGIN_PORT` | Login service bind address and port inside the container. |
| `ADAPTER_HOST`, `ADAPTER_PORT` | Collector service bind address and port inside the container. |
| `PROVIDER_TOKEN` | Bearer token for the collector health and provider routes. |
| `XPENG_ACCOUNT` | Account isolation label; normally `main`. |
| `XPENG_MAIN_DATA_DIR` | Adapter runtime directory inside the container. |
| `XPENG_MAIN_LIVE_DIR` | Live snapshot directory inside the container. |
| `XPENG_MOBILE` | Optional account phone number; the login page can also accept it interactively. |
| `XP_SECRET`, `XP_DI` | Shared install-bound signing material; mounted from secrets, never committed. |
| `XP_UID` | Account UID written after a successful login. |
| `XPENG_CLIENT_CERT`, `XPENG_CLIENT_KEY` | Container paths to mTLS certificate and private key. |
| `XPENG_USABLE_BATTERY_KWH` | Usable pack capacity in kWh. |
| `BIND_ADDRESS` | Optional host/interface for published ports; defaults to `127.0.0.1`. |
| `XPENG_HOST_DATA_DIR` | Host directory mounted to the adapter runtime directory; defaults to `../data/engine`. |

## 4. Build and start

Main stack:

```bash
docker compose up -d --build
```

Adapter login service:

```bash
cd adapter
docker compose up -d --build
```

Adapter collector:

```bash
docker compose --profile collector up -d --build
```

## 5. Health checks

Main engine:

```bash
curl -fsS http://127.0.0.1:8201/healthz
```

Adapter collector, with the token from `adapter/.env`:

```bash
curl -fsS -H "Authorization: Bearer ${PROVIDER_TOKEN}" \
  http://127.0.0.1:8210/healthz
```

Web app and Grafana are available on the configured host ports. Check Compose
status and logs if a service does not report healthy:

```bash
docker compose ps
docker compose logs --tail=100 engine xpengmate
```

## 6. Build notes

- This release permits online dependency fetch during public builds: Docker
  base images, Elixir/Hex dependencies and Python/PyPI packages are downloaded
  at build time.
- The Elixir Dockerfile fetches production Hex dependencies during `docker compose build`.
- The adapter base image installs Python requirements from `adapter/requirements.txt`.
- The collector runtime reuses the adapter base image and copies `app/`.
- Published ports default to loopback. Set `BIND_ADDRESS` only for a private
  LAN or VPN interface.

## 7. Map and geocoding setup

See `docs/MAPS.md` for the Amap tile layer, Amap regeo endpoint, Nominatim
fallback, GCJ-02/WGS-84 coordinate-system notes and Grafana panel list.

## 8. Backup

Back up at least:

- Main and adapter `.env` files.
- `data/engine/secrets/` and `data/engine/certs/`.
- PostgreSQL database, using a normal Postgres dump or container volume backup.
- Grafana provisioning dashboards already live in this source tree; Grafana
  data volume may still contain local preferences.

Stop or briefly quiesce writes before a database dump so backup rows remain
consistent.
