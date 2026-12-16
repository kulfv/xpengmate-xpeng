"""Runtime configuration for vendored XPENG domestic protocol.

The public repository keeps XP_SECRET, device fingerprint, UID and certificate
paths out of version control. In this adapter those values are supplied by the
deployed environment or mounted secret files; this module does not read a local
work/local.env file.
"""

from __future__ import annotations

import os


def get(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None or value == "":
        if default is None:
            raise RuntimeError(f"缺少环境变量 {name}")
        return default
    return value
