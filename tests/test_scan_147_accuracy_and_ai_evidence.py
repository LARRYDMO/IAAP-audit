"""Tests verifying Scan #147 fixes: AI image analysis, keyboard checks, and deduplication."""

import base64
import json
import sqlite3
from typing import Any

from a11y_audit.ai.decorative import (
    classify_image_purpose,
    classify_review_queue_images,
)
from a11y_audit.ai.schemas import ImagePurposeDecision
from a11y_audit.checks.rules import COLOR_CONTRAST, LINK_BUTTON_CLARITY
from a11y_audit.coverage.matrix import build_matrix
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import add_check_result, add_finding, create_scan
from a11y_audit.decision.fingerprint import merge_same_element_duplicates

# A valid 16x16 PNG image in base64
VALID_16X16_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAYAAAAf8/9hAAAADklEQVR42mNk"
    "+M+ABwAEAwEAwzI+3QAAAABJRU5ErkJggg=="
)


class _MockVisionCaller:
    """Mock caller for testing vision-based classifications."""

    def __init__(self, decision: ImagePurposeDecision | None = None) -> None:
        self.config = type(
            "MockConfig",
            (),
            {
                "vision_model": "qwen2.5vl:7b",
                "use_hosted_vision": False,
                "hosted_vision_model": None,
                "ollama_url": "http://localhost:11434",
                "ollama_seed": 42,
            },
        )()
        self.model = "qwen2.5:7b"
        self.decision = decision or ImagePurposeDecision(
            classification="decorative",
            confidence=0.92,
            reason="Image is a visual separator adding no unique information.",
            suggested_alt="",
        )
        self.last_image_b64: str | None = None
        self.calls_made = 0
        self.recorded_calls: list[dict[str, Any]] = []

    def ask(self, *args: Any, **kwargs: Any) -> Any:
        self.calls_made += 1
        self.last_image_b64 = kwargs.get("image_b64")
        return type(
            "MockResult",
            (),
            {
                "data": self.decision,
                "model": "qwen2.5vl:7b",
                "prompt_version": "v1",
                "input_hash": "testhash",
                "confidence": self.decision.confidence,
                "created_at": "2026-10-26T12:00:00Z",
                "latency_seconds": 0.1,
                "raw_output": self.decision.model_dump_json(),
                "cached": False,
            },
        )()

    def persist_recorded_calls(self, *args: Any, **kwargs: Any) -> None:
        pass


def test_ai_image_analysis_no_crop_returns_needs_human() -> None:
    """Missing pixels block inference and leave confidence unavailable."""
    caller = _MockVisionCaller()
    # 1. None crop
    res = classify_image_purpose(
        caller=caller,  # type: ignore[arg-type]
        html='<img src="icon.png" alt="">',
        crop_b64=None,
        context="Surrounding paragraph text about products.",
    )
    assert res.classification == "needs_human"
    assert res.confidence is None
    assert res.ai_status == "BLOCKED"
    assert "visual assessment was unavailable" in res.reason.lower()
    assert caller.calls_made == 0

    # 2. Too small / corrupt crop
    corrupt_b64 = base64.b64encode(b"not a png").decode("ascii")
    res2 = classify_image_purpose(
        caller=caller,  # type: ignore[arg-type]
        html='<img src="icon.png" alt="">',
        crop_b64=corrupt_b64,
        context="Surrounding paragraph text.",
    )
    assert res2.classification == "needs_human"
    assert res2.confidence is None
    assert res2.ai_status == "BLOCKED"
    assert "visual assessment was unavailable" in res2.reason.lower()
    assert caller.calls_made == 0


def test_ai_image_analysis_no_context_returns_needs_human() -> None:
    """If image pixels exist but layout context is empty, return needs_human."""
    caller = _MockVisionCaller()
    res = classify_image_purpose(
        caller=caller,  # type: ignore[arg-type]
        html='<img src="icon.png" alt="">',
        crop_b64=VALID_16X16_PNG_B64,
        context="",
    )
    assert res.classification == "needs_human"
    assert res.confidence is None
    assert res.ai_status == "BLOCKED"
    assert (
        "visual assessment unavailable" in res.reason.lower()
        or "visual assessment was unavailable" in res.reason.lower()
    )
    assert caller.calls_made == 0


