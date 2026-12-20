"""Large evidence packets can share field-name checks, never their values."""

from __future__ import annotations

import json

import pytest

from a11y_audit.report import privacy


@pytest.mark.parametrize("mode", ["report", "check"])
def test_checked_names_are_local_and_values_still_redacted(
    monkeypatch: pytest.MonkeyPatch, mode: str,
) -> None:
    """Repeated fields across distinct records and nested JSON get one name check."""
    rows = [
        {
            "selector": f"#id-{index}",
            "api_key": f"PRIVATE_{index}",
            "detail": json.dumps({"selector": f"#next-{index}", "note": "token=PRIVATE"}),
            "field": f'<input value="PRIVATE_{index}">',
            "url": f"https://example.test/{index}?token=PRIVATE",
        }
        for index in range(40)
    ]
    report = mode == "report"
    expected = privacy._public_data(rows, trust_catalogue=report, sanitize_html=not report)
    calls: list[str] = []
    redact = privacy._redact_form_values

    def count(text: str) -> str:
        calls.append(text)
        return redact(text)

    monkeypatch.setattr(privacy, "_redact_form_values", count)
    export = privacy.public_report_data if report else privacy.public_check_data
    actual = export(rows)
    assert actual == expected
    assert "PRIVATE" not in json.dumps(actual)
    assert calls.count("selector") == 1
    assert calls.count("note") == 1
    assert [item["selector"] for item in actual] == [item["selector"] for item in rows]
    assert export(rows) == expected
    assert calls.count("selector") == 2


def test_checked_names_have_a_bound_and_exclude_changed_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cache must never convert a previously redacted key into its original name."""
    monkeypatch.setattr(privacy, "_CHECKED_NAME_LIMIT", 2)
    credential = "AKIA" + "X" * 16
    rows = [
        {credential: 123, "a": 1, "b": 2, "c": 3, "note": "Authorization: Bearer PRIVATE"}
        for _ in range(4)
    ]
    names: set[str] = set()
    actual = privacy._public_data(
        rows, trust_catalogue=True, sanitize_html=False, checked_names=names,
    )
    assert names == {"a", "b"}
    assert actual == privacy._public_data(rows, trust_catalogue=True, sanitize_html=False)
    assert credential not in json.dumps(actual)
    assert "PRIVATE" not in json.dumps(actual)
