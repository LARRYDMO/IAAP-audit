"""Public mappings redact dynamic keys without losing page observations."""

import json
import re
from typing import Any

from a11y_audit.crawler.execution import url_identity
from a11y_audit.report.privacy import public_report_data


def _signed_url(signature: str) -> str:
    return (
        "https://example.test/audit?AWSAccessKeyId=AKIAIOSFODNN7EXAMPLE"
        f"&X-Amz-Signature={signature}&token=private-token&key=private-key"
    )


def _assert_no_credentials(value: Any) -> None:
    text = json.dumps(value)
    for pattern in (r"AKIA[0-9A-Z]{16}", r"X-Amz-Signature", r"token=", r"key="):
        assert not re.search(pattern, text, re.I), text
    assert "private-token" not in text
    assert "private-key" not in text


def test_signed_url_mapping_key_is_redacted_and_keeps_numeric_count() -> None:
    url = _signed_url("signature-one")
    raw = {"page_breakdown": {url: 3}}

    public = public_report_data(raw)

    _assert_no_credentials(public)
    [(key, count)] = public["page_breakdown"].items()
    assert key.startswith("https://example.test/audit")
    assert url_identity(url) in key
    assert count == 3
    assert raw == {"page_breakdown": {url: 3}}


def test_redacted_display_url_collision_retains_distinct_identity_and_counts() -> None:
    first, second = _signed_url("signature-one"), _signed_url("signature-two")
    public = public_report_data({"page_breakdown": {first: 2, second: 5}})

    _assert_no_credentials(public)
    breakdown = public["page_breakdown"]
    assert len(breakdown) == 2
    assert sorted(breakdown.values()) == [2, 5]
    assert sum(breakdown.values()) == 7
    for url, count in ((first, 2), (second, 5)):
        assert next(value for key, value in breakdown.items() if url_identity(url) in key) == count


def test_mapping_key_redaction_is_recursive_in_nested_json_strings() -> None:
    url = _signed_url("signature-one")
    raw = {"evidence_json": json.dumps({"nested": {url: {"api_key": "PRIVATE_API"}}})}

    public = public_report_data(raw)

    _assert_no_credentials(public)
    nested = json.loads(public["evidence_json"])["nested"]
    assert len(nested) == 1
    assert next(iter(nested.values())) == {"api_key": "[redacted]"}
    assert "PRIVATE_API" not in json.dumps(public)


def test_redacted_text_mapping_keys_preserve_all_observations() -> None:
    raw = {
        "notes": {"Authorization: Bearer PRIVATE_ONE": 2, "Authorization: Bearer PRIVATE_TWO": 4}
    }

    public = public_report_data(raw)

    assert "PRIVATE_" not in json.dumps(public)
    assert len(public["notes"]) == 2
    assert list(public["notes"].values()) == ["[redacted]", "[redacted]"]


def test_fragment_variants_of_same_page_identity_aggregate_breakdown_counts() -> None:
    url = _signed_url("signature-one")
    public = public_report_data({"page_breakdown": {url + "#first": 2, url + "#second": 5}})

    _assert_no_credentials(public)
    assert list(public["page_breakdown"].values()) == [7]
    assert url_identity(url) in next(iter(public["page_breakdown"]))
