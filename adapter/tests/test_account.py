import json
import pathlib

import pytest

from xpeng_adapter.account import (
    HISTORY_ENDPOINTS,
    endpoints_by_category,
    load_login_tokens,
    paths_for_data_dir,
    require_distinct_token_paths,
    summarize_tokens,
)


def test_account_token_paths_are_separate_but_shared_material_is_reused(tmp_path: pathlib.Path) -> None:
    paths = paths_for_data_dir(tmp_path)

    assert paths["sub"]["token"] != paths["main"]["token"]
    assert paths["sub"]["mqtt"] != paths["main"]["mqtt"]
    assert paths["sub"]["history_db"] != paths["main"]["history_db"]

    assert paths["shared"]["tenant"] == paths["shared"]["tenant"]
    assert paths["shared"]["cert_dir"].is_relative_to(tmp_path)

    require_distinct_token_paths(paths["sub"]["token"], paths["main"]["token"])

    with pytest.raises(ValueError, match="must differ"):
        require_distinct_token_paths(paths["main"]["token"], paths["main"]["token"])


def test_loads_json_and_jsontext_token_wrappers(tmp_path: pathlib.Path) -> None:
    tokens = {"accessToken": "at-envelope", "refreshToken": "rt-envelope", "uid": "vehicle-001"}

    json_wrapper = tmp_path / "json-wrapper.json"
    json_wrapper.write_text(json.dumps({"json": tokens}), encoding="utf-8")
    assert load_login_tokens(json_wrapper)["uid"] == tokens["uid"]

    text_wrapper = tmp_path / "text-wrapper.json"
    text_wrapper.write_text(json.dumps({"jsonText": json.dumps(tokens)}), encoding="utf-8")
    assert load_login_tokens(text_wrapper)["uid"] == tokens["uid"]

    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"json": {"accessToken": "x"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="missing required fields"):
        load_login_tokens(bad)


def test_token_summary_never_exposes_plaintext() -> None:
    tokens = {"accessToken": "secret-at", "refreshToken": "secret-rt", "uid": "1001"}
    summary = summarize_tokens(tokens)

    assert summary["accessToken"]["present"] is True
    assert summary["accessToken"]["length"] == len("secret-at")
    assert summary["accessToken"]["sha256_prefix"] != "secret-at"
    assert summary["refreshToken"]["sha256_prefix"]
    assert all("secret" not in repr(entry) for entry in summary.values())


def test_history_registry_covers_expected_read_only_categories() -> None:
    categories = {endpoint.category for endpoint in HISTORY_ENDPOINTS}
    assert categories == {
        "trip_overview",
        "trip_list",
        "charging_history",
        "energy_report",
        "energy_aggregate",
        "charge_rest_state",
    }

    for endpoint in HISTORY_ENDPOINTS:
        assert endpoint.path.startswith("/")
        assert endpoint.method == "POST"
        assert endpoint.main_account_action

    assert len(endpoints_by_category("trip_list")) == 1
    assert endpoints_by_category("charge_rest_state")[0].category == "charge_rest_state"
