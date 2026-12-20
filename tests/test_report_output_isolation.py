"""Re-export sidecars follow the PDF while recorded screenshot lookup stays intact."""

from __future__ import annotations

import base64
import hashlib
import io
import json
from pathlib import Path
from typing import Any, TextIO

import pytest
from PIL import Image
from pypdf import PdfReader

from a11y_audit.checks._common import record_finding_occurrences
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.report import builder
from a11y_audit.server.review_repo import list_review_queue, recalculate_scan_outcomes


def test_native_reexport_preserves_original_sidecars_and_qualified_fallback_image(tmp_path):
    original = tmp_path / "recorded-scan"
    original.mkdir()
    destination = tmp_path / "independent-export"
    png_buffer = io.BytesIO()
    image = Image.new("RGB", (32, 24), "#ffffff")
    for x in range(16):
        for y in range(24):
            image.putpixel((x, y), (20, 40, 80))
    image.save(png_buffer, format="PNG")
    png = png_buffer.getvalue()
    image_path = original / "own-target.png"
    image_path.write_bytes(png)
    image_digest = hashlib.sha256(png).hexdigest()
    image_uri = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    url = "https://example.test/target"
    selector = "#unnamed-button"
    source = '<button id="unnamed-button"></button>'
    with init_db(tmp_path / "isolated.db") as conn:
        scan = repo.create_scan(conn, [url], {"wcag_level": "AA"}, str(original))
        page = repo.create_page(conn, scan, url)
        detail = {"selector": selector, "html": source}
        check = repo.add_check_result(
            conn, page, "button-name", "FAIL", criterion="4.1.2", detail=json.dumps(detail)
        )
        finding = repo.add_finding(
            conn,
            "isolated-report-target",
            "Button has no accessible name",
            check_result_id=check,
            rule_id="button-name",
            selector=selector,
            wcag_criterion="4.1.2",
            dom_snippet=source,
            public_id="A11Y-ISOLATED",
            description="Recorded missing button name.",
        )
        # The stored primary path is deliberately missing. Only the recorded
        # scan directory's existing fallback can resolve this exact own image.
        evidence_id = repo.add_evidence(
            conn,
            "screenshot_crop",
            finding_id=finding,
            page_id=page,
            file_path=str(tmp_path / "missing-primary-path" / image_path.name),
            sha256=image_digest,
        )
        record_finding_occurrences(
            conn,
            finding,
            check_result_id=check,
            selector=selector,
            html=source,
            detail=detail,
            evidence_ids=[evidence_id],
        )
        conn.commit()
        prior_files = {
            original / f"url_inventory_{scan}.json": b'{"retained":"original inventory"}',
            original / f"findings_appendix_{scan}.json": b'{"retained":"original appendix"}',
        }
        for path, content in prior_files.items():
            path.write_bytes(content)
        before_files = {path: path.read_bytes() for path in original.iterdir()}
        finding_data = builder._finding_data(conn, scan)
        own_evidence = finding_data[0][0]["evidence"]
        assert any(
            str(row["id"]) == str(evidence_id) and row.get("data_uri") == image_uri
            for row in own_evidence
        )
        output_pdf = destination / "report.pdf"
        rendered = builder.build_report(conn, scan, output_pdf)
        stored_output = conn.execute("SELECT output_dir FROM scans WHERE id=?", (scan,)).fetchone()[
            0
        ]
        assert stored_output == str(original)
        assert {path: path.read_bytes() for path in original.iterdir()} == before_files
        assert image_path.read_bytes() == png
        assert hashlib.sha256(image_path.read_bytes()).hexdigest() == image_digest
        for name in (f"url_inventory_{scan}.json", f"findings_appendix_{scan}.json"):
            sidecar = destination / name
            assert sidecar.is_file()
            assert json.loads(sidecar.read_text(encoding="utf-8"))
        reader = PdfReader(output_pdf)
        assert len(reader.pages) > 0
        assert any(
            entry.image.size == image.size
            and entry.image.convert("RGBA").tobytes() == image.convert("RGBA").tobytes()
            for pdf_page in reader.pages
            for entry in pdf_page.images
        )
        for suffix in (".html", ".json", ".jira.csv"):
            artifact = output_pdf.with_suffix(suffix)
            assert artifact.is_file() and artifact.stat().st_size > 0
        assert f'<img src="{image_uri}"' in rendered
        context = json.loads(output_pdf.with_suffix(".json").read_text(encoding="utf-8"))
        bound = [
            row
            for row in context["findings"]
            if "A11Y-ISOLATED" in {str(member) for member in row.get("source_finding_ids", [])}
            and any(
                str(occ.get("check_result_id")) == str(check)
                and str(occ.get("page_id")) == str(page)
                and occ.get("selector") == selector
                for occ in row.get("occurrences", [])
            )
        ]
        assert len(bound) == 1
        exported = bound[0]
        assert exported["selector"] == selector
        assert any(
            str(row["id"]) == str(evidence_id) and row.get("data_uri") == image_uri
            for row in exported["evidence"]
        )
        assert Path(context["url_inventory_path"]).name == f"url_inventory_{scan}.json"
        assert Path(context["findings_appendix_path"]).name == f"findings_appendix_{scan}.json"


