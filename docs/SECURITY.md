# Security notes

## Secrets that must stay out of Git

The following are runtime secrets or private vehicle data and must not be
committed, pasted into issue trackers, or included in release archives:

- `.env` files and real environment variable values.
- XPENG access tokens, refresh tokens, account UID and login session files.
- mTLS client certificates, private keys, tenant material and signing secrets.
- MQTT broker credentials and broker passwords.
- Provider/Bearer tokens, database passwords, Grafana passwords and Ntfy
  credentials.
- Database dumps, position history, trip exports, logs containing vehicle
  snapshots, and screenshots showing VIN, license plate, home location or
  account identifiers.

## File permissions

On the host, store secret files with owner-only permissions:

```bash
chmod 600 .env data/engine/secrets/main/* data/engine/certs/*
```

The adapter secrets store writes token files atomically and should not expose
token strings in health responses or logs.

## Network exposure

- Web, engine, adapter and API ports should remain on `127.0.0.1` unless a
  private LAN/VPN interface is explicitly required.
- Do not publish the login service, collector health endpoint, database or
  MQTT broker directly to the public internet.
- If a reverse proxy is used, terminate TLS there and restrict access with
  authentication and network ACLs.

## Session discipline

- One XPENG account session should be owned by one client. Avoid running the
  adapter, official app, Home Assistant integration and another collector with
  the same refresh token simultaneously.
- Refresh-token renewal, MQTT connection and REST polling belong to the
  background adapter service; the login page is only for interactive sign-in.
- Health endpoints expose service state and credential presence, not token
  plaintext. Treat any health response as sensitive on a shared host.

## Vehicle commands

This release exposes telemetry and dashboards. It does not enable door,
window, climate, charging, sentry, camera or summon control commands.

## Release hygiene before publishing

Before creating a public repository or archive:

1. Confirm no `.env`, certificate, key, token JSON, database dump or log file
   is present in the source tree.
2. Search for VIN, license plate, vehicle ID, internal IP addresses, personal
   domains, absolute host paths and account identifiers.
3. Verify test fixtures use synthetic values only.
4. Keep real Amap, Home Assistant, Ntfy or provider keys in local `.env` files.
