from xpeng_adapter.account import HISTORY_ENDPOINTS
from xpeng_adapter.history import summarize_endpoint
from xpeng_adapter.session import RestSession


class ProbeSession(RestSession):
    def __init__(self) -> None:
        super().__init__()
        self.vehicle = {"vehicleTypeCode": "FA"}
        self.calls: list[tuple[str, dict]] = []

    def request_raw(self, path: str, payload: dict | None = None) -> dict:
        self.calls.append((path, dict(payload or {})))
        return {
            "code": 200,
            "data": {
                "trips": [{"tripId": "t1"}, {"tripId": "t2"}],
                "odometer": 70670,
            },
        }


def test_history_summary_marks_accessible_response_and_array_lengths() -> None:
    endpoint = HISTORY_ENDPOINTS[0]
    summary = summarize_endpoint(endpoint, {
        "code": 200,
        "data": {"trips": [{"id": 1}], "reportUrl": "https://example.invalid/report"},
    })

    assert summary["accessible"] is True
    assert summary["arrays"] == {"trips": 1}
    assert summary["record_count"] == 1
    assert "reportUrl" in summary["data_keys"]


def test_history_summary_marks_business_error_without_values() -> None:
    endpoint = HISTORY_ENDPOINTS[1]
    summary = summarize_endpoint(endpoint, {"code": 300, "desc": "forbidden", "data": None})

    assert summary["accessible"] is False
    assert summary["arrays"] == {}
    assert summary["record_count"] is None


def test_history_summary_treats_inner_not_found_as_inaccessible() -> None:
    endpoint = HISTORY_ENDPOINTS[0]
    summary = summarize_endpoint(endpoint, {
        "code": 200,
        "data": {"code": 10000002, "msg": "Not Found"},
    })

    assert summary["accessible"] is False
    assert summary["business_code"] == 10000002
    assert summary["description"] == "Not Found"
    assert summary["arrays"] == {}


def test_history_probe_sends_vehicle_identity_and_returns_summary(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XPENG_MAIN_DATA_DIR", str(tmp_path))
    session = ProbeSession()
    endpoint = HISTORY_ENDPOINTS[1]

    summary = session.history_probe(endpoint)

    path, payload = session.calls[0]
    assert path == endpoint.path
    assert payload["vin"] == session.vin
    assert payload["vehicleTypeCode"] == "FA"
    assert summary["accessible"] is True
    assert summary["arrays"] == {"trips": 2}
    assert summary["record_count"] == 2
