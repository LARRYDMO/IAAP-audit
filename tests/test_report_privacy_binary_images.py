"""Opaque captured PNGs survive export without weakening text/secret redaction."""

from __future__ import annotations

import base64
import binascii
import io
import json

import pytest
from PIL import Image

from a11y_audit.report.privacy import public_report_data

CAPTURE_FIELDS = (
    "screenshot_crop_b64",
    "prior_screenshot_crop_b64",
    "focused_screenshot_b64",
    "unfocused_screenshot_b64",
    "focus_state_screenshot_b64",
    "unfocused_state_screenshot_b64",
)


def _opaque_png() -> tuple[bytes, str]:
    # This harmless ancillary binary chunk's *encoding* coincidentally resembles
    # an access-key token. It is not plaintext credentials or an input-value pixel.
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), "#123456").save(buffer, format="PNG")
    png = buffer.getvalue()
    prefix, kind = png[:33], b"raNd"
    payload = b"\xff" + base64.b64decode("AKIAIOSFODNN7EXAMPLE") + b"\xff\xff\xff"
    chunk = len(payload).to_bytes(4, "big") + kind + payload
    chunk += binascii.crc32(kind + payload).to_bytes(4, "big")
    png = prefix + chunk + png[33:]
    with Image.open(io.BytesIO(png)) as image:
        image.load()
        assert image.size == (2, 2)
    encoded = base64.b64encode(png).decode("ascii")
    assert "/AKIAIOSFODNN7EXAMPLE/" in encoded
    return png, encoded


@pytest.mark.parametrize("field", CAPTURE_FIELDS)
def test_raw_capture_preserves_exact_pixels_like_data_uri(field):
    png, raw = _opaque_png()
    original = {"nested": [{field: raw}], "error": "Authorization: Bearer PRIVATE_BEARER"}
    result = public_report_data(original)
    assert result["nested"][0][field] == raw
    assert base64.b64decode(result["nested"][0][field], validate=True) == png
    assert public_report_data("data:image/png;base64," + raw) == "data:image/png;base64," + raw
    assert "PRIVATE_BEARER" not in result["error"]
    assert original["nested"][0][field] == raw


def test_nested_json_capture_preserves_binary_and_redacts_sibling_secret():
    _, raw = _opaque_png()
    source = json.dumps({"screenshot_crop_b64": raw, "api_key": "PRIVATE_KEY"})
    public = json.loads(public_report_data({"evidence_json": source})["evidence_json"])
    assert public == {"screenshot_crop_b64": raw, "api_key": "[redacted]"}


@pytest.mark.parametrize("field", ("api_key", "authorization", "password"))
def test_secret_parent_keys_precede_valid_png_fast_path(field):
    _, raw = _opaque_png()
    assert public_report_data({field: {"screenshot_crop_b64": raw}}) == {field: "[redacted]"}


@pytest.mark.parametrize("field", ("file_path", "database", "storage_state"))
def test_private_path_keys_precede_valid_png_fast_path(field):
    _, raw = _opaque_png()
    assert public_report_data({field: raw}) == {field: "[local path omitted]"}


@pytest.mark.parametrize(
    "value",
    (
        "Authorization: Bearer PRIVATE_BEARER",
        r"C:\Users\private\session.json",
        '<input type="password" value="PRIVATE_VALUE">',
        '{"access_token":"PRIVATE_TOKEN"}',
    ),
)
def test_plaintext_in_capture_field_still_crosses_full_privacy_boundary(value):
    result = public_report_data({"screenshot_crop_b64": value})["screenshot_crop_b64"]
    assert result == public_report_data({"ordinary_text": value})["ordinary_text"]
    assert "PRIVATE_" not in result
    assert "session.json" not in result


@pytest.mark.parametrize("field", ("image_b64", "arbitrary_b64", "screenshot_crop_b64_password"))
def test_other_base64_and_secret_fields_do_not_acquire_binary_bypass(field):
    _, raw = _opaque_png()
    result = public_report_data({field: raw})[field]
    assert result != raw
    if field.endswith("password"):
        assert result == "[redacted]"


@pytest.mark.parametrize("corruption", ("trailing_bytes", "truncated", "bad_crc", "bad_pixels"))
def test_invalid_png_base64_retains_text_redaction(corruption):
    png, _ = _opaque_png()
    if corruption == "trailing_bytes":
        png += b"trailing bytes after IEND"
    elif corruption == "truncated":
        png = png[:-12]
    elif corruption == "bad_crc":
        png = png[:60] + bytes([png[60] ^ 1]) + png[61:]
    else:
        offset = png.index(b"IDAT")
        size = int.from_bytes(png[offset - 4 : offset], "big")
        damaged = b"x" * size
        crc = binascii.crc32(b"IDAT" + damaged).to_bytes(4, "big")
        png = png[: offset + 4] + damaged + crc + png[offset + 8 + size :]
    raw = base64.b64encode(png).decode("ascii")
    assert "AKIAIOSFODNN7EXAMPLE" in raw
    assert public_report_data({"screenshot_crop_b64": raw})["screenshot_crop_b64"] != raw
