"""Structured report privacy preserves binary and exact source/location identity."""

from __future__ import annotations

import base64
import binascii
import hashlib
import html
import io
import json
import re

import pytest
from jinja2 import DictLoader, Environment, select_autoescape
from PIL import Image

from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.decision.occurrences import record_finding_occurrences
from a11y_audit.report import builder, privacy
from a11y_audit.report.action_guide import build_action_guide
from a11y_audit.report.privacy import public_report_data
from a11y_audit.url_utils import sanitize_html_snippet, sanitize_text


def opaque_png():
    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), "#123456").save(buffer, format="PNG")
    png = buffer.getvalue()
    with Image.open(io.BytesIO(png)) as image:
        image.load()
        original_pixels = image.tobytes()
    # Exact existing privacy-regression construction, applied to a real capture too.
    kind = b"raNd"
    payload = b"\xff" + base64.b64decode("AKIAIOSFODNN7EXAMPLE") + b"\xff\xff\xff"
    chunk = len(payload).to_bytes(4, "big") + kind + payload
    chunk += binascii.crc32(kind + payload).to_bytes(4, "big")
    png = png[:33] + chunk + png[33:]
    with Image.open(io.BytesIO(png)) as image:
        image.load()
        assert image.tobytes() == original_pixels
    raw = base64.b64encode(png).decode("ascii")
    assert "/AKIAIOSFODNN7EXAMPLE/" in raw
    return png, raw


def payload(raw):
    return {
        "screenshot_crop_b64": raw,
        "evidence_packet": {"screenshot_crop_b64": raw},
        "api_key": "PRIVATE_API",
        "file_path": r"C:\Users\private\PRIVATE_PATH.txt",
        "error": "Authorization: Bearer PRIVATE_BEARER",
        "html": '<img src="./photo.png?token=PRIVATE_QUERY" alt="Photo">'
        '<input type="password" value="PRIVATE_FORM">',
        "requires": "Authorization: Bearer PRIVATE_CATALOGUE",
    }


def check_public(loaded, png, raw):
    public = json.loads(public_report_data({"content": loaded})["content"])
    # The token occurs only in opaque binary; plaintext credentials remain private.
    assert public["screenshot_crop_b64"] == raw
    assert public["evidence_packet"]["screenshot_crop_b64"] == raw
    assert base64.b64decode(public["screenshot_crop_b64"], validate=True) == png
    assert public["api_key"] == "[redacted]"
    assert "PRIVATE_" not in json.dumps(public)
    assert 'src="./photo.png"' in public["html"]


def test_selected_evidence_json_keeps_opaque_png_and_redacts_text(tmp_path):
    png, raw = opaque_png()
    original = json.dumps(payload(raw))
    conn = init_db(tmp_path / "evidence.db")
    scan_id = repo.create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = repo.create_page(conn, scan_id, "https://example.test")
    # The real loader selects this explicitly bound disposable finding's evidence.
    check_id = repo.add_check_result(conn, page_id, "image-alt", "FAIL", detail="{}")
    finding_id = repo.add_finding(
        conn,
        "structured-binary",
        "Recorded evidence",
        check_result_id=check_id,
        rule_id="image-alt",
    )
    repo.add_evidence(
        conn, "check_detail", content=original, finding_id=finding_id, page_id=page_id
    )
    try:
        records, _ = builder._load_evidence(conn, finding_id, scan_id, str(tmp_path))
        content = next(
            item["content"] for item in records if item["evidence_type"] == "check_detail"
        )
        assert json.loads(content)["screenshot_crop_b64"] == raw
        check_public(content, png, raw)
        stored = conn.execute(
            "SELECT content FROM evidence WHERE evidence_type='check_detail'"
        ).fetchone()[0]
        assert stored == original
    finally:
        conn.close()


@pytest.mark.parametrize(
    "content,kind",
    (
        ("A normal observed condition with token=PRIVATE_TOKEN", "note"),
        ('<img src="./photo.png?token=PRIVATE_QUERY" alt="Photo">', "html_snippet"),
        ('{"broken": invalid token=PRIVATE_TOKEN', "note"),
    ),
)
def test_nonstructured_evidence_retains_existing_text_and_html_redaction(tmp_path, content, kind):
    conn = init_db(tmp_path / "fallback.db")
    scan_id = repo.create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = repo.create_page(conn, scan_id, "https://example.test")
    check_id = repo.add_check_result(conn, page_id, "image-alt", "FAIL", detail="{}")
    finding_id = repo.add_finding(
        conn, "fallback", "Recorded evidence", check_result_id=check_id, rule_id="image-alt"
    )
    repo.add_evidence(conn, kind, content=content, finding_id=finding_id, page_id=page_id)
    try:
        records, _ = builder._load_evidence(conn, finding_id, scan_id, str(tmp_path))
        loaded = next(item["content"] for item in records if item["evidence_type"] == kind)
        expected = (
            sanitize_html_snippet(content)
            if "snippet" in kind or "<" in content
            else sanitize_text(content)
        )
        assert loaded == expected
        assert "PRIVATE_" not in loaded
    finally:
        conn.close()


