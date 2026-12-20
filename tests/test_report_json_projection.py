"""JSON references remove derived copies without changing canonical evidence."""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import io
import json
import sqlite3
from contextlib import contextmanager

import pytest
from api.routes import exports
from PIL import Image
from pypdf import PdfReader

from a11y_audit.checks._common import record_finding_occurrences
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.report import builder
from a11y_audit.report.diff import diff_scans
from a11y_audit.report.integrity import validate_metrics
from a11y_audit.report.json_projection import project_report_json
from a11y_audit.report.readable import readable_report_sections


@pytest.fixture
def model(tmp_path):
    image = Image.new("RGB", (32, 24), "white")
    for x in range(16):
        for y in range(24):
            image.putpixel((x, y), (20, 40, 80))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    png = buffer.getvalue()
    image_path = tmp_path / "own-target.png"
    image_path.write_bytes(png)
    url, selector = "https://public.example/own", "#own-target"
    source = '<button id="own-target"></button>'
    with init_db(tmp_path / "own.db") as conn:
        scan = repo.create_scan(conn, [url], {"wcag_level": "AA"}, str(tmp_path))
        page = repo.create_page(conn, scan, url)
        detail = {"selector": selector, "html": source}
        check = repo.add_check_result(
            conn,
            page,
            "button-name",
            "FAIL",
            criterion="4.1.2",
            detail=json.dumps(detail),
        )
        finding = repo.add_finding(
            conn,
            "json-projection-own",
            "Button has no accessible name",
            check_result_id=check,
            rule_id="button-name",
            selector=selector,
            wcag_criterion="4.1.2",
            dom_snippet=source,
            public_id="A11Y-projection-source",
            description="Recorded missing button name.",
        )
        evidence = repo.add_evidence(
            conn,
            "screenshot_crop",
            finding_id=finding,
            page_id=page,
            file_path=str(image_path),
            sha256=hashlib.sha256(png).hexdigest(),
        )
        record_finding_occurrences(
            conn,
            finding,
            check_result_id=check,
            selector=selector,
            html=source,
            detail=detail,
            evidence_ids=[evidence],
        )
        conn.commit()
        data = builder._finding_data(conn, scan)
        context = builder._report_context(
            conn,
            scan,
            data[0],
            data[1],
            likely_false_positives=data[2],
            manual_reviews=data[3],
        )
        context["scan"]["status"] = "completed"
        context["target_action_guides"] = readable_report_sections(
            context["criterion_results"],
            context["findings"],
        )["action_guides"]
        yield conn, scan, context, image, png, evidence


def _canonical(reference, document):
    fragment, collection, ordinal = reference["finding_ref"].split("/")
    assert fragment == "#" and collection in {"findings", "resolved_findings"}
    row = document[collection][int(ordinal)]
    assert reference["root_cause_id"] == row["root_cause_id"]
    assert reference.get("source_finding_ids") == row.get("source_finding_ids")
    return row


