# XPengMate XPENG Adapter Stack

English | [中文](README.zh-CN.md)

Self-hosted telemetry stack for an XPENG vehicle, based on a TeslaMate-derived
Elixir web app, a Python provider/relay engine, PostgreSQL, Mosquitto MQTT,
Grafana dashboards, an optional Python login/collector adapter, and an optional
local Ntfy watchdog.

The stack is designed for read-only telemetry: drives, charging sessions,
positions, vehicle status and dashboards. Vehicle control commands are not
enabled by this release.

## Repository layout

```text
.
├── elixir/                 # TeslaMate-derived Elixir web application
├── engine/                 # Python engine: XPENG source, HA source, or provider relay
├── grafana/                # Grafana provisioning and dashboards
├── adapter/                # Optional XPENG login service and Tesla-compatible collector
├── watchdog/               # Optional local health watchdog and wake observer
├── scripts/                # Deployment, credential installation and smoke-test helpers
├── docs/                   # Architecture, deployment and security notes
├── docker-compose.yml      # Main web/engine/database/MQTT/Grafana stack
├── docker-compose.teslamateapi.yml
├── Dockerfile              # Elixir web image
└── .env.example            # Non-secret variable names and placeholders
```

## Prerequisites

- Linux host with Docker Engine and the Docker Compose plugin.
- Outbound network access for Docker base images, Hex/Elixir dependencies and
  PyPI packages during image build.
- A private directory for certificates, login tokens, MQTT credentials and
  runtime state. These files are mounted into containers; they are never baked
  into an image and must not be committed to Git.

## Quick start

### 1. Prepare the main stack environment

```bash
cp .env.example .env
chmod 600 .env
```

Fill in the required values:

- `ENCRYPTION_KEY`, `SECRET_KEY_BASE`, `RELEASE_COOKIE`: application secrets.
- `DATABASE_PASS`: PostgreSQL password.
- `GRAFANA_ADMIN_PASSWORD`: Grafana administrator password.
- `XPENG_PROVIDER_TOKEN`: strong random Bearer token shared by the web app,
  engine and optional adapter. Generate it with:

```bash
openssl rand -hex 24
```

- `XPENG_VIN`, `XPENG_USABLE_BATTERY_KWH`, `XPENG_CAR_NAME`: local vehicle
  display configuration.
- `AMAP_KEY`: optional Amap Web service key for domestic reverse geocoding.
  Leave empty if you do not use Amap.

Create the local runtime directories:

```bash
mkdir -p data/engine/certs data/engine/secrets/main data/engine/state data/engine/logs
```

### 2. Start the main stack

```bash
docker compose up -d --build
```

Check the services:

```bash
docker compose ps
curl -fsS http://127.0.0.1:8201/healthz
```

Default local addresses:

- Web app: `http://localhost:${XPENGMATE_PORT:-4100}`
- Grafana: `http://localhost:${GRAFANA_PORT:-3003}`

The engine listens on `127.0.0.1:8201` on the host; the web app reaches it over
the Compose network.

### 3. Optional XPENG login/collector adapter

```bash
cd adapter
cp .env.example .env
chmod 600 .env
docker compose up -d --build
docker compose --profile collector up -d --build
```

The login service binds to `${BIND_ADDRESS:-127.0.0.1}:8765`. The collector
health endpoint binds to `${BIND_ADDRESS:-127.0.0.1}:8210`. Expose these only on
a private LAN or VPN interface, never on the public internet.

Use a dedicated XPENG account bound to, or authorized for, the target vehicle.
An authorized shared or secondary account can collect live REST snapshots and
MQTT telemetry; cloud history report endpoints may remain limited.

If the main engine uses the adapter as an upstream provider, set in the main
`.env`:

```text
XPENG_SOURCE=provider
XPENG_PROVIDER_UPSTREAM_URL=http://<private-adapter-host>:8210
XPENG_PROVIDER_UPSTREAM_TOKEN=<same-strong-token-as-PROVIDER_TOKEN>
```

Use the adapter's Compose service name or a private LAN address only when the
two stacks share a network.

## Data sources

The engine supports three live-source modes:

| `XPENG_SOURCE` | Purpose |
| --- | --- |
| `xpeng` | Engine authenticates directly with the XPENG cloud using mounted certificates, tenant material and account tokens. |
| `ha` | Reads telemetry from a Home Assistant XPENG integration over its websocket. |
| `provider` | Relays another Tesla-compatible XPENG provider, such as the optional collector in `adapter/`. |

See `docs/ARCHITECTURE.md` for the provider contract and process boundaries.

## Maps and domestic geocoding

The upstream default map/reverse-geocoding path uses OpenStreetMap/Nominatim.
On networks where Nominatim is unreachable, set `AMAP_KEY` to an Amap Web
service key. The Amap tile layer and reverse-geocoding path are optional; the
key belongs in `.env`, not in source code, dashboards or documentation examples.

Coordinates from different map providers may use different datum systems. Do
not mix WGS-84 OSM coordinates with GCJ-02 Amap coordinates without a documented
conversion step. See `docs/MAPS.md` for tile, geocoding, coordinate-system and
Grafana panel details.

## Configuration and operations

- Deployment details: `docs/DEPLOYMENT.md` / `docs/DEPLOYMENT.zh-CN.md`
- Map and geocoding notes: `docs/MAPS.md` / `docs/MAPS.zh-CN.md`
- Security and secret handling: `docs/SECURITY.md`
- Adapter notes: `adapter/README.md`
- Watchdog notes: `watchdog/README.md`
- Publication checklist: `docs/RELEASE-CHECKLIST.md`

## Development checks

Adapter Python tests:

```bash
cd adapter
python3 -m pip install -r requirements.txt pytest
PYTHONPATH=app pytest -q
```

The Elixir application tests require the normal Elixir/OTP toolchain and run
from `elixir/`.

## Upstream attribution and license

This repository contains modified code derived from TeslaMate and related open
source XPENG integration work. Keep the supplied `LICENSE`, `NOTICE`,
`CHANGELOG.md` and `TRADEMARK.md` files intact. Review the upstream license
terms before redistributing.
