"""Public weather fallback for outside temperature.

The domestic XPeng protocol does not forward an ambient sensor reading. Open-Meteo
is used only as a non-vehicle supplement; the panel should treat this as weather at
the latest parked/driven coordinate, not a direct car-body sensor value.
"""
from __future__ import annotations

import json
import math
import urllib.parse
import urllib.request
from typing import Any, Mapping

EARTH_RADIUS = 6378245.0
EE = 0.00669342162296594323


def _transform_latitude(x: float, y: float) -> float:
    ret = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y
    ret += 0.1 * x * y + 0.2 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(8.0 * y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    return ret


def _transform_longitude(x: float, y: float) -> float:
    ret = 300.0 + x + 2.0 * y + 0.1 * x * x
    ret += 0.1 * x * y + 0.1 * math.sqrt(abs(x))
    ret += (20.0 * math.sin(6.0 * x * math.pi) + 20.0 * math.sin(2.0 * x * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(8.0 * y * math.pi) + 40.0 * math.sin(y / 3.0 * math.pi)) * 2.0 / 3.0
    return ret


def gcj02_to_wgs84(lng: float, lat: float) -> tuple[float, float]:
    """Convert GCJ-02 longitude/latitude to WGS84 for standard weather APIs."""
    d_lat = _transform_latitude(lng - 105.0, lat - 35.0)
    d_lng = _transform_longitude(lng - 105.0, lat - 35.0)
    rad_lat = lat / 180.0 * math.pi
    magic = math.sin(rad_lat)
    magic = 1.0 - EE * magic * magic
    sqrt_magic = math.sqrt(magic)
    d_lat = (d_lat * 180.0) / ((EARTH_RADIUS * (1.0 - EE)) / (magic * sqrt_magic) * math.pi)
    d_lng = (d_lng * 180.0) / (EARTH_RADIUS / sqrt_magic * math.cos(rad_lat) * math.pi)
    return lng * 2.0 - (lng + d_lng), lat * 2.0 - (lat + d_lat)


def fetch_current_temperature_gcj02(lng: float, lat: float, *, timeout: float = 8.0) -> float | None:
    wgs_lng, wgs_lat = gcj02_to_wgs84(lng, lat)
    query = urllib.parse.urlencode({
        "latitude": round(wgs_lat, 8),
        "longitude": round(wgs_lng, 8),
        "current": "temperature_2m",
        "temperature_unit": "celsius",
    })
    request = urllib.request.Request(
        "https://api.open-meteo.com/v1/forecast?" + query,
        headers={
            "Accept": "application/json",
            "User-Agent": "xpengmate-adapter/0.1",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload: Mapping[str, Any] = json.load(response)
    current = payload.get("current") or {}
    temperature = current.get("temperature_2m")
    if temperature is None:
        return None
    return round(float(temperature), 1)