def test_review_detail_json_keeps_opaque_png_and_redacts_text(tmp_path):
    png, raw = opaque_png()
    original = json.dumps(payload(raw))
    conn = init_db(tmp_path / "review.db")
    scan_id = repo.create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = repo.create_page(conn, scan_id, "https://example.test")
    check_id = repo.add_check_result(
        conn, page_id, "images-of-text", "INCONCLUSIVE", detail=original, criterion="1.4.5"
    )
    try:
        reviews = builder._finding_data(conn, scan_id)[1]
        assert len(reviews) == 1
        content = reviews[0]["detail"]
        assert json.loads(content)["screenshot_crop_b64"] == raw
        check_public(content, png, raw)
        assert (
            conn.execute("SELECT detail FROM check_results WHERE id=?", (check_id,)).fetchone()[0]
            == original
        )
    finally:
        conn.close()


def word_png(word):
    stream = io.BytesIO()
    Image.new("RGB", (2, 2), "#123456").save(stream, format="PNG")
    original = stream.getvalue()
    kind = b"raNd"
    data = b"\xff" + base64.b64decode(word + "///") + b"\xff\xff\xff"
    chunk = len(data).to_bytes(4, "big") + kind + data
    chunk += binascii.crc32(kind + data).to_bytes(4, "big")
    png = original[:33] + chunk + original[33:]
    with Image.open(io.BytesIO(original)) as before, Image.open(io.BytesIO(png)) as after:
        before.load()
        after.load()
        assert before.tobytes() == after.tobytes()
    raw = base64.b64encode(png).decode("ascii")
    assert "/" + word + "/" in raw
    return png, raw


@pytest.mark.parametrize("word", ("compliant", "certified"))
@pytest.mark.parametrize("shape", ("data_uri", "structured_json"))
def test_row_conversion_keeps_word_like_opaque_png_and_cleans_visible_prose(word, shape):
    png, raw = word_png(word)
    if shape == "data_uri":
        encoded = "data:image/png;base64," + raw
        assert builder._safe_text(encoded) == encoded
    else:
        encoded = json.dumps({"screenshot_crop_b64": raw, word: 7, "description": word})
        result = json.loads(builder._safe_text(encoded))
        assert result["screenshot_crop_b64"] == raw
        assert base64.b64decode(result["screenshot_crop_b64"], validate=True) == png
        assert result[word] == 7
        assert result["description"] == builder._safe_text(word)
    row = builder._row_dict({"id": 7, "content": "data:image/png;base64," + raw})
    assert row["id"] == "7"
    assert row["content"] == "data:image/png;base64," + raw
    assert builder._safe_text("A " + word + " product") != "A " + word + " product"


@pytest.mark.parametrize("field", ("manual_checks", "impact", "requires"))
@pytest.mark.parametrize("container", ("list", "dict"))
def test_check_data_does_not_trust_catalogue_named_containers(field, container):
    values = [
        "Authorization: Bearer PRIVATE_TOKEN",
        r"C:\Users\PRIVATE_PATH\x.txt",
        {"api_key": "PRIVATE_KEY"},
    ]
    nested = values if container == "list" else {"nested": values}
    original = {field: nested}
    # Existing report default intentionally trusts catalogue content; check data does not.
    assert public_report_data(original) == original
    assert "PRIVATE_" not in json.dumps(privacy.public_check_data(original))
    assert json.loads(privacy.public_check_data(json.dumps(original))) == privacy.public_check_data(
        original
    )