def test_alias_rich_export_is_smaller_and_keeps_real_metrics_diff_and_own_facts(model, tmp_path):
    _, _, context, _, _, _ = model
    own = context["findings"][0]
    own["projection_size_fixture"] = "Recorded own fact " + "x" * (64 * 1024)
    own["unicode_note"] = "Caf\u00e9 \U0001f642"
    own["private_note"] = "Authorization: Bearer PRIVATE_BEARER"
    before = json.dumps(context, default=str)
    projected = project_report_json(context)
    for key in (
        "findings",
        "resolved_findings",
        "target_action_guides",
        "pages",
        "crawl_ledger",
        "scan",
        "comparison_provenance",
        "report_metrics",
    ):
        if key in context:
            assert projected[key] is context[key]
    assert json.dumps(context, default=str) == before
    assert projected["json_export_schema"]["version"] == 2
    reference = next(row for row in projected["criterion_results"] if row["findings"])["findings"][
        0
    ]
    assert _canonical(reference, projected) is own
    assert reference["fix"]["specific"] == own["fix"]["specific"]
    assert reference["fix"]["done_when"] == own["fix"]["done_when"]
    assert "evidence" not in reference and "occurrences" not in reference
    validate_metrics(projected)
    full = builder._sanitize_secrets_in_obj(context)
    public = builder._sanitize_secrets_in_obj(projected)
    validate_metrics(public)
    for key in ("findings", "resolved_findings", "target_action_guides"):
        assert public.get(key) == full.get(key)
    encoded_full = json.dumps(full, indent=2, default=str).encode("utf-8")
    encoded_public = json.dumps(public, indent=2, default=str).encode("utf-8")
    aliases = [
        *(ref for row in projected["criterion_results"] for ref in row["findings"]),
        *(ref for group in projected["criterion_principles"]
          for row in group["criteria"] for ref in row["findings"]),
        *projected["in_scope_findings"],
        *projected["section_b_findings"],
        *(ref for group in projected["section_a_journeys"] for ref in group["findings"]),
    ]
    own_aliases = [ref for ref in aliases if ref.get("finding_ref") == "#/findings/0"]
    # Four recorded memberships lose the same 64KiB own payload, independent of catalogue overhead.
    assert len(own_aliases) == 4
    assert all(_canonical(ref, projected) is own for ref in own_aliases)
    assert len(encoded_public) < len(encoded_full)
    assert len(encoded_full) - len(encoded_public) >= len(own_aliases) * 64 * 1024
    assert b"PRIVATE_BEARER" not in encoded_public
    assert public["findings"][0]["unicode_note"] == "Caf\u00e9 \U0001f642"
    first, second = tmp_path / "full.json", tmp_path / "references.json"
    first.write_bytes(encoded_full)
    second.write_bytes(encoded_public)
    original = diff_scans(first, first)
    comparison = diff_scans(first, second)
    assert comparison["counts"] == original["counts"]
    for category in (
        "new",
        "unchanged",
        "changed",
        "removed_unverified",
        "fixed",
        "identity_unknown",
    ):
        assert comparison[category] == original[category]
    (tmp_path / "size-measurement.json").write_text(
        json.dumps(
            {
                "full_json_bytes": len(encoded_full),
                "projected_json_bytes": len(encoded_public),
                "scope": "controlled alias-rich graph; not a live-report size forecast",
            }
        ),
        encoding="utf-8",
    )


def test_refs_cover_related_criteria_resolved_and_scope_memberships_without_id_inference():
    own = {
        "root_cause_id": "root-own",
        "source_finding_ids": ["A11Y-own", "7"],
        "selector": "#own",
        "evidence": [{"id": 11, "content": "own bytes"}],
        "fix": {"specific": "Give the own control a name", "done_when": "Its name is exposed"},
    }
    resolved = {**own, "root_cause_id": "root-resolved", "source_finding_ids": ["A11Y-resolved"]}
    foreign = {**own, "selector": "#different-target", "evidence": [{"id": 99}]}
    criterion = {
        "findings": [own],
        "related_findings": [resolved, foreign],
        "root_cause_ids": ["root-own"],
    }
    context = {
        "findings": [own],
        "resolved_findings": [resolved],
        "criterion_results": [criterion],
        "criterion_principles": [{"criteria": [criterion]}],
        "in_scope_findings": [own],
        "out_of_scope_findings": [resolved],
        "section_a_journeys": [{"findings": [own], "references": [{"root_cause_id": "root-own"}]}],
        "section_b_findings": [resolved],
        "other_findings": [foreign],
        "excluded_test_findings": [own],
    }
    before = copy.deepcopy(context)
    result = project_report_json(context)
    assert result["criterion_results"][0]["root_cause_ids"] == ["root-own"]
    for row in (result["criterion_results"][0], result["criterion_principles"][0]["criteria"][0]):
        assert _canonical(row["findings"][0], result) is own
        assert _canonical(row["related_findings"][0], result) is resolved
        assert row["related_findings"][1] is foreign
        assert "finding_ref" not in row["related_findings"][1]
    for key, target in (
        ("in_scope_findings", own),
        ("out_of_scope_findings", resolved),
        ("section_b_findings", resolved),
        ("excluded_test_findings", own),
    ):
        assert _canonical(result[key][0], result) is target
    assert result["other_findings"][0] is foreign
    assert _canonical(result["section_a_journeys"][0]["findings"][0], result) is own
    assert context == before
    assert project_report_json(result) == result


