# Release checklist

## Current local state

- This directory is an isolated source copy for later publication.
- The running server, database, MQTT broker, containers, login sessions, tokens,
  certificates and vehicle history were not modified to prepare this copy.
- A Git remote is configured and the local `main` branch has been pushed to GitHub.

## Removed or excluded

- `.git` history from the upstream working repository.
- Real `.env` files, provider tokens, Ntfy credentials, database passwords,
  MQTT credentials, certificates and private keys.
- Runtime state, token JSON, MQTT credential files, database dumps, logs and
  local analysis reports.
- Python caches, Elixir build output, dependency directories and test caches.
- Duplicate adapter source copies and local-only diagnostic/debug mount files.

## Placeholder rules

Real vehicle and network values were replaced with synthetic placeholders in
source, tests and fixtures:

- VIN: `LSJXP00000000000`
- Vehicle ID: `vehicle-001`
- Published host bindings: `127.0.0.1` by default, overridable with
  `BIND_ADDRESS`
- Runtime data directory: `data/engine` in documentation and Compose defaults

## Verification completed

- Adapter Python tests: `24 passed`.
- Engine Python tests: `45 passed`.
- Compose YAML files parse successfully.
- Expanded local pattern scan found no copied internal IP, personal domain,
  absolute server path, real Amap key, JWT, GitHub-style token, AWS key or Slack
  token.
- VIN-like strings in upstream Elixir fixtures and the synthetic adapter/engine
  test placeholders are retained for tests. They are not current-user vehicle
  identifiers. The synthetic placeholders are `LSJXP00000000000`,
  `京A00000` and `vehicle-001`.

## Release decisions recorded

1. Repository name: `xpengmate-xpeng`.
2. Visibility: public repository.
3. The optional `watchdog/` directory is included in this release.
4. Public builds may download Docker base images, Elixir/Hex dependencies and
   Python/PyPI packages at build time; offline vendoring is not required for the
   first release.
5. Use a dedicated, vehicle-authorized XPENG account for the collector. An
   authorized shared/secondary account can collect live REST/MQTT state; cloud
   history report endpoints may remain limited.

## Remote repository state

- GitHub account verified: `kulfv`.
- Public repository: `https://github.com/kulfv/xpengmate-xpeng`.
- Pushed branch: `main`.
- Pushed source tree: 827 tracked files, matching the local committed tree.
- Latest local and remote commit: `9db7b98`.

## Remaining checks after publishing

1. Final review of upstream license, NOTICE and attribution files.
2. Keep GitHub CLI credentials outside the repository; they are stored only in
   the local sandbox credential configuration.