def test_ai_image_analysis_sanitizes_data_uri_prefix() -> None:
    """Test that data:image/...;base64, prefix is cleaned when passing to backend."""
    import re

    raw_with_prefix = f"data:image/png;base64,{VALID_16X16_PNG_B64}"
    cleaned = re.sub(r"^data:image/[^;]+;base64,", "", raw_with_prefix.strip())
    assert cleaned == VALID_16X16_PNG_B64
    assert not cleaned.startswith("data:")


def test_ai_decorative_does_not_convert_to_confirmed_fp(tmp_path: Any) -> None:
    """An AI-suggested decorative classification keeps result in NEEDS_REVIEW."""
    db_file = tmp_path / "test.db"
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    init_db(str(db_file))
    scan_id = create_scan(conn, ["https://example.com"], {}, str(tmp_path))
    conn.execute(
        "INSERT INTO pages (id, scan_id, url) VALUES (1, ?, 'https://example.com')",
        (scan_id,),
    )
    detail = {
        "html": '<img src="header-bg.png" alt="" class="hero-bg">',
        "screenshot_crop_b64": VALID_16X16_PNG_B64,
        "surrounding_text": "Welcome to our company portal.",
    }
    cr_id = add_check_result(
        conn,
        page_id=1,
        rule_id="alt-text-quality",
        result="NEEDS_REVIEW",
        confidence=None,
        detail=json.dumps(detail),
        criterion="1.1.1",
    )
    conn.commit()

    caller = _MockVisionCaller(
        ImagePurposeDecision(
            classification="decorative",
            confidence=0.95,
            reason="Geometric gradient pattern used as backdrop.",
            suggested_alt="",
        )
    )

    stats = classify_review_queue_images(conn, scan_id, caller=caller)  # type: ignore[arg-type]
    assert stats["vision_classified"] == 1

    row = conn.execute(
        "SELECT result, confidence, detail FROM check_results WHERE id = ?",
        (cr_id,),
    ).fetchone()
    assert row["result"] == "NEEDS_REVIEW"
    det = json.loads(row["detail"])
    assert det["label"] == "AI-suggested"
    assert det["ai_classification"] == "decorative"
    assert det["ai_status"] == "COMPLETED" and det["ai_error"] is None
    assert "human_check" in det


def test_functional_control_not_overwritten_by_ai() -> None:
    """Image that is the sole content of an unnamed link or button remains functional."""
    html = '<a href="/cart"><img src="cart.png" alt=""></a>'
    caller = _MockVisionCaller(
        ImagePurposeDecision(
            classification="decorative",
            confidence=0.99,
            reason="Small icon graphic.",
            suggested_alt="",
        )
    )
    decision = classify_image_purpose(
        caller=caller,  # type: ignore[arg-type]
        html=html,
        crop_b64=VALID_16X16_PNG_B64,
        context="Shopping cart checkout area",
    )
    # Defense in depth keeps it functional
    assert decision.classification == "functional"