def test_ambiguous_canonical_membership_is_retained_full_and_legacy_shape_stays_unversioned():
    row = {"root_cause_id": "ambiguous", "evidence": [{"id": 17}]}
    result = project_report_json({"findings": [row, row], "in_scope_findings": [row]})
    assert result["in_scope_findings"][0] is row and "finding_ref" not in row
    assert "json_export_schema" not in result
    basic = {"findings": [], "extra_payload": ["caf\u00e9", {"unchanged": True}]}
    assert json.dumps(project_report_json(basic)) == json.dumps(basic)


def test_real_metrics_still_rejects_missing_specific_fix_in_derived_reference(model):
    _, _, context, _, _, _ = model
    projected = project_report_json(context)
    criterion = next(row for row in projected["criterion_results"] if row["findings"])
    reference = criterion["findings"][0]
    assert reference["fix"] is not context["findings"][0]["fix"]
    reference["fix"]["specific"] = ""
    with pytest.raises(ValueError, match="Generic or missing fix"):
        validate_metrics(projected)
    assert context["findings"][0]["fix"]["specific"]


def test_native_builder_projects_json_after_identical_html_and_preserves_own_pdf_pixels(
    model,
    tmp_path,
    monkeypatch,
):
    conn, scan, context, image, png, evidence_id = model
    expected_html = builder._render_report_context(context)
    before = json.dumps(context, default=str)
    monkeypatch.setattr(builder, "_report_context", lambda *args, **kwargs: context)
    output = tmp_path / "native-report.pdf"
    rendered = builder.build_report(conn, scan, output)
    assert rendered == expected_html
    assert json.dumps(context, default=str) == before
    document = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
    assert document["json_export_schema"]["version"] == 2
    validate_metrics(document)
    memberships = [*document["section_b_findings"],
                   *(row for group in document["section_a_journeys"] for row in group["findings"])]
    matches = [row for row in memberships
               if row["root_cause_id"] == context["findings"][0]["root_cause_id"]]
    assert len(matches) == 1
    reference = matches[0]
    own = _canonical(reference, document)
    assert own["source_finding_ids"] == context["findings"][0]["source_finding_ids"]
    uri = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    assert any(
        str(row["id"]) == str(evidence_id) and row.get("data_uri") == uri for row in own["evidence"]
    )
    assert document["target_action_guides"] == builder._sanitize_secrets_in_obj(
        context["target_action_guides"]
    )
    assert any(
        entry.image.size == image.size
        and entry.image.convert("RGBA").tobytes() == image.convert("RGBA").tobytes()
        for page in PdfReader(output).pages
        for entry in page.images
    )


def test_real_api_producer_uses_same_projected_public_contract_after_db_closes(
    model,
    tmp_path,
    monkeypatch,
):
    _, _, context, _, _, _ = model
    closed = []

    @contextmanager
    def connection_factory():
        connection = sqlite3.connect(tmp_path / "route.db")
        closed.append(False)
        try:
            yield connection
        finally:
            connection.close()
            closed[-1] = True

    monkeypatch.setattr(exports, "cached_recalculate", lambda *args, **kwargs: context)
    router = exports.build_exports_router(connection_factory)
    endpoint = next(
        route.endpoint
        for route in router.routes
        if route.path == "/api/scans/{scan_id}/export/{fmt}"
    )
    response = endpoint(17, "json", compliance_profile=None, branding_profile_id=None)
    assert closed == [True]
    output = tmp_path / "api.json"
    observed = {}

    async def consume():
        with output.open("wb") as stream:

            async def send(message):
                assert closed == [True]
                if message["type"] == "http.response.start":
                    observed.update(status=message["status"], headers=dict(message["headers"]))
                else:
                    stream.write(message.get("body", b""))

            async def receive():
                raise AssertionError("No request iterator is required by this response")

            await response(
                {"type": "http", "method": "GET", "asgi": {"spec_version": "2.4"}}, receive, send
            )

    asyncio.run(consume())
    document = json.loads(output.read_text(encoding="utf-8"))
    expected = builder._sanitize_secrets_in_obj(project_report_json(context))
    assert document == expected and document["json_export_schema"]["version"] == 2
    assert document["findings"] == builder._sanitize_secrets_in_obj(context["findings"])
    assert observed["status"] == 200
    assert observed["headers"][b"content-type"] == b"application/json"
    assert (
        observed["headers"][b"content-disposition"] == b'attachment; filename="scan_17_report.json"'
    )
    validate_metrics(document)
