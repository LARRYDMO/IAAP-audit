"""Repeated report references keep privacy, independent output and bounded work."""

from __future__ import annotations

import base64
import io
import json
from collections.abc import Mapping

import pytest
from PIL import Image

from a11y_audit.report import privacy


def _without_memo(value, *, key=""):
    return privacy._public_data(value, key=key, trust_catalogue=True, sanitize_html=False)


def _count_redaction(monkeypatch):
    counts = []
    original = privacy._redact_form_values

    def count(value):
        counts.append(value)
        return original(value)

    monkeypatch.setattr(privacy, "_redact_form_values", count)
    return counts


def _png():
    buffer = io.BytesIO()
    Image.new("RGB", (3, 2), "#41545d").save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def test_repeated_finding_context_reduces_text_work_and_preserves_all_values(
    monkeypatch, record_property
):
    raw = _png()
    detail = json.dumps({
        "html": '<input value="PRIVATE_FORM">',
        "screenshot_crop_b64": raw,
        "access_token": "PRIVATE_TOKEN",
    })
    finding = {
        "id": 17,
        "selector": "#contrast-aa",
        "detail": detail,
        "occurrences": [{
            "id": 23,
            "evidence": [{"id": 29, "content": detail, "screenshot_crop_b64": raw}],
            "note": "Authorization: Bearer PRIVATE_BEARER",
        }],
    }
    source = {
        "findings": [finding] * 24,
        "criteria": [{"findings": [finding] * 8}] * 3,
        "readable_report": {"actions": [finding] * 24},
    }
    before = json.dumps(source)
    counts = _count_redaction(monkeypatch)
    expected = _without_memo(source)
    baseline = len(counts)
    counts.clear()

    actual = privacy.public_report_data(source)

    record_property("logical_redaction_calls_without_memo", baseline)
    record_property("logical_redaction_calls_public_boundary", len(counts))
    assert actual == expected
    assert len(counts) * 8 < baseline
    assert len(actual["findings"]) == 24
    assert [item["occurrences"][0]["id"] for item in actual["findings"]] == [23] * 24
    assert actual["findings"][0]["occurrences"][0]["evidence"][0]["id"] == 29
    assert actual["findings"][0]["occurrences"][0]["evidence"][0]["screenshot_crop_b64"] == raw
    assert json.loads(actual["findings"][0]["detail"])["screenshot_crop_b64"] == raw
    assert "PRIVATE_" not in json.dumps(actual)
    assert json.dumps(source) == before


def test_repeated_public_containers_are_independent_deep_copies():
    child = {"notes": ["Authorization: Bearer PRIVATE_BEARER"]}
    finding = {"occurrences": [child, child]}
    source = [finding, finding]
    result = privacy.public_report_data(source)

    assert result == _without_memo(source)
    assert result[0] is not result[1]
    assert result[0]["occurrences"] is not result[1]["occurrences"]
    occurrences = result[0]["occurrences"] + result[1]["occurrences"]
    assert len({id(item) for item in occurrences}) == 4
    assert len({id(item["notes"]) for item in occurrences}) == 4
    occurrences[0]["notes"].append("only the selected public occurrence")
    assert [len(item["notes"]) for item in occurrences] == [2, 1, 1, 1]
    assert child["notes"] == ["Authorization: Bearer PRIVATE_BEARER"]


def test_successful_json_reuse_requires_same_input_identity_and_resets_each_export(monkeypatch):
    text = json.dumps({"note": "Authorization: Bearer PRIVATE_BEARER", "number": 2})
    equal_but_distinct = text.encode().decode()
    assert equal_but_distinct == text and equal_but_distinct is not text
    original = privacy.json.loads
    calls = []

    def loads(value, *args, **kwargs):
        calls.append(value)
        return original(value, *args, **kwargs)

    monkeypatch.setattr(privacy.json, "loads", loads)
    first = privacy.public_report_data([text, text, equal_but_distinct, text])
    assert len(calls) == 2
    second = privacy.public_report_data([text, text])
    assert len(calls) == 3
    assert first[0] == first[1] == first[2] == second[0]
    assert "PRIVATE_BEARER" not in first[0]