def test_context_without_artifact_destination_retains_existing_sidecar_contract(tmp_path):
    original = tmp_path / "original-output"
    with init_db(tmp_path / "context.db") as conn:
        scan = repo.create_scan(conn, ["https://example.test/"], {}, str(original))
        repo.create_page(conn, scan, "https://example.test/")
        context = builder._report_context(conn, scan, [], [])
        assert context["scan"]["output_dir"] == str(original)
        assert (original / f"url_inventory_{scan}.json").is_file()
        assert (original / f"findings_appendix_{scan}.json").is_file()


@pytest.mark.parametrize("existing", [False, True])
def test_review_and_readable_preview_do_not_publish_sidecars(
    tmp_path: Path, existing: bool,
) -> None:
    original = tmp_path / "recorded-output"
    with init_db(tmp_path / "review.db") as conn:
        scan = repo.create_scan(conn, ["https://example.test/"], {}, str(original))
        repo.create_page(conn, scan, "https://example.test/")
        if existing:
            original.mkdir()
            for kind in ("url_inventory", "findings_appendix"):
                (original / f"{kind}_{scan}.json").write_bytes(b'{"keep":"closed run"}')

        def snapshots() -> dict[str, bytes]:
            return {path.name: path.read_bytes() for path in original.glob("*")}

        before = snapshots()
        queue = list_review_queue(conn, scan)
        assert queue["scan_id"] == scan
        assert original.exists() == existing and snapshots() == before
        ctx = recalculate_scan_outcomes(conn, scan)
        assert ctx["url_inventory_path"] is ctx["findings_appendix_path"] is None
        assert ctx["scan"]["output_dir"] == str(original)
        assert original.exists() == existing and snapshots() == before
        assert "<html" in builder.render_report_html(conn, scan)
        assert original.exists() == existing and snapshots() == before


def test_interrupted_sidecar_stream_keeps_closed_run_and_cleans_temp_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = tmp_path / "recorded-output"
    original.mkdir()
    with init_db(tmp_path / "interruption.db") as conn:
        scan = repo.create_scan(conn, ["https://example.test/"], {}, str(original))
        repo.create_page(conn, scan, "https://example.test/")
        files = {
            original / f"url_inventory_{scan}.json": b'["https://prior.example/"]',
            original / f"findings_appendix_{scan}.json": b'[{"id":"prior"}]',
        }
        for path, contents in files.items():
            path.write_bytes(contents)
        attempts: list[Path] = []

        def interrupted_dump(data: Any, stream: TextIO, **kwargs: Any) -> None:
            temporary = Path(stream.name)
            assert temporary.parent == original and temporary not in files
            attempts.append(temporary)
            stream.write('[{"partial":')
            raise OSError("interrupted stream")

        monkeypatch.setattr(builder.json, "dump", interrupted_dump)
        ctx = builder._report_context(conn, scan, [], [])
        assert len(attempts) == 2
        assert ctx["url_inventory_path"] is ctx["findings_appendix_path"] is None
        assert {path: path.read_bytes() for path in original.iterdir()} == files
