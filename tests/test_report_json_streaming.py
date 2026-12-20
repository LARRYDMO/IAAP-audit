"""Canonical JSON bytes and validation survive without whole-output memory copies."""

from __future__ import annotations

import json
import os
import tracemalloc
from decimal import Decimal

import pytest

from a11y_audit.report import builder
from a11y_audit.report.integrity import validate_metrics


def context():
    return {
        "scan": {"status": "completed"},
        "findings": [],
        "report_metrics": {
            "screenshots": {
                "attempted": 0,
                "captured": 0,
                "failed_attempts": 0,
                "record_count": 0,
                "not_attempted": 0,
            },
            "image_pixels": {"total": 0, "pixels_captured": 0, "no_pixels_captured": 0},
            "root_causes": 0,
            "priority": {},
            "severity": {},
            "documents": {"total": 0, "fetched": 0, "failed_fetch": 0},
        },
        "summary": {"finding_count": 0},
        "section_a_journeys": [],
        "section_b_findings": [],
    }


def isolate_export(monkeypatch, value):
    # These seams exclude unrelated database/browser work. Actual build_report
    # JSON serialization, privacy boundary, validation and filesystem writes run.
    monkeypatch.setattr(builder, "_finding_data", lambda *_: ([], [], [], []))
    monkeypatch.setattr(builder, "_report_context", lambda *args, **kwargs: value)
    monkeypatch.setattr(
        builder, "_render_report_context", lambda *_: "<html><body>Report</body></html>"
    )
    monkeypatch.setattr(
        builder, "export_pdf", lambda html, path: path.write_bytes(b"%PDF-unit-json-seam")
    )


def assert_exact_legacy_json(value, path):
    clean = builder._sanitize_secrets_in_obj(value)
    legacy = json.dumps(clean, indent=2, default=str)
    assert path.read_bytes() == legacy.replace("\n", os.linesep).encode("utf-8")
    assert json.loads(path.read_text(encoding="utf-8")) == json.loads(legacy)


@pytest.mark.parametrize(
    ("recorded", "finalizing", "expected"),
    [
        ("pending", False, "pending"),
        ("running", False, "running"),
        ("failed", False, "failed"),
        ("completed", False, "completed"),
        ("pending", True, "completed"),
        ("running", True, "completed"),
        ("failed", True, "failed"),
    ],
)
def test_reexport_cannot_claim_scan_completion(
    tmp_path, monkeypatch, recorded: str, finalizing: bool, expected: str
) -> None:
    value = context()
    value["scan"]["status"] = recorded
    isolate_export(monkeypatch, value)
    output = tmp_path / "state.pdf"
    builder.build_report(None, 1, output, finalizing_scan=finalizing)
    document = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
    assert document["scan"]["status"] == expected


def test_saved_scan_warning_only_for_unfinished_scans(tmp_path) -> None:
    from a11y_audit.db import repo
    from a11y_audit.db.models import init_db

    with init_db(tmp_path / "export.db") as conn:
        url = "https://example.test/"
        scan = repo.create_scan(conn, [url], {}, str(tmp_path))
        repo.create_page(conn, scan, url)
        warning = "Saved evidence from an unfinished scan"
        assert warning in builder.render_report_html(conn, scan)
        conn.execute("UPDATE scans SET status='completed' WHERE id=?", (scan,))
        assert warning not in builder.render_report_html(conn, scan)


def test_large_shared_payload_export_has_bounded_working_memory(tmp_path, monkeypatch):
    value = context()
    # An already-public opaque data-image string exercises serialization only;
    # this test makes no PNG, screenshot or capture qualification claim.
    shared = "data:image/png;base64," + "A" * (96 * 1024)
    value["extra_payload"] = [
        {"ordinal": index, "same_immutable_payload": shared} for index in range(256)
    ]
    isolate_export(monkeypatch, value)
    output = tmp_path / "report.pdf"
    tracemalloc.start()
    try:
        builder.build_report(None, 1, output)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    json_path = output.with_suffix(".json")
    measurement = {
        "traced_peak_bytes": peak,
        "exported_json_bytes": json_path.stat().st_size,
        "working_memory_limit_bytes": 16 * 1024 * 1024,
        "case_scope": "JSON export boundary, not native PDF or whole-report memory",
    }
    (tmp_path / "measurement.json").write_text(json.dumps(measurement), encoding="utf-8")
    assert json_path.stat().st_size > 24 * 1024 * 1024
    assert peak < 16 * 1024 * 1024
    assert_exact_legacy_json(value, json_path)


def test_export_preserves_legacy_json_all_fields_and_default_conversions(tmp_path, monkeypatch):
    value = context()
    value["extra_payload"] = {
        "unicode": "café ✓",
        "tuple": (1, "two", None),
        "decimal": Decimal("1.2500"),
        "nested": [{"flag": False}],
    }
    isolate_export(monkeypatch, value)
    output = tmp_path / "report.pdf"
    builder.build_report(None, 1, output)
    assert_exact_legacy_json(value, output.with_suffix(".json"))


@pytest.mark.parametrize("broken", ("screenshots", "image_pixels", "root_causes", "documents"))
def test_invalid_metric_values_are_rejected_before_and_after_json_roundtrip(
    tmp_path,
    monkeypatch,
    broken,
):
    value = context()
    if broken == "screenshots":
        value["report_metrics"][broken]["attempted"] = 1
    elif broken == "root_causes":
        value["report_metrics"][broken] = 1
    else:
        value["report_metrics"][broken]["total"] = 1
    clean = builder._sanitize_secrets_in_obj(value)
    roundtripped = json.loads(json.dumps(clean, indent=2, default=str))
    with pytest.raises(ValueError) as direct:
        validate_metrics(clean)
    with pytest.raises(ValueError) as parsed:
        validate_metrics(roundtripped)
    assert str(direct.value) == str(parsed.value)
    isolate_export(monkeypatch, value)
    with pytest.raises(ValueError) as exported:
        builder.build_report(None, 1, tmp_path / "invalid.pdf")
    assert str(exported.value) == str(direct.value)
