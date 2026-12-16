"""XPENG domestic-to-standard Provider adapter prototype."""

from .mapping import normalize
from .provider import SnapshotStore, create_server

__all__ = ["normalize", "SnapshotStore", "create_server"]
