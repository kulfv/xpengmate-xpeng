"""Status-frame freshness rules ported from the domestic protocol research.

A full-status query can receive an acknowledgement frame without ``instant``,
followed by the real snapshot frame. After the reply with ``instant`` arrives,
non-reply pushes inside the short ignore window are dropped to avoid a late,
stale snapshot overwriting the fresh values. Replayed frames are deduplicated
by ``msg_id``.
"""

from __future__ import annotations

import time
from typing import Any, Mapping

SEEN_PUSH_LIMIT = 64
IGNORE_WINDOW_MS = 6000


class FreshnessTracker:
    def __init__(self, ignore_window_ms: int = IGNORE_WINDOW_MS) -> None:
        self.ignore_window_ms = ignore_window_ms
        self.ignore_until = 0
        self.seen: set[str] = set()
        self.pending_reply_id = ""

    def mark_request(self, msg_id: str) -> None:
        self.pending_reply_id = msg_id

    @staticmethod
    def has_instant(body: Mapping[str, Any]) -> bool:
        return "instant" in body or "interval" in body

    def _is_reply(self, body: Mapping[str, Any]) -> bool:
        if not self.pending_reply_id:
            return False
        return str(body.get("msg_ref") or body.get("msg_id") or "") == self.pending_reply_id

    def accept(self, body: Mapping[str, Any], now_ms: int | None = None) -> bool:
        now = now_ms or int(time.time() * 1000)
        if self._is_reply(body):
            self.ignore_until = now + self.ignore_window_ms
            return True

        if now < self.ignore_until:
            return False

        msg_id = str(body.get("msg_id") or body.get("msg_ref") or "")
        if msg_id:
            if msg_id in self.seen:
                return False
            if len(self.seen) >= SEEN_PUSH_LIMIT:
                self.seen.clear()
            self.seen.add(msg_id)
        return True
