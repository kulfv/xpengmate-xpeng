# XPENG adapter: login service and collector

`adapter/` contains an optional Python service for domestic XPENG account
sign-in, token persistence, REST snapshot mapping, MQTT read-only collection,
and a Tesla-compatible Provider HTTP layer.

## Services

- `xpeng-adapter-login`: interactive login service on container port `8765`.
- `xpeng-adapter-collector`: Provider/collector service on container port
  `8210`, started with the `collector` Compose profile.

## Account requirement

Sign in with the vehicle's main/primary XPENG account. A secondary or
sub-account does not have the required vehicle-data permissions, so REST
snapshots and MQTT telemetry may be unavailable or incomplete. Do not run a
separate sub-account collector for this deployment.

## Start

```bash
cp .env.example .env
chmod 600 .env
docker compose up -d --build
docker compose --profile collector up -d --build
```

The login page and collector default to loopback publishing. Set
`BIND_ADDRESS` only for a private LAN or VPN interface.

## Runtime data

The adapter mounts `${XPENG_HOST_DATA_DIR:-../data/engine}` to `/data/engine`
inside the container. Place shared certificates under `certs/` and account
tokens/MQTT credentials under `secrets/main/`. These directories are excluded
from Git.

## Configuration

See `../docs/DEPLOYMENT.md` for the adapter environment variable table. The
adapter `PROVIDER_TOKEN` must match the token expected by the upstream engine
when relay mode is enabled.

## Source layout

```text
app/
├── login_service.py
├── collector_service.py
├── verify_rest.py
├── verify_history.py
├── vendor/                  # Domestic signing, login and renewal helpers
└── xpeng_adapter/
    ├── account.py           # Account isolation and history endpoints
    ├── adapter_service.py
    ├── freshness.py
    ├── history.py
    ├── mapping.py
    ├── mqtt.py
    ├── provider.py
    ├── secrets_store.py
    ├── session.py
    ├── snapshot.py
    └── weather.py
```

## Read-only behavior

The collector reads REST snapshots and MQTT telemetry. It does not send vehicle
control commands.

## Tests

```bash
python3 -m pip install -r requirements.txt pytest
PYTHONPATH=app pytest -q
```

## Verification scripts

After login, the login container can run:

```bash
docker compose exec xpeng-adapter-login python /app/verify_rest.py
docker compose exec xpeng-adapter-login python /app/verify_history.py
```

These scripts report field presence, types, lengths and business response keys;
they should not print token plaintext or MQTT passwords.
