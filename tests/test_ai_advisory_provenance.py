"""Real queue/report provenance separates deterministic classifications from AI."""

import json
from copy import deepcopy

import pytest

from a11y_audit.ai.decorative import classify_review_queue_images
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.report import builder
from a11y_audit.report.occurrences import review_occurrence


def queue(tmp_path, detail):
    connection = init_db(tmp_path / "own.db")
    scan = repo.create_scan(connection, ["https://public.example/"], {}, str(tmp_path))
    page = repo.create_page(connection, scan, "https://public.example/")
    check = repo.add_check_result(
        connection,
        page,
        "alt-text-quality",
        "NEEDS_REVIEW",
        criterion="1.1.1",
        detail=json.dumps(detail),
    )
    return connection, scan, check


@pytest.mark.parametrize("classification", ("functional", "decorative"))
def test_deterministic_writer_records_no_ai_attempt_and_preserves_decision(
    tmp_path,
    classification,
):
    markup = (
        '<button><img src="menu.png" alt=""></button>'
        if classification == "functional"
        else '<img src="spacer.png" alt="" role="presentation">'
    )
    connection, scan, check = queue(tmp_path, {"html": markup})
    try:
        classify_review_queue_images(connection, scan, caller=None)
        row = connection.execute(
            "SELECT result,detail FROM check_results WHERE id=?", (check,)
        ).fetchone()
        detail = json.loads(row["detail"])
        assert detail["ai_status"] == "NOT_ATTEMPTED"
        assert detail["ai_classification"] == classification
        assert detail["source"] == detail["label"] == "code-rule"
        assert detail["is_ai_draft"] is False
        assert detail["ai_reason"]
        assert row["result"] == "NEEDS_REVIEW"
        assert connection.execute("SELECT count(*) FROM ai_runs").fetchone()[0] == 0
    finally:
        connection.close()


def test_historical_code_rule_is_not_an_ai_advisory_in_real_report(tmp_path):
    recorded = {
        "html": '<img src="spacer.png" role="presentation" alt="">',
        "source": "code-rule",
        "label": "code-rule",
        "is_ai_draft": False,
        "ai_classification": "decorative",
        "ai_reason": "Explicit presentation role.",
    }
    connection, scan, check = queue(tmp_path, recorded)
    try:
        before = connection.execute(
            "SELECT detail FROM check_results WHERE id=?", (check,)
        ).fetchone()[0]
        findings, review, false_positives, manual = builder._finding_data(connection, scan)
        context = builder._report_context(
            connection, scan, findings, review, false_positives, manual
        )
        assert context["report_metrics"]["advisories"] == 0
        assert context["displayed_ai_advisories"] == []
        occurrence = context["manual_review_queue"][0]["occurrences"][0]
        assert occurrence["ai_status"] == "NOT_ATTEMPTED"
        assert occurrence["ai_classification"] == "decorative"
        assert occurrence["ai_reason"] == recorded["ai_reason"]
        assert occurrence["evidence"]["source"] == "code-rule"
        html = builder._render_report_context(context)
        assert "AI-suggested: decorative" not in html
        assert "AI advisories:</strong> 0 displayed" in html
        assert (
            connection.execute("SELECT detail FROM check_results WHERE id=?", (check,)).fetchone()[
                0
            ]
            == before
        )
        assert connection.execute("SELECT count(*) FROM ai_runs").fetchone()[0] == 0
    finally:
        connection.close()


def test_actual_ai_and_unattributed_legacy_statuses_are_not_reclassified():
    for provenance in (
        {"source": "ai-vision", "ai_status": "COMPLETED", "model_name": "test-model"},
        {},
    ):
        detail = {"ai_classification": "informative", "ai_reason": "Recorded reason.", **provenance}
        item = {"id": 5, "url": "https://public.example/", "raw_detail": detail}
        before = deepcopy(item)
        occurrence = review_occurrence(item)
        assert occurrence["ai_status"] == provenance.get("ai_status")
        assert occurrence["ai_classification"] == "informative"
        assert occurrence["ai_reason"] == "Recorded reason."
        assert item == before