@pytest.mark.parametrize("field", ("api_key", "authorization", "file_path", "storage_state"))
def test_schema_gates_precede_reuse_of_an_already_public_object(field):
    shared = {"note": "Authorization: Bearer PRIVATE_BEARER"}
    source = {"first": shared, field: shared, "last": shared}
    actual = privacy.public_report_data(source)
    assert actual == _without_memo(source)
    assert actual[field] == (
        "[redacted]" if field in {"api_key", "authorization"} else "[local path omitted]"
    )
    assert "PRIVATE_BEARER" not in json.dumps(actual)


def test_config_allowlist_and_catalogue_precedence_remain_context_specific():
    source = json.dumps({"wcag_level": "AAA", "api_key": "PRIVATE_KEY", "extra": "omitted"})
    shared = {"note": "Authorization: Bearer PRIVATE_BEARER"}
    original = {
        "detail": source,
        "config_json": source,
        "ordinary": shared,
        "requires": shared,
    }
    actual = privacy.public_report_data(original)
    assert actual == _without_memo(original)
    assert json.loads(actual["config_json"]) == {"wcag_level": "AAA"}
    assert json.loads(actual["detail"])["extra"] == "omitted"
    assert actual["requires"] is shared  # The established trusted-catalogue boundary is unchanged.
    assert "PRIVATE_BEARER" not in actual["ordinary"]["note"]


def test_shared_url_mapping_keeps_context_specific_identities_and_fragment_counts():
    url = "https://example.test/page?token=PRIVATE_TOKEN"
    shared = {url + "#first": 2, url + "#second": 5}
    source = {"page_breakdown": shared, "notes": shared, "again": shared}
    actual = privacy.public_report_data(source)
    assert actual == _without_memo(source)
    assert list(actual["page_breakdown"].values()) == [7]
    assert sorted(actual["notes"].values()) == [2, 5]
    assert "PRIVATE_TOKEN" not in json.dumps(actual)
    assert actual["notes"] is not actual["again"]


@pytest.mark.parametrize(
    "text", ("Authorization: Bearer PRIVATE_BEARER", '{"broken": invalid token=PRIVATE_TOKEN')
)
def test_ordinary_and_malformed_text_are_not_memoized(monkeypatch, text):
    counts = _count_redaction(monkeypatch)
    result = privacy.public_report_data([text] * 4)
    assert len(counts) == 4 and counts == [counts[0]] * 4
    assert len(result) == 4
    assert "PRIVATE_" not in json.dumps(result)


def test_check_data_transforms_every_occurrence_without_report_memo():
    shared = {"note": "Observed condition"}
    calls = []

    def transform(value, key):
        calls.append((value, key))
        return value + f" ({len(calls)})"

    result = privacy.public_check_data([shared, shared], text_transform=transform)
    assert calls == [("Observed condition", "note"), ("Observed condition", "note")]
    assert result == [{"note": "Observed condition (1)"}, {"note": "Observed condition (2)"}]


def test_completed_parent_survives_child_churn_and_json_has_separate_budget(monkeypatch):
    monkeypatch.setattr(privacy, "_REPORT_CONTAINER_MEMO_LIMIT", 2, raising=False)
    monkeypatch.setattr(privacy, "_REPORT_JSON_MEMO_LIMIT", 2, raising=False)
    marker = "A private local path C:\\Users\\private\\report.txt"
    parent = [{"note": marker} for _ in range(12)]
    text = json.dumps({"note": "Authorization: Bearer PRIVATE_BEARER"})
    source = [text, parent, parent, [{"different": index} for index in range(20)], text]
    counts = _count_redaction(monkeypatch)
    actual = privacy.public_report_data(source)
    assert counts.count("A private local path [local path omitted]") == 12
    assert counts.count("[authorization redacted]") == 1
    assert actual == _without_memo(source)
    assert actual[1] is not actual[2]
    assert "PRIVATE_" not in json.dumps(actual)


