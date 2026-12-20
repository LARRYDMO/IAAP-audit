"""The printable report retains every recorded location, including capture gaps."""
import base64
import io
import json
import re

from PIL import Image

from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.report.builder import _finding_data, _render_report_context, _report_context


def test_all_target_images_and_missing_capture_print_beyond_eight(tmp_path):
    """Controlled presentation data exercises the old cap and own-image attribution."""
    with init_db(tmp_path / "controlled.db") as conn:
        scan = repo.create_scan(conn, ["https://public.example/"], {}, str(tmp_path))
        page = repo.create_page(conn, scan, "https://public.example/")
        check = repo.add_check_result(
            conn, page_id=page, rule_id="image-alt", criterion="1.1.1", result="FAIL",
            detail=json.dumps({"selector": "#target-1"}),
        )
        repo.add_finding(
            conn, check_result_id=check, fingerprint="controlled-alt", rule_id="image-alt",
            selector="#target-1", wcag_criterion="1.1.1",
            title="Controlled missing alternatives", description="Presentation contract only.",
        )
        findings, inconclusive, likely_fps, manual_reviews = _finding_data(conn, scan)
        context = _report_context(
            conn, scan, findings, inconclusive,
            likely_false_positives=likely_fps, manual_reviews=manual_reviews,
        )
    finding = context["findings"][0]
    occurrences = []
    for index in range(1, 13):
        selector = f"#target-{index}"
        png = io.BytesIO()
        Image.new("RGB", (40, 30), (index * 17, 40, 90)).save(png, format="PNG")
        data_uri = "data:image/png;base64," + base64.b64encode(png.getvalue()).decode()
        occurrences.append({
            "page_url": "https://public.example/", "selector": selector,
            "detail": {"html": f'<img id="target-{index}" src="controlled-{index}.png">'},
            "evidence": [{
                "evidence_type": "element_screenshot", "data_uri": data_uri,
                "metadata": {"selector": selector, "page_url": "https://public.example/"},
            }],
        })
    occurrences.append({
        "page_url": "https://public.example/", "selector": "#target-13",
        "detail": {"capture_failure_reason": "Controlled last target is not visible."},
        "evidence": [],
    })
    finding["occurrences"] = occurrences
    finding["occurrence_count"] = len(occurrences)
    rendered = _render_report_context(context)
    panels = re.findall(r'<section class="target-evidence".*?</section>', rendered, re.DOTALL)
    assert len(panels) == 13
    for index, panel in enumerate(panels[:12]):
        assert f"#target-{index + 1}" in panel
        assert occurrences[index]["evidence"][0]["data_uri"] in panel
        assert all(
            other["evidence"][0]["data_uri"] not in panel
            for other in occurrences[:12] if other is not occurrences[index]
        )
    assert "#target-13" in panels[-1]
    assert "Controlled last target is not visible." in panels[-1]
    assert "Screenshot unavailable" in panels[-1] and "<img " not in panels[-1]