@pytest.mark.parametrize("encoded", (False, True))
def test_check_data_keeps_url_counts_and_private_url_identity(encoded):
    first = "https://example.test/certified?token=PRIVATE_ONE#one"
    second = "https://example.test/certified?token=PRIVATE_TWO#two"
    payload = {"page_breakdown": {first: 2, second: 3}, "page_url": first}
    result = privacy.public_check_data(
        json.dumps(payload) if encoded else payload, text_transform=builder._safe_text
    )
    result = json.loads(result) if encoded else result
    assert sum(result["page_breakdown"].values()) == 5
    assert len(result["page_breakdown"]) == 2
    assert all("/certified" in key for key in result["page_breakdown"])
    assert result["page_url"] == "https://example.test/certified"
    assert "PRIVATE_" not in json.dumps(result)


def test_callback_runs_after_secret_path_png_and_nested_json_gates():
    _, raw = word_png("compliant")
    seen = []

    def clean(value, key):
        seen.append(value)
        assert raw not in value
        assert "PRIVATE_" not in value
        return builder._safe_text(value, key=key)

    payload = {
        "api_key": {"screenshot_crop_b64": raw},
        "file_path": {"screenshot_crop_b64": raw},
        "screenshot_crop_b64": raw,
        "nested_json": json.dumps({"screenshot_crop_b64": raw, "note": "compliant"}),
        "scalar_json": json.dumps("certified"),
        "error": "Authorization: Bearer PRIVATE_TOKEN",
    }
    result = privacy.public_check_data(payload, text_transform=clean)
    assert result["api_key"] == "[redacted]"
    assert result["file_path"] == "[local path omitted]"
    assert result["screenshot_crop_b64"] == raw
    assert json.loads(result["nested_json"])["screenshot_crop_b64"] == raw
    assert seen


@pytest.mark.parametrize("encoded", (False, True))
def test_check_data_and_row_conversion_preserve_exact_metadata_and_source(encoded):
    source = '<button id="certified" class="compliant">Open</button>'
    payload = {
        "selector": "#certified",
        "id": "certified",
        "public_id": "certified",
        "page_url": "https://example.test/certified?token=PRIVATE_QUERY",
        "before_code": source,
        "after_code": source,
        "html": source,
        "unknown_metadata": "certified",
        "description": "A compliant product",
        "api_key": "PRIVATE_KEY",
        "file_path": r"C:\Users\PRIVATE_PATH\file.txt",
    }
    result = privacy.public_check_data(
        json.dumps(payload) if encoded else payload, text_transform=builder._safe_text
    )
    result = json.loads(result) if encoded else result
    for key in (
        "selector",
        "id",
        "public_id",
        "before_code",
        "after_code",
        "html",
        "unknown_metadata",
    ):
        assert result[key] == payload[key]
    assert result["page_url"] == "https://example.test/certified"
    assert "PRIVATE_" not in json.dumps(result)
    assert "compliant" not in result["description"]
    row = builder._row_dict(payload)
    for key in (
        "selector",
        "id",
        "public_id",
        "before_code",
        "after_code",
        "html",
        "unknown_metadata",
    ):
        assert row[key] == payload[key]


@pytest.mark.parametrize("mode", ("direct", "inline_packet", "sibling"))
def test_ancestor_caption_metadata_comes_only_from_own_qualified_image(mode):
    _, raw = word_png("certified")
    inline = "data:image/png;base64," + raw
    capture = {
        "evidence_scope": "ancestor_context",
        "context_selector": "#certified-parent",
        "target_selector": "#certified",
        "capture_state": "hover",
    }
    evidence = {"evidence_type": "screenshot_crop", "content": inline}
    if mode == "direct":
        evidence["metadata"] = {"selector": "#certified", "capture": capture}
    own = {
        "selector": "#certified",
        "page_url": "https://example.test/certified",
        "detail": {"screenshot_capture": capture, "screenshot_crop_b64": raw},
        "evidence": [evidence],
    }
    if mode == "sibling":
        # Different bytes cannot inherit the packet's ancestor qualification.
        own["evidence"] = [{"evidence_type": "screenshot_crop", "content": "other bytes"}]
    guide = build_action_guide(
        {"rule_id": "link-name", "occurrences": [own]}, image_url=lambda record: record["content"]
    )
    image = guide["locations"][0]["images"][0]
    if mode == "sibling":
        assert "caption_context_selector" not in image
        assert "view_label" not in image
        assert "Ancestor context" not in image["caption"]
    else:
        assert image["caption_context_selector"] == "#certified-parent"
        assert image["view_label"] == "Ancestor context"
        assert "Ancestor context (#certified-parent)" in image["caption"]
        assert "annotation is not a measurement" in image["caption"]


