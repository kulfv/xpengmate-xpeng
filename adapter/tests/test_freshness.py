from xpeng_adapter.freshness import FreshnessTracker


def test_reply_opens_ignore_window_and_deduplicates_push_ids() -> None:
    tracker = FreshnessTracker(ignore_window_ms=6000)
    tracker.mark_request("req-1")

    assert tracker.accept({"msg_ref": "req-1", "instant": {}}, now_ms=1000) is True
    assert tracker.accept({"msg_id": "push-1"}, now_ms=1001) is False
    assert tracker.accept({"msg_id": "push-2"}, now_ms=8000) is True
    assert tracker.accept({"msg_id": "push-2"}, now_ms=8001) is False


def test_pushes_before_a_request_are_not_treated_as_replies() -> None:
    tracker = FreshnessTracker()

    assert tracker.accept({"msg_id": "push-1", "instant": {}}, now_ms=1000) is True
    assert tracker.accept({"msg_id": "push-1"}, now_ms=1001) is False
