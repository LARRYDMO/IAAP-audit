"""Tests for element context fields, claim support validation, and color-alone re-triage."""

from a11y_audit.ai.triage import can_code_triage, retriage_color_alone_items
from a11y_audit.db.models import init_db
from a11y_audit.decision.quality_gate import validate_claim_support, validate_finding_quality
from a11y_audit.decision.severity_rubric import describe_actual_defect
from a11y_audit.evidence.packet import extract_element_context, finding_to_evidence_packet


def test_context_fields_extraction():
    """Context fields: in_nav, in_footer, in_text_block, parent link/button name, src filename."""
    # 1. Nav link
    nav_html = '<a href="/about-us"><p>About Us <i class="fas fa-chevron-right"></i></p></a>'
    ctx_nav = extract_element_context(nav_html, selector="#nav-who-we-are > a:nth-of-type(1)")
    assert ctx_nav["in_nav"] is True
    assert ctx_nav["in_footer"] is False
    assert ctx_nav["in_card"] is False
    assert ctx_nav["in_text_block"] is False
    assert "About Us" in ctx_nav["parent_link_button_name"]

    # 2. Footer link
    footer_html = '<a href="mailto:hello@neo.group">hello@neo.group</a>'
    ctx_footer = extract_element_context(footer_html, selector="footer a")
    assert ctx_footer["in_footer"] is True
    assert ctx_footer["in_text_block"] is False

    # 3. Card link
    card_html = '<a href="/people/tester" class="flip-container"><span>Tester</span></a>'
    ctx_card = extract_element_context(card_html, selector="a.flip-container")
    assert ctx_card["in_card"] is True
    assert ctx_card["in_text_block"] is False

    # 4. True inline text link
    text_html = '<a href="https://example.org/study">scientific research</a>'
    ctx_text = extract_element_context(
        text_html,
        selector="p > a",
        ancestor_chain=["a", "p", "article", "main", "body"],
    )
    assert ctx_text["in_text_block"] is True
    assert ctx_text["in_nav"] is False
    assert ctx_text["in_footer"] is False
    assert ctx_text["in_card"] is False

    # 5. src filename extraction
    img_html = '<img id="menu" src="/assets/navbar.svg" alt="">'
    ctx_img = extract_element_context(img_html, selector="#menu")
    assert ctx_img["src_filename"] == "navbar.svg"


def test_fail_finding_when_claim_is_unsupported():
    """Fail the finding if a claim is not supported by its HTML/ancestors."""
    # Case A: Claims "inline link in a text block", but element is actually in navigation
    bad_finding_nav = {
        "rule_id": "color-alone",
        "title": "Inline link indistinguishable from surrounding text",
        "description": "The inline link in a text block has no underline or border.",
        "selector": "#nav-who-we-are > a:nth-of-type(1)",
        "dom_snippet": '<a href="/about-us"><p>About Us</p></a>',
        "ancestor_chain": ["a", "div#nav-who-we-are", "nav", "header", "body"],
    }
    ok, reason = validate_claim_support(bad_finding_nav)
    assert ok is False
    assert "not supported" in reason.lower()

    passed, quality_reason = validate_finding_quality(bad_finding_nav)
    assert passed is False
    assert "not supported" in quality_reason.lower()

    # Case B: Supported claim "inline link in a text block" for genuine paragraph link
    good_finding_text = {
        "rule_id": "color-alone",
        "title": "Inline link lacking visual contrast",
        "description": "The inline link in a text block relies on color alone.",
        "selector": "p.intro > a",
        "dom_snippet": '<a href="https://example.org">read more</a>',
        "ancestor_chain": ["a", "p.intro", "article", "main", "body"],
    }
    ok_good, _ = validate_claim_support(good_finding_text)
    assert ok_good is True

    # Case C: Claims "brand home link" on an element with no logo and not pointing home
    bad_home_finding = {
        "rule_id": "alt-text-quality",
        "title": "Brand home link missing accessible name",
        "description": "The brand home link has empty alt text.",
        "selector": "button.calc-btn",
        "dom_snippet": (
            '<button class="calc-btn"><img src="/assets/calculator.png" alt=""></button>'
        ),
        "ancestor_chain": ["button.calc-btn", "form", "body"],
    }
    ok_home, reason_home = validate_claim_support(bad_home_finding)
    assert ok_home is False
    assert "brand home link" in reason_home.lower()


def test_severity_determination_and_barrier_description_built_from_data_only():
    """Severity Determination and Barrier Description must describe actual defect from data only."""
    # Color-alone inside text block
    desc_text = describe_actual_defect(
        "color-alone",
        selector="p > a",
        dom_snippet='<a href="/research">our latest study</a>',
        detail={"ancestor_chain": ["a", "p", "article"]},
    )
    assert "inside a text block" in desc_text

    # Color-alone in navigation: must NOT falsely claim "inside a text block"
    desc_nav = describe_actual_defect(
        "color-alone",
        selector="#nav-menu a",
        dom_snippet='<a href="/about-us"><p>About Us</p></a>',
        detail={"ancestor_chain": ["a", "nav#nav-menu", "header"]},
    )
    assert "inside a text block" not in desc_nav
    assert "navigation" in desc_nav