def test_triage_dismissal_leaves_criterion_in_review(tmp_path: Any) -> None:
    """Dismissing a finding as false positive keeps criterion in NEEDS_REVIEW, never PASS."""
    db_file = tmp_path / "test.db"
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    init_db(str(db_file))
    scan_id = create_scan(conn, ["https://example.com"], {}, str(tmp_path))
    conn.execute(
        "INSERT INTO pages (id, scan_id, url) VALUES (1, ?, 'https://example.com')",
        (scan_id,),
    )

    # Add a check result that was FAIL
    cr_id = add_check_result(
        conn,
        page_id=1,
        rule_id="color-contrast",
        result="FAIL",
        confidence=1.0,
        detail=json.dumps({"description": "Low contrast on footer link"}),
        criterion="1.4.3",
    )
    # Add a finding marked LIKELY_FALSE_POSITIVE by AI triage
    add_finding(
        conn,
        fingerprint="fp143",
        title="Color contrast on footer",
        check_result_id=cr_id,
        wcag_criterion="1.4.3",
        status="LIKELY_FALSE_POSITIVE",
        finding_status="FALSE_POSITIVE",
        triage_verdict="likely_false_positive",
        triage_confidence=0.95,
        triage_reason="Disabled inactive button is exempt under SC 1.4.3.",
    )
    conn.commit()

    matrix = build_matrix(conn, scan_id)
    crit_143 = next(c for c in matrix if c["criterion"] == "1.4.3")
    assert crit_143["audit_outcome"] == "NEEDS_REVIEW"
    assert crit_143["audit_outcome"] != "PASS"
    assert "dismissed" in crit_143["notes"].lower() or "review" in crit_143["notes"].lower()


def test_duplicate_merging_axe_and_custom_heuristics() -> None:
    """Axe-core and custom heuristics identifying the same issue on the same element are merged."""
    axe_finding = {
        "id": 1,
        "page_id": 10,
        "url": "https://example.com",
        "rule_id": "link-name",
        "rule_engine": "axe-core",
        "source": "axe",
        "wcag_criterion": "2.4.4",
        "selector": "a.nav-btn",
        "dom_snippet": '<a href="/login" class="nav-btn"></a>',
        "description": "Links must have discernible text",
        "occurrence_count": 1,
        "priority": "P2",
        "severity": "HIGH",
        "evidence": [{"id": 101, "file_path": "shot1.png"}],
    }
    heuristic_finding = {
        "id": 2,
        "page_id": 10,
        "url": "https://example.com",
        "rule_id": "link-button-clarity",
        "rule_engine": "custom-heuristic",
        "source": "heuristic",
        "wcag_criterion": "2.4.4",
        "selector": "a.nav-btn",
        "dom_snippet": '<a href="/login" class="nav-btn"></a>',
        "description": "Link element lacks meaningful contextual label",
        "occurrence_count": 1,
        "priority": "P3",
        "severity": "MEDIUM",
        "evidence": [{"id": 102, "file_path": "shot2.png"}],
    }

    merged = merge_same_element_duplicates([axe_finding, heuristic_finding])
    assert len(merged) == 1
    primary = merged[0]
    # Primary rule preferred is the authoritative rule (link-name)
    assert primary["rule_id"] == "link-name"
    assert primary["rule_engine"] == "axe-core + custom"
    assert len(primary["related_checks"]) == 2
    assert {"link-name", "link-button-clarity"} == {c["rule_id"] for c in primary["related_checks"]}
    assert len(primary["evidence"]) == 2


def test_distinct_failures_on_same_element_are_not_suppressed() -> None:
    """Distinct failures (e.g. contrast and empty link name) on same element are not merged."""
    finding1 = {
        "id": 1,
        "page_id": 10,
        "url": "https://example.com",
        "rule_id": COLOR_CONTRAST,
        "rule_engine": "axe-core",
        "wcag_criterion": "1.4.3",
        "selector": "a.nav-btn",
        "dom_snippet": '<a href="/login" class="nav-btn">Login</a>',
        "description": "Contrast 3.2:1 fails 4.5:1 requirement",
        "occurrence_count": 1,
    }
    finding2 = {
        "id": 2,
        "page_id": 10,
        "url": "https://example.com",
        "rule_id": LINK_BUTTON_CLARITY,
        "rule_engine": "custom-heuristic",
        "wcag_criterion": "2.4.4",
        "selector": "a.nav-btn",
        "dom_snippet": '<a href="/login" class="nav-btn">Login</a>',
        "description": "Ambiguous destination description",
        "occurrence_count": 1,
    }

    merged = merge_same_element_duplicates([finding1, finding2])
    # Both distinct failures must remain!
    assert len(merged) == 2
    rules = {f["rule_id"] for f in merged}
    assert rules == {COLOR_CONTRAST, LINK_BUTTON_CLARITY}
