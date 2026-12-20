"""PNG validation reuse preserves privacy, pixels and each recorded location."""

from __future__ import annotations

import base64
import binascii
import io
import json

import pytest
from PIL import Image, PngImagePlugin

from a11y_audit.report import privacy


def _png(colour="#41545d"):
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), colour).save(buffer, format="PNG")
    png = buffer.getvalue()
    # Valid ancillary bytes have an encoding resembling a credential. They must
    # remain opaque pixels, while plain text still crosses the privacy boundary.
    kind = b"raNd"
    payload = b"\xff" + base64.b64decode("AKIAIOSFODNN7EXAMPLE") + b"\xff\xff\xff"
    chunk = len(payload).to_bytes(4, "big") + kind + payload
    chunk += binascii.crc32(kind + payload).to_bytes(4, "big")
    png = png[:33] + chunk + png[33:]
    encoded = base64.b64encode(png).decode("ascii")
    assert "/AKIAIOSFODNN7EXAMPLE/" in encoded
    return encoded


def _uncached_png_boundary(value):
    return privacy._public_data(
        value,
        trust_catalogue=True,
        sanitize_html=False,
        memo=privacy._ReportTraversalMemo(),
    )


def _observe_real_validation(monkeypatch):
    counts = {"validation": 0, "decode": 0}
    validate = privacy._validated_capture_png
    load = PngImagePlugin.PngImageFile.load

    def observed_validate(value):
        counts["validation"] += 1
        return validate(value)

    def observed_load(image, *args, **kwargs):
        counts["decode"] += 1
        return load(image, *args, **kwargs)

    monkeypatch.setattr(privacy, "_validated_capture_png", observed_validate)
    monkeypatch.setattr(PngImagePlugin.PngImageFile, "load", observed_load)
    return counts


def test_reparsed_json_reuses_real_png_decode_without_reassigning_location_metadata(monkeypatch):
    images = (_png(), _png("#a9b8bf"))
    records = []
    for index in range(6):
        records.append({
            "id": index + 10,
            "detail": json.dumps({
                "occurrence_id": index + 20,
                "check_result_id": index + 30,
                "page_id": index + 40,
                "selector": f"#own-target-{index}",
                "page_url": f"https://example.test/page-{index}",
                "evidence_id": index + 50,
                "capture_metadata": {"source": f"own-{index}", "target_visible": True},
                "target_capture": {
                    "screenshot_crop_b64": images[index % 2],
                    "focused_screenshot_b64": images[index % 2],
                },
                "authorization": "PRIVATE_CREDENTIAL",
            }),
        })
    source = {"findings": records}
    source_before = json.dumps(source)
    counts = _observe_real_validation(monkeypatch)
    expected = _uncached_png_boundary(source)
    assert counts == {"validation": 12, "decode": 12}
    counts.update(validation=0, decode=0)

    actual = privacy.public_report_data(source)

    assert actual == expected
    assert counts == {"validation": 2, "decode": 2}
    for index, record in enumerate(actual["findings"]):
        own = json.loads(record["detail"])
        assert record["id"] == index + 10
        assert own["occurrence_id"] == index + 20
        assert own["check_result_id"] == index + 30
        assert own["page_id"] == index + 40
        assert own["evidence_id"] == index + 50
        assert own["selector"] == f"#own-target-{index}"
        assert own["page_url"] == f"https://example.test/page-{index}"
        assert own["capture_metadata"] == {"source": f"own-{index}", "target_visible": True}
        assert own["target_capture"] == {
            "screenshot_crop_b64": images[index % 2],
            "focused_screenshot_b64": images[index % 2],
        }
        assert own["authorization"] == "[redacted]"
    assert json.dumps(source) == source_before


def test_cached_png_decision_does_not_bypass_secret_private_or_non_capture_keys(monkeypatch):
    raw = _png()
    source = {
        "own": {"screenshot_crop_b64": raw},
        "authorization": {"screenshot_crop_b64": raw},
        "file_path": raw,
        "screenshot_crop_b64_password": raw,
        "arbitrary_b64": raw,
        "other_own": {"focused_screenshot_b64": raw},
    }
    expected = _uncached_png_boundary(source)
    counts = _observe_real_validation(monkeypatch)
    actual = privacy.public_report_data(source)
    assert actual == expected
    assert counts == {"validation": 1, "decode": 1}
    assert actual["authorization"] == actual["screenshot_crop_b64_password"] == "[redacted]"
    assert actual["file_path"] == "[local path omitted]"
    assert actual["arbitrary_b64"] != raw
    assert actual["own"]["screenshot_crop_b64"] == raw
    assert actual["other_own"]["focused_screenshot_b64"] == raw


def test_cached_invalid_decision_still_redacts_each_plaintext_occurrence(monkeypatch):
    malformed = (
        "iVBORw0KGgo broken Authorization: Bearer PRIVATE_BEARER "
        '<input value="PRIVATE_FORM">'
    )
    source = [{"screenshot_crop_b64": malformed, "id": index} for index in range(4)]
    expected = _uncached_png_boundary(source)
    counts = _observe_real_validation(monkeypatch)
    redacted = []
    original = privacy._redact_form_values

    def observe(value):
        if value.startswith("iVBORw0KGgo"):
            redacted.append(value)
        return original(value)

    monkeypatch.setattr(privacy, "_redact_form_values", observe)
    actual = privacy.public_report_data(source)
    assert actual == expected
    assert counts == {"validation": 1, "decode": 0}
    assert len(redacted) == 4
    assert "PRIVATE_" not in json.dumps(actual)
    assert [item["id"] for item in actual] == list(range(4))