@pytest.mark.parametrize("ancestor", (False, True))
def test_real_report_retains_exact_url_selector_source_and_own_image(tmp_path, ancestor):
    png, raw = word_png("certified")
    url = "https://example.test/certified"
    source = '<button id="certified" data-example="compliant"></button>'
    capture = (
        {
            "evidence_scope": "ancestor_context",
            "context_selector": "#certified-parent",
            "target_selector": "#certified",
            "capture_state": "hover",
        }
        if ancestor
        else {}
    )
    detail = {
        "selector": "#certified",
        "html": source,
        "screenshot_crop_b64": raw,
        "screenshot_capture": capture,
    }
    with init_db(tmp_path / "identity.db") as conn:
        scan = repo.create_scan(conn, [url], {"wcag_level": "AA"}, str(tmp_path))
        page = repo.create_page(conn, scan, url)
        check = repo.add_check_result(
            conn, page, "button-name", "FAIL", criterion="4.1.2", detail=json.dumps(detail)
        )
        finding = repo.add_finding(
            conn,
            "identity-source",
            "Button has no accessible name",
            check_result_id=check,
            rule_id="button-name",
            selector="#certified",
            wcag_criterion="4.1.2",
            dom_snippet=source,
            public_id="A11Y-IDENTITY",
            description="Recorded missing name.",
        )
        evidence_id = repo.add_evidence(
            conn,
            "screenshot_crop",
            finding_id=finding,
            page_id=page,
            content="data:image/png;base64," + raw,
            sha256=hashlib.sha256(png).hexdigest(),
        )
        record_finding_occurrences(
            conn,
            finding,
            check_result_id=check,
            selector="#certified",
            html=source,
            detail=detail,
            evidence_ids=[evidence_id],
        )
        conn.commit()
        data = builder._finding_data(conn, scan)
        assert data[0][0]["selector"] == "#certified"
        context = builder._report_context(
            conn, scan, data[0], data[1], likely_false_positives=data[2], manual_reviews=data[3]
        )
        rendered = builder._render_report_context(context)
        context["findings"][0]["expected_condition"] = (
            "Inspect '#certified' at 'https://example.test/certified'. The product is certified."
        )
        with pytest.raises(ValueError, match="prohibited compliance wording"):
            builder._render_report_context(context)
        stored = conn.execute(
            "SELECT selector,dom_snippet FROM findings WHERE id=?", (finding,)
        ).fetchone()
        assert tuple(stored) == ("#certified", source)
    assert "<code>#certified</code>" in rendered
    assert "<code>" + url + "</code>" in rendered
    assert 'href="' + url + '"' in rendered
    assert source in html.unescape(rendered)
    panels = re.findall(r'<section class="target-evidence".*?</section>', rendered, re.DOTALL)
    assert len(panels) == 1
    assert 'class="evidence-gallery"' in panels[0]
    assert '<img src="data:image/png;base64,' + raw + '"' in panels[0]
    assert "Screenshot unavailable" not in panels[0]
    if ancestor:
        assert "Ancestor context (<code>#certified-parent</code>)" in panels[0]
        assert "annotation is not a measurement" in panels[0]


@pytest.mark.parametrize(
    "body",
    (
        "<h1>compliant</h1>",
        "<p>certified</p>",
        "<ul><li>compliant</li></ul>",
        "<code>#certified</code><p>certified</p>",
        "<figure><figcaption>certified</figcaption></figure>",
    ),
)
def test_render_guard_rejects_actual_prose_even_beside_legitimate_code(monkeypatch, body):
    # Only template I/O is controlled; actual shared rendering and guard execute.
    environment = Environment(
        loader=DictLoader({"report_readable.html": body}),
        autoescape=select_autoescape(["html", "xml"]),
    )
    monkeypatch.setattr(builder, "_template_environment", lambda: environment)
    with pytest.raises(ValueError, match="prohibited compliance wording"):
        builder._render_report_context({"findings": [], "criterion_results": []})


def test_render_guard_allows_escaped_code_while_prose_stays_guarded(monkeypatch):
    source = '<button id="certified" class="compliant"></button>'
    template = "<p>Recorded source:</p><pre><code>{{ source }}</code></pre>"
    environment = Environment(
        loader=DictLoader({"report_readable.html": template}),
        autoescape=select_autoescape(["html", "xml"]),
    )
    monkeypatch.setattr(builder, "_template_environment", lambda: environment)
    rendered = builder._render_report_context(
        {"findings": [], "criterion_results": [], "source": source}
    )
    assert source in html.unescape(rendered)
