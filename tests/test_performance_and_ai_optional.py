"""Tests for AI optionality, deterministic semantic checks, and performance tracking."""

from unittest.mock import MagicMock, patch

import pytest

from a11y_audit.checks.semantic import (
    _contrast_ratio,
    _parse_rgb,
    check_alt_text_quality,
    check_color_alone,
    check_form_error_helpfulness,
    check_heading_label_quality,
    check_images_of_text,
    check_label_in_name,
    check_link_button_clarity,
    check_page_language,
    validate_bcp47,
)
from a11y_audit.config import load_config
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import add_check_result, create_page, create_scan
from a11y_audit.scan import ScanTimings, _page_requires_page_artifacts, run_scan


def test_config_ai_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure AI analysis is disabled by default and handles env vars case-insensitively."""
    monkeypatch.delenv("AI_ANALYSIS_ENABLED", raising=False)
    cfg = load_config()
    assert cfg.ai_analysis_enabled is False

    monkeypatch.setenv("AI_ANALYSIS_ENABLED", "TRUE")
    assert load_config().ai_analysis_enabled is True

    monkeypatch.setenv("AI_ANALYSIS_ENABLED", "1")
    assert load_config().ai_analysis_enabled is True

    monkeypatch.setenv("AI_ANALYSIS_ENABLED", "false")
    assert load_config().ai_analysis_enabled is False

    monkeypatch.setenv("AI_ANALYSIS_ENABLED", "0")
    assert load_config().ai_analysis_enabled is False


def test_validate_bcp47_standard_and_complex_tags() -> None:
    """Test comprehensive BCP 47 (RFC 5646) language tag validator."""
    valid_tags = [
        "en",
        "en-US",
        "es-419",
        "zh-Hant",
        "zh-Hans-CN",
        "sr-Latn-RS",
        "sl-rozaj-biske",
        "de-CH-1996",
        "en-u-ca-gregory",
        "x-private",
        "x-custom-subtag",
    ]
    for tag in valid_tags:
        is_valid, msg = validate_bcp47(tag)
        assert is_valid is True, f"Expected '{tag}' to be valid, got: {msg}"

    invalid_tags = [
        "",
        "   ",
        "123",
        "en_US",  # underscores forbidden in BCP 47
        "en--US",
        "-en",
        "en-",
        "e",  # single character primary language is invalid
        "english",  # 7 letters not a valid language subtag
        "en-u",  # extension singleton without subtag
    ]
    for tag in invalid_tags:
        is_valid, _ = validate_bcp47(tag)
        assert is_valid is False, f"Expected '{tag}' to be invalid"


def test_color_contrast_math() -> None:
    """Test relative luminance and contrast ratio calculations."""
    black = _parse_rgb("rgb(0, 0, 0)")
    white = _parse_rgb("rgb(255, 255, 255)")
    assert black is not None and white is not None
    assert round(_contrast_ratio(black, white), 1) == 21.0

    hex_black = _parse_rgb("#000000")
    hex_white = _parse_rgb("#ffffff")
    assert hex_black is not None and hex_white is not None
    assert round(_contrast_ratio(hex_black, hex_white), 1) == 21.0


def test_scan_timings_summary() -> None:
    """Test timing instrumentation record and dictionary formatting."""
    timings = ScanTimings()
    timings.crawl_seconds = 1.2
    timings.browser_init_seconds = 0.8
    timings.axe_core_seconds = 2.5
    timings.custom_heuristics_seconds = 1.1
    timings.ai_init_seconds = 0.0
    timings.ai_inference_seconds = 0.0
    timings.aggregation_dedup_seconds = 0.3
    timings.report_generation_seconds = 0.6
    timings.total_seconds = 6.5
    timings.ai_call_count = 0

    summary = timings.to_dict()
    assert summary["ai_call_count"] == 0
    assert summary["total_seconds"] == 6.5
    assert summary["axe_core_seconds"] == 2.5
    assert "page_navigation_seconds" in summary
    assert "screenshot_seconds" in summary
    assert "database_commit_seconds" in summary
    assert summary["ai_request_telemetry"] == []


def test_operation_timings_are_serialized() -> None:
    """Keep nested crawl and check timings in the machine-readable profile."""
    timings = ScanTimings(
        operation_durations=[
            {
                "stage": "custom_heuristic",
                "operation": "check_target_size",
                "page_url": "https://example.test/",
                "seconds": 0.25,
            }
        ]
    )
    assert timings.to_dict()["operation_durations"][0]["operation"] == "check_target_size"


def test_full_page_evidence_is_only_needed_for_unresolved_outcomes(tmp_path) -> None:
    """Skip full artifacts for clean pages but retain them for findings and review."""
    conn = init_db(tmp_path / "conditional_evidence.db")
    scan_id = create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.test")
    assert not _page_requires_page_artifacts(conn, page_id)
    add_check_result(conn, page_id, "image-alt", "PASS", 1.0, None, "1.1.1")
    assert not _page_requires_page_artifacts(conn, page_id)
    add_check_result(conn, page_id, "contextual-image", "NEEDS_REVIEW", None, None, "1.1.1")
    assert _page_requires_page_artifacts(conn, page_id)
    conn.close()


def test_check_alt_text_quality() -> None:
    """Test deterministic alt text heuristics covering missing, placeholder, and decorative."""
    page = MagicMock()
    # Scenario: missing alt, filename, placeholder, generic label, decorative
    page.evaluate.return_value = [
        {
            "selector": "img#missing-alt",
            "hasAlt": False,
            "alt": "",
            "isDecorative": False,
            "isTiny": False,
            "isInsideControl": False,
            "parentHasOtherText": False,
            "width": 200,
            "height": 150,
            "src": "product.jpg",
            "html": "<img id='missing-alt' src='product.jpg'>",
        },
        {
            "selector": "img#filename",
            "hasAlt": True,
            "alt": "IMG_20231015_092831.JPG",
            "isDecorative": False,
            "isTiny": False,
            "isInsideControl": False,
            "parentHasOtherText": False,
            "width": 400,
            "height": 300,
            "src": "IMG_20231015_092831.JPG",
            "html": "<img id='filename' src='IMG_...'>",
        },
        {
            "selector": "img#placeholder",
            "hasAlt": True,
            "alt": "placeholder",
            "isDecorative": False,
            "isTiny": False,
            "isInsideControl": False,
            "parentHasOtherText": False,
            "width": 100,
            "height": 100,
            "src": "test.png",
            "html": "<img id='placeholder' alt='placeholder'>",
        },
        {
            "selector": "img#generic-logo",
            "hasAlt": True,
            "alt": "logo",
            "isDecorative": False,
            "isTiny": False,
            "isInsideControl": False,
            "parentHasOtherText": False,
            "width": 150,
            "height": 50,
            "src": "logo.png",
            "html": "<img id='generic-logo' alt='logo'>",
        },
        {
            "selector": "img#decorative",
            "hasAlt": True,
            "alt": "",
            "isDecorative": True,
            "isTiny": False,
            "isInsideControl": False,
            "parentHasOtherText": False,
            "width": 20,
            "height": 20,
            "src": "border.png",
            "html": "<img id='decorative' role='presentation' alt=''>",
        },
    ]

    results = check_alt_text_quality(page)
    statuses = {r["selector"]: r["result"] for r in results}
    assert statuses["img#missing-alt"] == "FAIL"
    assert statuses["img#filename"] == "FAIL"
    assert statuses["img#placeholder"] == "FAIL"
    assert statuses["img#generic-logo"] == "NEEDS_REVIEW"

    # Clean images pass
    page.evaluate.return_value = [
        {
            "selector": "img#clean",
            "hasAlt": True,
            "alt": "Executive team portrait in modern office setting",
            "isDecorative": False,
            "isTiny": False,
            "isInsideControl": False,
            "parentHasOtherText": False,
            "width": 400,
            "height": 300,
            "src": "team.jpg",
            "html": "<img id='clean' src='team.jpg' alt='Executive team portrait'>",
        }
    ]
    pass_results = check_alt_text_quality(page)
    assert len(pass_results) == 1
    assert pass_results[0]["result"] == "PASS"


def test_check_link_button_clarity() -> None:
    """Test deterministic link/button text clarity covering empty names and ambiguous wording."""
    page = MagicMock()
    page.evaluate.return_value = [
        {
            "selector": "a#empty-name",
            "tag": "a",
            "accessibleName": "",
            "hasAriaLabel": False,
            "hasAriaLabelledBy": False,
            "hasAriaDescribedBy": False,
            "parentTextLength": 0,
            "html": "<a id='empty-name' href='/page'></a>",
        },
        {
            "selector": "a#generic-no-context",
            "tag": "a",
            "accessibleName": "click here",
            "hasAriaLabel": False,
            "hasAriaLabelledBy": False,
            "hasAriaDescribedBy": False,
            "parentTextLength": 10,
            "html": "<a id='generic-no-context' href='/'>click here</a>",
        },
        {
            "selector": "a#generic-with-context",
            "tag": "a",
            "accessibleName": "read more",
            "hasAriaLabel": False,
            "hasAriaLabelledBy": False,
            "hasAriaDescribedBy": False,
            "parentTextLength": 120,
            "html": "<a id='generic-with-context' href='/blog'>read more</a>",
        },
    ]

    results = check_link_button_clarity(page)
    statuses = {r["selector"]: r["result"] for r in results}
    assert statuses["a#empty-name"] == "FAIL"
    assert statuses["a#generic-no-context"] == "FAIL"
    assert statuses["a#generic-with-context"] == "NEEDS_REVIEW"

    # Descriptive controls pass
    page.evaluate.return_value = [
        {
            "selector": "button#good",
            "tag": "button",
            "accessibleName": "Download Annual Financial Report 2024",
            "hasAriaLabel": True,
            "hasAriaLabelledBy": False,
            "hasAriaDescribedBy": False,
            "parentTextLength": 40,
            "html": "<button>Download</button>",
        }
    ]
    good_results = check_link_button_clarity(page)
    assert len(good_results) == 1
    assert good_results[0]["result"] == "PASS"


def test_check_form_error_helpfulness() -> None:
    """Test deterministic error message helpfulness and initial form state handling."""
    page = MagicMock()
    # Scenario 1: No form inputs -> genuinely NOT_APPLICABLE
    page.evaluate.return_value = {
        "hasForms": False,
        "inputCount": 0,
        "invalidCount": 0,
        "errors": [],
    }
    results = check_form_error_helpfulness(page)
    assert len(results) == 1
    assert results[0]["result"] == "NOT_APPLICABLE"

    # Scenario 2: Form exists in initial state (0 errors) -> NEEDS_REVIEW (requires submission)
    page.evaluate.return_value = {
        "hasForms": True,
        "inputCount": 3,
        "invalidCount": 0,
        "errors": [],
    }
    results_initial = check_form_error_helpfulness(page)
    assert len(results_initial) == 1
    assert results_initial[0]["result"] == "NEEDS_REVIEW"

    # Scenario 3: Empty error vs minimal error vs format suggestion
    page.evaluate.return_value = {
        "hasForms": True,
        "inputCount": 3,
        "invalidCount": 3,
        "errors": [
            {"selector": "#err-empty", "text": "", "html": "<span id='err-empty'></span>"},
            {
                "selector": "#err-minimal",
                "text": "Required!",
                "html": "<span id='err-minimal'>Required!</span>",
            },
            {
                "selector": "#err-helpful",
                "text": "Please enter a valid date in format YYYY-MM-DD",
                "html": "<span id='err-helpful'>...</span>",
            },
        ],
    }
    results_active = check_form_error_helpfulness(page)
    statuses = {r["selector"]: r["result"] for r in results_active}
    assert statuses["#err-empty"] == "FAIL"
    assert statuses["#err-minimal"] == "NEEDS_REVIEW"
    assert statuses["#err-helpful"] == "PASS"


def test_check_images_of_text() -> None:
    """Test images of text detection with logo exception and SVG raster embedding."""
    page = MagicMock()
    page.evaluate.return_value = [
        {
            "selector": "img#logo",
            "isLogo": True,
            "isSvg": False,
            "svgHasText": False,
            "svgHasRaster": False,
            "isSuspect": False,
            "alt": "company logo",
            "src": "logo.png",
            "html": "<img id='logo' src='logo.png' alt='company logo'>",
        },
        {
            "selector": "svg#vector-text",
            "isLogo": False,
            "isSvg": True,
            "svgHasText": True,
            "svgHasRaster": False,
            "isSuspect": False,
            "alt": "",
            "src": "",
            "html": "<svg><text>Interactive Chart</text></svg>",
        },
        {
            "selector": "img#promo-banner",
            "isLogo": False,
            "isSvg": False,
            "svgHasText": False,
            "svgHasRaster": False,
            "isSuspect": True,
            "alt": "Save 50% on all shoes this weekend banner",
            "src": "banner.jpg",
            "html": "<img id='promo-banner' src='banner.jpg' alt='banner'>",
        },
    ]
    results = check_images_of_text(page)
    statuses = {r["selector"]: r["result"] for r in results}
    assert statuses["img#promo-banner"] == "NEEDS_REVIEW"


def test_check_heading_label_quality() -> None:
    """Test heading label quality checks for empty, placeholder, and valid headings."""
    page = MagicMock()
    page.evaluate.return_value = [
        {
            "type": "heading",
            "tag": "h1",
            "text": "   ",
            "selector": "h1#empty",
            "html": "<h1 id='empty'> </h1>",
        },
        {
            "type": "heading",
            "tag": "h2",
            "text": "Heading 2",
            "selector": "h2#placeholder",
            "html": "<h2 id='placeholder'>Heading 2</h2>",
        },
        {
            "type": "heading",
            "tag": "h3",
            "text": "Financial Summary",
            "selector": "h3#valid",
            "html": "<h3 id='valid'>Financial Summary</h3>",
        },
    ]
    results = check_heading_label_quality(page)
    statuses = {r["selector"]: r["result"] for r in results}
    assert statuses["h1#empty"] == "FAIL"
    assert statuses["h2#placeholder"] == "FAIL"


def test_check_label_in_name() -> None:
    """Test label in name with case and punctuation normalization."""
    page = MagicMock()
    page.evaluate.return_value = [
        {
            "selector": "button#normalized",
            "visibleText": "Download - Report (PDF)",
            "accessibleName": "Download Report PDF (Opens in new window)",
            "html": "<button id='normalized'>Download - Report (PDF)</button>",
        },
        {
            "selector": "button#mismatch",
            "visibleText": "Submit Form",
            "accessibleName": "Next Step",
            "html": "<button id='mismatch'>Submit Form</button>",
        },
    ]
    results = check_label_in_name(page)
    statuses = {r["selector"]: r["result"] for r in results}
    assert statuses["button#mismatch"] == "FAIL"
    assert "button#normalized" not in statuses  # matching control does not fail


def test_check_page_language() -> None:
    """Test page language attribute validation distinguishing missing from invalid syntax."""
    page = MagicMock()
    # Scenario 1: valid BCP 47 with extension
    page.evaluate.return_value = {
        "lang": "en-u-ca-gregory",
        "htmlSnippet": "<html lang='en-u-ca-gregory'>",
    }
    res_valid = check_page_language(page)
    assert res_valid[0]["result"] == "PASS"

    # Scenario 2: missing lang
    page.evaluate.return_value = {"lang": "", "htmlSnippet": "<html>"}
    res_missing = check_page_language(page)
    assert res_missing[0]["result"] == "FAIL"
    assert "Missing" in res_missing[0]["detail"]["title"]

    # Scenario 3: invalid syntax (contains underscore)
    page.evaluate.return_value = {"lang": "en_US", "htmlSnippet": "<html lang='en_US'>"}
    res_invalid = check_page_language(page)
    assert res_invalid[0]["result"] == "FAIL"
    assert "Invalid BCP 47" in res_invalid[0]["detail"]["title"]


def test_check_color_alone() -> None:
    """Test color-alone link identification with style and contrast evaluation."""
    page = MagicMock()
    page.evaluate.return_value = [
        {
            "selector": "a#underlined",
            "hasUnderline": True,
            "hasBorder": False,
            "text": "terms of service",
            "sameColor": True,
            "html": "<a id='underlined'>terms</a>",
        },
        {
            "selector": "a#no-distinction",
            "hasUnderline": False,
            "hasBorder": False,
            "text": "privacy policy",
            "linkColor": "rgb(0, 0, 0)",
            "parentColor": "rgb(0, 0, 0)",
            "sameColor": True,
            "html": "<a id='no-distinction'>privacy</a>",
        },
        {
            "selector": "a#low-contrast",
            "hasUnderline": False,
            "hasBorder": False,
            "text": "documentation",
            "linkColor": "rgb(50, 50, 50)",
            "parentColor": "rgb(0, 0, 0)",
            "sameColor": False,
            "html": "<a id='low-contrast'>doc</a>",
        },
        {
            "selector": "a#high-contrast",
            "hasUnderline": False,
            "hasBorder": False,
            "text": "learn more",
            "linkColor": "rgb(0, 0, 255)",
            "parentColor": "rgb(255, 255, 255)",
            "sameColor": False,
            "html": "<a id='high-contrast'>learn more</a>",
        },
    ]
    results = check_color_alone(page)
    statuses = {r["selector"]: r["result"] for r in results}
    assert statuses["a#no-distinction"] == "FAIL"
    assert statuses["a#low-contrast"] == "FAIL"
    assert statuses["a#high-contrast"] == "NEEDS_REVIEW"


def test_deterministic_scan_makes_zero_ollama_calls(tmp_path) -> None:
    """Verify that in deterministic mode (default), Ollama is never called."""
    with patch("urllib.request.urlopen") as mock_urlopen:
        # If any HTTP call is made to Ollama, fail the test
        mock_urlopen.side_effect = AssertionError("HTTP request made during deterministic scan!")

        cfg = load_config()
        cfg.database_path = str(tmp_path / "audit.db")
        assert cfg.ai_analysis_enabled is False

        # Run scan in deterministic mode
        urls_file = tmp_path / "urls.txt"
        urls_file.write_text("https://example.com\n", encoding="utf-8")
        out_dir = tmp_path / "output"

        # Mocking browser context & crawl
        with (
            patch("a11y_audit.scan.discover", return_value=["https://example.com"]),
            patch("a11y_audit.scan.chromium_context"),
            patch("a11y_audit.scan.load_page") as mock_load,
            patch("a11y_audit.scan._run_deterministic", return_value={}),
        ):
            mock_page = MagicMock()
            mock_page.title.return_value = "Example Domain"
            mock_page.url = "https://example.com"
            mock_page.evaluate.return_value = ""
            mock_load.return_value = mock_page

            result = run_scan(
                ["https://example.com"],
                cfg,
                authorized={"example.com"},
                output_dir=out_dir,
                no_ai=True,
            )

            assert result.timings.get("ai_call_count", 0) == 0
            assert len(result.timings["page_durations"]) == 1
            assert result.timings["page_durations"][0]["page_url"] == "https://example.com"
            assert mock_urlopen.call_count == 0
            profile = out_dir / str(result.scan_id) / "performance_profile.json"
            assert profile.exists()
            assert "page_durations" in profile.read_text(encoding="utf-8")