def test_each_report_call_starts_fresh_png_validation_state(monkeypatch):
    raw = _png()
    source = {"screenshot_crop_b64": raw}
    counts = _observe_real_validation(monkeypatch)
    assert privacy.public_report_data(source) == source
    assert privacy.public_report_data(source) == source
    assert counts == {"validation": 2, "decode": 2}


def test_check_data_keeps_each_real_validation_and_each_text_callback(monkeypatch):
    raw = _png()
    source = [
        json.dumps({"screenshot_crop_b64": raw, "note": f"Observation {index}"})
        for index in range(4)
    ]
    counts = _observe_real_validation(monkeypatch)
    callbacks = []

    def transform(value, key):
        callbacks.append((value, key))
        return value

    result = privacy.public_check_data(source, text_transform=transform)
    assert counts == {"validation": 4, "decode": 4}
    assert callbacks == [(f"Observation {index}", "note") for index in range(4)]
    assert [json.loads(item) for item in result] == [json.loads(item) for item in source]


def test_equal_distinct_encoded_strings_share_only_the_validation_boolean(monkeypatch):
    raw = _png()
    equal = raw.encode("ascii").decode("ascii")
    assert raw == equal and raw is not equal
    counts = _observe_real_validation(monkeypatch)
    memo = privacy._CapturePngMemo()
    assert memo.valid(raw) is True
    assert memo.valid(equal) is True
    assert counts == {"validation": 1, "decode": 1}
    assert list(memo.values.items()) == [(raw, True)]
    assert memo.retained_text_bytes == len(raw)


def test_png_entry_lru_evicts_oldest_and_validates_evicted_values_again(monkeypatch):
    raw = (_png(), _png("#a9b8bf"), _png("#123456"))
    monkeypatch.setattr(privacy, "_REPORT_CAPTURE_PNG_MEMO_MAX_ENTRIES", 2)
    counts = _observe_real_validation(monkeypatch)
    memo = privacy._CapturePngMemo()
    for value in (raw[0], raw[1], raw[0], raw[2], raw[1]):
        assert memo.valid(value) is True
        assert len(memo.values) <= 2
        assert memo.retained_text_bytes == sum(len(key) for key in memo.values)
    assert counts == {"validation": 4, "decode": 4}
    assert list(memo.values) == [raw[2], raw[1]]


def test_png_text_byte_budget_evicts_and_does_not_double_count_equal_values(monkeypatch):
    raw = (_png(), _png("#a9b8bf"))
    budget = max(map(len, raw))
    assert sum(map(len, raw)) > budget
    monkeypatch.setattr(privacy, "_REPORT_CAPTURE_PNG_MEMO_MAX_TEXT_BYTES", budget)
    counts = _observe_real_validation(monkeypatch)
    memo = privacy._CapturePngMemo()
    for value in (raw[0], raw[1], raw[1].encode("ascii").decode("ascii"), raw[0]):
        assert memo.valid(value) is True
        assert memo.retained_text_bytes == sum(len(key) for key in memo.values) <= budget
    assert counts == {"validation": 3, "decode": 3}
    assert list(memo.values) == [raw[0]]
    assert memo.retained_text_bytes == len(raw[0])


@pytest.mark.parametrize("kind", ("oversized", "non_ascii", "subclass"))
def test_ineligible_values_keep_original_validation_without_cache_retention(monkeypatch, kind):
    raw = _png()
    if kind == "oversized":
        monkeypatch.setattr(privacy, "_REPORT_CAPTURE_PNG_MEMO_MAX_TEXT_BYTES", len(raw) - 1)
        value, expected, decodes = raw, True, 2
    elif kind == "non_ascii":
        value, expected, decodes = "iVBORw0KGgo\u00df", False, 0
    else:
        class EncodedString(str):
            pass

        value, expected, decodes = EncodedString(raw), True, 2
    counts = _observe_real_validation(monkeypatch)
    memo = privacy._CapturePngMemo()
    assert memo.valid(value) is expected
    assert memo.valid(value) is expected
    assert counts == {"validation": 2, "decode": decodes}
    assert not memo.values and memo.retained_text_bytes == 0


@pytest.mark.parametrize(
    "constant", ("_REPORT_CAPTURE_PNG_MEMO_MAX_ENTRIES", "_REPORT_CAPTURE_PNG_MEMO_MAX_TEXT_BYTES")
)
def test_disabled_cache_limits_keep_validation_and_output_intact(monkeypatch, constant):
    raw = _png()
    monkeypatch.setattr(privacy, constant, 0)
    counts = _observe_real_validation(monkeypatch)
    memo = privacy._CapturePngMemo()
    assert memo.valid(raw) is True
    assert memo.valid(raw) is True
    assert counts == {"validation": 2, "decode": 2}
    assert not memo.values and memo.retained_text_bytes == 0
