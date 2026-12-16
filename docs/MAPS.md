# Map and geocoding configuration

This stack has three independent map-related parts:

1. **Reverse geocoding:** converts saved latitude/longitude into an address.
2. **Raster map tiles:** background imagery shown by the web app and Grafana.
3. **External location link:** opens the current vehicle position in a browser map.

## Data flow

```text
Vehicle / adapter / engine
        │
        ▼
PostgreSQL positions (latitude, longitude)
        │
        ├──► Elixir Geocoder ──► Amap regeo (if AMAP_KEY is set)
        │                        └─ otherwise Nominatim / OpenStreetMap
        ├──► Web map tile layer ──► Amap road tiles
        └──► Grafana dashboard map panels ──► Amap road tiles
```

Position history remains in the local PostgreSQL database. Only the coordinates
being looked up are sent to the configured geocoding service.

## Reverse geocoding

Source: `elixir/lib/teslamate/locations/geocoder.ex`.

| Condition | Service used | Endpoint |
| --- | --- | --- |
| `AMAP_KEY` is set | Amap reverse geocoding | `https://restapi.amap.com/v3/geocode/regeo` |
| `AMAP_KEY` is empty or unset | Nominatim / OpenStreetMap | `https://nominatim.openstreetmap.org/reverse` |

`AMAP_KEY` is a server-side secret. Put it in the main `.env` file; do not
write it into Elixir source, JavaScript, Grafana JSON, README examples or issue
trackers.

```text
AMAP_KEY=your-amap-web-service-key
```

Optional proxy for the Nominatim client:

```text
NOMINATIM_PROXY=http://proxy-host:port
```

The Amap client reads coordinates as `location=longitude,latitude`, matching
the Amap regeo parameter order.

## Raster tiles

### Web app

Source: `elixir/lib/teslamate_web/components/map_components.ex`.

Current Amap tile URL:

```text
https://webrd0{s}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}
```

Subdomains `1`, `2`, `3` and `4` are rotated by the map client. This tile
endpoint does not use the `AMAP_KEY` in the current configuration.

### Grafana dashboards

The Amap tile URL is embedded in these dashboard JSON files:

- `grafana/dashboards/trip.json`
- `grafana/dashboards/visited.json`
- `grafana/dashboards/charging-stats.json`
- `grafana/dashboards/internal/drive-details.json`
- `grafana/dashboards/internal/charge-details.json`

If you switch the web map to another tile provider, update these Grafana panels
as well; otherwise trip and Grafana maps can use different basemaps.

## Coordinate systems

- Amap domestic road tiles use **GCJ-02**.
- Upstream OpenStreetMap/Nominatim basemaps and place labels normally use
  **WGS-84**.
- The current Amap tile path is kept on the same GCJ-02 basis as the stored
  vehicle coordinates to avoid a marker-to-tile offset.

Implementation caveat: the adapter snapshot metadata records
`coordinate_system="GCJ-02"` when the feed `coordType` is `2`. The engine's
Tesla-compatible provider state still sets `native_type="WGS"`; this is a
compatibility metadata field and does not perform a GCJ-02 to WGS-84
conversion.

Do not mix WGS-84 OSM tiles with GCJ-02 coordinates without an explicit datum
conversion. A visible marker offset or misplaced trip line usually means the
tile datum and stored coordinate datum differ.

## External marker link

The vehicle summary page opens:

```text
https://uri.amap.com/marker?position=longitude,latitude
```

This link only opens a public Amap map page; it does not send telemetry or
vehicle control commands.

## Amap key setup

1. Sign in to the Amap open platform console and create a Web service key.
2. Restrict the key according to the provider's security controls, such as
   allowed referrers or server IP addresses where supported.
3. Copy only the key into the local `.env` file.
4. Restart the web/engine service after changing `AMAP_KEY`.

## Domestic network notes

Nominatim/OpenStreetMap may be unreachable or slow on some domestic networks.
If `AMAP_KEY` is empty and Nominatim times out, place names can remain empty
even when tiles and trip paths display correctly.

## Switching back to OpenStreetMap tiles

To remove the Amap tile layer:

1. Replace the tile URL in `map_components.ex` with an OSM tile URL.
2. Replace the Amap tile URL in the five Grafana dashboard JSON files listed
   above.
3. Review coordinate datum conversion before mixing OSM WGS-84 tiles with this
   project's stored coordinates.
4. Leave `AMAP_KEY` empty if you also want Nominatim used for address lookup.

## Privacy checklist

- `AMAP_KEY`, tokens and passwords stay in local `.env` files.
- Do not commit Amap console screenshots that expose a real key.
- Remove home address, parking location, VIN, license plate or account
  identifiers from map screenshots before sharing.
- Review the geocoding provider's terms and data policy before deployment.