def test_overflow_still_processes_every_distinct_value_and_redacts(monkeypatch):
    monkeypatch.setattr(privacy, "_REPORT_CONTAINER_MEMO_LIMIT", 1, raising=False)
    monkeypatch.setattr(privacy, "_REPORT_JSON_MEMO_LIMIT", 1, raising=False)
    values = [json.dumps({"index": index, "password": "PRIVATE_PASSWORD"}) for index in range(12)]
    source = [{"content": value} for value in values] * 2
    result = privacy.public_report_data(source)
    assert result == _without_memo(source)
    assert [json.loads(item["content"])["index"] for item in result] == list(range(12)) * 2
    assert "PRIVATE_PASSWORD" not in json.dumps(result)


def test_dynamic_custom_mapping_is_not_reused():
    class ChangingMapping(Mapping):
        def __init__(self):
            self.reads = 0

        def __iter__(self):
            return iter(("note",))

        def __len__(self):
            return 1

        def __getitem__(self, key):
            self.reads += 1
            return f"Observed condition {self.reads}"

    source = ChangingMapping()
    result = privacy.public_report_data([source, source])
    assert result == [{"note": "Observed condition 1"}, {"note": "Observed condition 2"}]


def test_cycles_still_raise_instead_of_publishing_incomplete_placeholders():
    source = []
    source.append(source)
    with pytest.raises(RecursionError):
        privacy.public_report_data(source)


def test_dynamic_mapping_nested_in_shared_parent_is_traversed_each_time():
    class DynamicMapping(Mapping):
        def __init__(self):
            self.reads = 0

        def __iter__(self):
            return iter(("note",))

        def __len__(self):
            return 1

        def __getitem__(self, key):
            self.reads += 1
            return f"Observation {self.reads}"

    wrapper = {"child": DynamicMapping()}
    result = privacy.public_report_data([wrapper, wrapper])
    assert result == [{"child": {"note": "Observation 1"}}, {"child": {"note": "Observation 2"}}]


@pytest.mark.parametrize("shortcut", ("requires", "file_path"))
def test_unchanged_mutable_shortcuts_retain_their_original_identity(shortcut):
    shared = {"manual": []} if shortcut == "requires" else []
    wrapper = {shortcut: shared}
    result = privacy.public_report_data([wrapper, wrapper])
    assert result[0][shortcut] is shared
    assert result[1][shortcut] is shared
    assert result[0] is not result[1]


def test_unknown_leaf_does_not_acquire_a_deepcopy_call_through_cached_parent():
    class UntouchedLeaf:
        def __deepcopy__(self, memo):
            raise AssertionError("Unknown report leaf must retain established ownership")

    leaf = UntouchedLeaf()
    wrapper = {"metadata": leaf}
    result = privacy.public_report_data([wrapper, wrapper])
    assert result[0]["metadata"] is result[1]["metadata"] is leaf


def test_dynamic_mapping_mutation_invalidates_an_earlier_cached_source():
    shared = {"note": "Before mutation"}

    class Mutator(Mapping):
        def __iter__(self):
            return iter(("mutation",))

        def __len__(self):
            return 1

        def __getitem__(self, key):
            shared["note"] = "After mutation"
            return "Recorded"

    result = privacy.public_report_data([shared, Mutator(), shared])
    assert result == [
        {"note": "Before mutation"}, {"mutation": "Recorded"}, {"note": "After mutation"}
    ]


def test_custom_mapping_key_coercion_is_not_skipped_by_parent_reuse():
    class DynamicKey:
        def __init__(self):
            self.reads = 0

        def __str__(self):
            self.reads += 1
            return f"observation_{self.reads}"

    wrapper = {DynamicKey(): "Recorded"}
    result = privacy.public_report_data([wrapper, wrapper])
    assert result == [{"observation_1": "Recorded"}, {"observation_2": "Recorded"}]


def test_custom_string_json_is_not_memoized(monkeypatch):
    class CustomString(str):
        pass

    value = CustomString('{"password": "PRIVATE_PASSWORD"}')
    original = privacy.json.loads
    calls = []

    def loads(text, *args, **kwargs):
        calls.append(text)
        return original(text, *args, **kwargs)

    monkeypatch.setattr(privacy.json, "loads", loads)
    result = privacy.public_report_data([value, value])
    assert calls == [value, value]
    assert result == ['{"password": "[redacted]"}'] * 2