def test_skip_color_alone_for_nav_footer_card_in_triage():
    """Triage must skip color-alone for nav/footer/card links as likely false positives."""
    nav_packet = finding_to_evidence_packet(
        {
            "rule_id": "color-alone",
            "wcag_criterion": "1.4.1",
            "selector": "nav a",
            "dom_snippet": '<a href="/about-us">About Us</a>',
            "detail": {"ancestor_chain": ["a", "nav", "body"]},
        }
    )
    res = can_code_triage(nav_packet)
    assert res is not None
    assert res.verdict == "likely_false_positive"
    assert "navigation" in res.reason.lower() or "skipped" in res.reason.lower()


def test_retriage_color_alone_items_reporting(tmp_path):
    """Re-triage function processes color-alone items and returns accurate counts."""
    db_file = tmp_path / "test_retriage.db"
    conn = init_db(db_file)
    conn.execute("INSERT INTO scans (id, urls) VALUES (99, '[\"https://example.test\"]')")

    conn.execute("INSERT INTO pages (id, scan_id, url) VALUES (1, 99, 'https://example.test')")

    # Insert 3 nav items, 1 footer item, 1 card item
    items = [
        (
            '<a href="/about-us"><p>About Us</p></a>',
            "nav a",
            '{"observed_condition": "No underline"}',
        ),
        (
            '<a href="/contact-us"><p>Contact</p></a>',
            "header a",
            '{"observed_condition": "No underline"}',
        ),
        (
            '<a href="/careers"><p>Careers</p></a>',
            "nav a",
            '{"observed_condition": "No underline"}',
        ),
        (
            '<a href="mailto:info@example.test">info</a>',
            "footer a",
            '{"observed_condition": "No underline"}',
        ),
        (
            '<a href="/people/1" class="flip-container">card</a>',
            "div.card a",
            '{"observed_condition": "No underline"}',
        ),
    ]
    for i, (html, sel, det) in enumerate(items, 1):
        import json

        d = json.loads(det)
        d["html"] = html
        d["selector"] = sel
        conn.execute(
            """
            INSERT INTO check_results (id, page_id, rule_id, result, criterion, detail)
            VALUES (?, 1, 'color-alone', 'FAIL', '1.4.1', ?)
            """,
            (i, json.dumps(d)),
        )
        conn.execute(
            """
            INSERT INTO findings
                (id, check_result_id, rule_id, status, fingerprint, title, severity)
            VALUES (?, ?, 'color-alone', 'OPEN', ?, 'Color-alone link', 'HIGH')
            """,
            (i, i, f"color-alone-{i}"),
        )
    conn.execute(
        "INSERT INTO findings (id, check_result_id, rule_id, status, finding_status, "
        "fingerprint, title, severity) VALUES "
        "(6, 1, 'color-alone', 'CONFIRMED', 'CONFIRMED', 'confirmed', 'Confirmed link', 'HIGH')"
    )
    conn.execute(
        "INSERT INTO evidence (finding_id, evidence_type, content) VALUES (6, 'html', 'observed')"
    )
    conn.commit()

    summary = retriage_color_alone_items(conn, scan_id=99)
    assert summary["total_evaluated"] == 5
    assert summary["in_nav"] == 3
    assert summary["in_footer"] == 1
    assert summary["in_card"] == 1
    assert summary["in_text_block"] == 0
    assert summary["skipped_nav_footer_card"] == 5
    assert summary["confirmed_true_positives"] == 0
    assert summary["findings_updated"] == 5

    # Context hints remain advisory; recorded failures and quality are retained.
    finding = conn.execute(
        "SELECT status, finding_status, severity, quality_gate_passed, triage_verdict "
        "FROM findings WHERE id = 1"
    ).fetchone()
    assert finding["status"] == finding["finding_status"] == "OPEN"
    assert finding["severity"] == "HIGH"
    assert finding["quality_gate_passed"] == 1
    assert finding["triage_verdict"] == "likely_false_positive"
    assert conn.execute("SELECT COUNT(*) FROM finding_lifecycle_events").fetchone()[0] == 0
    confirmed = conn.execute("SELECT * FROM findings WHERE id = 6").fetchone()
    assert confirmed["status"] == confirmed["finding_status"] == "CONFIRMED"
    assert confirmed["severity"] == "HIGH"
    assert confirmed["triage_verdict"] is None
    assert conn.execute("SELECT COUNT(*) FROM evidence WHERE finding_id = 6").fetchone()[0] == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM check_results WHERE result = 'FAIL'"
    ).fetchone()[0] == 5

    conn.close()
