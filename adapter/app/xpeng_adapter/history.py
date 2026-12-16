"""Read-only history endpoint response summaries.

These helpers record endpoint availability, business code, response keys and
array lengths only. Raw trip coordinates, charge samples and report values are
not copied into audit reports or Provider responses.
"""

from __future__ import annotations

from typing import Any, Mapping

from .account import HistoryEndpoint


def _array_lengths(data: Any) -> dict[str, int]:
    arrays: dict[str, int] = {}
    if isinstance(data, Mapping):
        for key, value in data.items():
            if isinstance(value, list):
                arrays[key] = len(value)
    elif isinstance(data, list):
        arrays["data"] = len(data)
    return arrays


def summarize_endpoint(endpoint: HistoryEndpoint, response: Mapping[str, Any]) -> dict[str, Any]:
    code = response.get("code")
    desc = response.get("desc") or response.get("msg") or ""
    data = response.get("data")
    inner_code = data.get("code") if isinstance(data, Mapping) else None
    inner_msg = data.get("msg") if isinstance(data, Mapping) else None
    arrays = _array_lengths(data) if inner_code in (None, 200) else {}
    data_keys = sorted(data.keys()) if isinstance(data, Mapping) else []
    record_count = max(arrays.values()) if arrays else None
    accessible = code == 200 and data is not None and inner_code in (None, 200)

    return {
        "category": endpoint.category,
        "method": endpoint.method,
        "path": endpoint.path,
        "business_code": inner_code if inner_code is not None else code,
        "description": inner_msg or desc,
        "accessible": accessible,
        "data_keys": data_keys,
        "arrays": arrays,
        "record_count": record_count,
        "note": endpoint.note,
    }
