"""Bounded inference, failure evidence, and local-model lifecycle regressions."""

import io
import json
from time import perf_counter
from urllib.error import HTTPError

import pytest
from pydantic import ValidationError

from a11y_audit.ai.call_wrapper import (
    AICallBudgetExceeded,
    AICallError,
    AICallWrapper,
    summarize_persisted_calls,
)
from a11y_audit.ai.decorative import classify_review_queue_images
from a11y_audit.ai.ollama_client import OllamaClient
from a11y_audit.ai.schemas import ImageAnalysisVerdict, TriageAssessment, TriageResult
from a11y_audit.ai.triage import can_code_triage, route_triaged_findings, triage_finding
from a11y_audit.config import AppConfig
from a11y_audit.db.models import init_db
from a11y_audit.remediation.suggest import RemediationSuggestion
from tests.helpers import png_crop_b64


def _reply(value):
    return io.BytesIO(json.dumps(value).encode())


def _triage():
    return '{"verdict":"confirmed","confidence":0.9,"reason":"Observed barrier"}'


def test_missing_model_preflight_is_cached_without_inference(monkeypatch):
    requests = []

    def http(request, timeout):
        requests.append(request.full_url)
        assert request.full_url.endswith("/api/tags")
        return _reply({"models": [{"name": "text"}]})

    monkeypatch.setattr("a11y_audit.ai.ollama_client.urlopen", http)
    wrapper = AICallWrapper(AppConfig(model="absent"))
    for prompt in ("first", "second"):
        with pytest.raises(AICallError):
            wrapper.ask("system", prompt, schema_cls=TriageResult)
    assert len(requests) == 1
    assert wrapper.calls_made == wrapper.requests_sent_to_provider == 0
    assert wrapper.total_retries == 0
    assert wrapper.total_failures == 2
    assert len(wrapper.recorded_calls) == 2


def test_http_404_is_not_retried_or_requested_for_later_images(monkeypatch):
    calls = []

    def http(request, timeout):
        calls.append(request.full_url)
        if request.full_url.endswith("/api/tags"):
            return _reply({"models": [{"name": "vision"}]})
        raise HTTPError(request.full_url, 404, "Not Found", {}, io.BytesIO(b"{}"))

    monkeypatch.setattr("a11y_audit.ai.ollama_client.urlopen", http)
    wrapper = AICallWrapper(AppConfig(model="vision"))
    for prompt in ("first", "second"):
        with pytest.raises(AICallError):
            wrapper.ask("system", prompt, schema_cls=TriageResult)
    assert len(calls) == 2
    assert wrapper.calls_made == 1
    assert wrapper.total_retries == 0


def test_each_retry_checks_call_cap_and_deadline():
    capped = AICallWrapper(max_calls=1)
    capped.set_custom_caller(lambda *args: "invalid")
    with pytest.raises(AICallBudgetExceeded):
        capped.ask("system", "question", schema_cls=TriageResult)
    assert capped.calls_made == 1
    assert capped.total_retries == 0

    expired = AICallWrapper(deadline=perf_counter() - 1)
    expired.set_custom_caller(lambda *args: pytest.fail("expired request reached backend"))
    with pytest.raises(AICallBudgetExceeded, match="deadline"):
        expired.ask("system", "question", schema_cls=TriageResult)
    assert expired.calls_made == 0


def test_timeout_attempts_preserve_latency_errors_and_deterministic_status(tmp_path):
    conn = init_db(tmp_path / "audit.db")
    conn.execute("INSERT INTO scans (id, urls) VALUES (1, '[]')")
    wrapper = AICallWrapper(AppConfig(), conn=conn)

    def timeout(*args):
        raise AICallError("The operation timed out") from TimeoutError()

    wrapper.set_custom_caller(timeout)
    with pytest.raises(AICallError):
        wrapper.ask("system", "question", schema_cls=TriageResult)
    assert wrapper.calls_made == 2
    assert wrapper.total_retries == 1
    assert wrapper.timeout_count == 2
    assert wrapper.total_inference_seconds > 0
    assert wrapper.persist_recorded_calls(conn, 1) == 2
    persisted = summarize_persisted_calls(conn, 1)
    assert persisted["requests_sent_to_provider"] == persisted["timeout_count"] == 2
    assert persisted["total_retries"] == persisted["cache_lookups"] == 1
    rows = conn.execute("SELECT final_state, raw_model_output FROM ai_runs").fetchall()
    assert all(row["final_state"] == "AI_ERROR" for row in rows)
    assert all(row["raw_model_output"] is None for row in rows)
    original = {"id": 1, "status": "OPEN", "result": "FAIL"}
    active, dismissed, errors = route_triaged_findings(
        [original],
        {
            "1": TriageResult(
                verdict="needs_human",
                confidence=0,
                reason="ai_error: unavailable",
                missing_evidence="ai_error",
            )
        },
    )
    assert errors == 1 and not dismissed
    assert active[0]["status"] == "OPEN" and active[0]["result"] == "FAIL"


def test_model_switch_unloads_before_inference_and_cold_timeout_is_bounded(monkeypatch):
    events = []

    def http(request, timeout):
        if request.full_url.endswith("/api/tags"):
            return _reply({"models": [{"name": "text"}, {"name": "vision"}]})
        payload = json.loads(request.data)
        events.append((payload["model"], payload.get("keep_alive"), timeout))
        return _reply({"message": {"content": _triage()}})

    monkeypatch.setattr("a11y_audit.ai.ollama_client.urlopen", http)
    config = AppConfig(
        model="text",
        vision_model="vision",
        ai_budget_seconds=None,
        ollama_timeout_seconds=2,
        ollama_cold_start_timeout_seconds=10,
    )
    transport = OllamaClient(config)
    wrapper = AICallWrapper(
        config, client=transport, timeout_seconds=2, deadline=perf_counter() + 5
    )
    wrapper.ask("system", "text", schema_cls=TriageResult)
    wrapper.ask("system", "vision", schema_cls=TriageResult, model_override="vision")
    wrapper.unload()
    assert [(model, keep) for model, keep, _ in events] == [
        ("text", "10m"),
        ("text", 0),
        ("vision", "10m"),
        ("vision", 0),
    ]
    assert all(0 < timeout <= 5 for _, _, timeout in events)
    assert wrapper.calls_made == 2


def test_recommendations_share_attempt_budget_and_are_cacheable():
    wrapper = AICallWrapper(max_calls=1)
    suggestion = RemediationSuggestion(
        root_cause="Missing name",
        recommended_change="Add a name",
        before_code="",
        after_code='<button aria-label="Close">',
        implementation_instructions="Update markup",
        validation_criteria=["Check accessible name"],
    )
    wrapper.set_custom_caller(lambda *args: suggestion.model_dump_json())
    assert wrapper.suggest("system", "first") == suggestion
    assert wrapper.suggest("system", "first") == suggestion
    assert wrapper.suggest("system", "second") is None
    assert wrapper.calls_made == 1
    assert wrapper.cache_hits == 1
    assert wrapper.suggestion_calls == 3


def test_six_verdict_adapter_requires_grounded_evidence_and_bounds_confidence():
    assessment = TriageAssessment(
        verdict="FALSE_POSITIVE",
        confidence=0.95,
        reasoning="Navigation context",
        evidence_used=["invented_screenshot"],
        manual_review_required=False,
        wcag_relevance="1.4.1",
    )
    assert assessment.to_legacy({"computed"}).verdict == "needs_human"
    assessment.evidence_used = ["computed"]
    assert assessment.to_legacy({"computed"}).verdict == "likely_false_positive"
    old = TriageAssessment.model_validate(
        {
            "verdict": "likely_false_positive",
            "confidence": 0.95,
            "reason": "Legacy advice",
        }
    )
    assert old.to_legacy({"computed"}).verdict == "needs_human"
    with pytest.raises(ValidationError):
        ImageAnalysisVerdict(verdict="informative", confidence=1.1, reason="Unsupported score")


@pytest.mark.parametrize("reported", [None, 1.0, 0.92])
def test_confidence_is_not_invented_in_fresh_memory_or_sqlite_results(tmp_path, reported):
    conn = init_db(tmp_path / "confidence.db")
    conn.execute("INSERT INTO scans (id, urls) VALUES (1, '[]')")
    payload = {"verdict": "confirmed", "reason": "Observed barrier"}
    if reported is not None:
        payload["confidence"] = reported
    wrapper = AICallWrapper(conn=conn)
    wrapper.set_custom_caller(lambda *args: json.dumps(payload))
    fresh = wrapper.ask("system", "question", schema_cls=TriageResult)
    memory = wrapper.ask("system", "question", schema_cls=TriageResult)
    restored = AICallWrapper(conn=conn)
    restored.set_custom_caller(lambda *args: pytest.fail("SQLite cache missed"))
    sqlite = restored.ask("system", "question", schema_cls=TriageResult)
    expected = reported if reported is not None and reported < 1 else None
    for result in (fresh, memory, sqlite):
        assert result.confidence == expected
        assert result.model_reported_confidence == reported
    assert not fresh.cached and memory.cached and sqlite.cached
    assert wrapper.calls_made == 1 and restored.calls_made == 0
    wrapper.persist_recorded_calls(conn, 1)
    rows = conn.execute("SELECT confidence, parsed_decision FROM ai_runs").fetchall()
    assert rows
    for row in rows:
        assert row["confidence"] == expected
        assert json.loads(row["parsed_decision"])["_audit"]["model_reported_confidence"] == reported


@pytest.mark.parametrize("reported", [None, 1.0])
def test_unavailable_or_uncalibrated_score_cannot_dismiss_a_finding(reported):
    assessment = TriageAssessment(
        verdict="FALSE_POSITIVE",
        confidence=reported,
        reasoning="Grounded advisory result",
        evidence_used=["target_html"],
        manual_review_required=False,
        wcag_relevance="1.1.1",
    )
    triage = assessment.to_legacy({"target_html"})
    assert triage.confidence is None
    assert triage.model_reported_confidence == reported
    active, dismissed, errors = route_triaged_findings(
        [{"id": 1, "status": "OPEN", "result": "FAIL"}],
        {"1": triage},
    )
    assert not dismissed and errors == 0
    assert active[0]["status"] == "OPEN" and active[0]["result"] == "FAIL"
    assert active[0]["model_reported_confidence"] == reported


@pytest.mark.parametrize(
    "raw", ['{"confidence":100}', '{"confidence":NaN}', '{"confidence":{"unsupported":1}}']
)
def test_out_of_range_confidence_is_rejected_without_normalization(raw):
    wrapper = AICallWrapper()
    wrapper.set_custom_caller(lambda *args: raw)
    with pytest.raises(AICallError):
        wrapper.ask("system", "question")
    assert wrapper.calls_made == 2
    assert wrapper.successful_responses == 0
    assert wrapper.total_retries == 1 and wrapper.total_failures == 1
    assert len(wrapper.recorded_calls) == 2
    assert all(row["confidence"] is None for row in wrapper.recorded_calls)


def test_distinct_image_context_and_failed_suggestion_accounting(tmp_path):
    conn = init_db(tmp_path / "images.db")
    conn.execute("INSERT INTO scans (id, urls) VALUES (1, '[]')")
    conn.execute("INSERT INTO pages (id, scan_id, url) VALUES (1, 1, 'https://example.test')")
    for heading in ("Brand identity", "Remove selected item"):
        detail = {
            "html": '<img src="icon.png" alt="">',
            "screenshot_crop_b64": png_crop_b64(),
            "heading_text": heading,
            "surrounding_text": heading,
        }
        conn.execute(
            "INSERT INTO check_results (page_id, rule_id, criterion, result, detail) "
            "VALUES (1, 'alt-text-quality', '1.1.1', 'NEEDS_REVIEW', ?)",
            (json.dumps(detail),),
        )
    wrapper = AICallWrapper(AppConfig(vision_model="vision"))
    wrapper.set_custom_caller(lambda *args: "invalid JSON")
    stats = classify_review_queue_images(conn, 1, wrapper)
    assert wrapper.calls_made == 4  # Two distinct context tasks, one retry each.
    assert wrapper.grouped_reuse_count == wrapper.cache_hits == 0
    assert stats["vision_classified"] == stats["suggestions_generated"] == 0
    assert stats["needs_human"] == 2
    details = [json.loads(row[0]) for row in conn.execute("SELECT detail FROM check_results")]
    assert all(not detail["is_ai_draft"] and detail["ai_error"] for detail in details)


@pytest.mark.parametrize("label", ["Company logo", "Brand image", "Settings icon"])
def test_image_name_keywords_do_not_prove_a_false_positive(label):
    from a11y_audit.ai.schemas import ComputedProperties, EvidencePacket

    packet = EvidencePacket(
        finding_id="image",
        rule="alt-text-quality",
        wcag="1.1.1",
        page_url="https://example.test",
        target_html=f'<img src="image.png" alt="{label}">',
        computed=ComputedProperties(accessible_name=label, role="img"),
    )
    assert can_code_triage(packet) is None


@pytest.mark.parametrize("rule", ["keyboard-reachable", "keyboard-trap", "focus-visible"])
def test_skip_link_markup_never_dismisses_measured_behavior(rule):
    from a11y_audit.ai.schemas import ComputedProperties, EvidencePacket

    packet = EvidencePacket(
        finding_id="skip",
        rule=rule,
        wcag="2.1.1",
        page_url="https://example.test",
        target_html='<a class="skip-link" href="#main">Skip to main content</a>',
        computed=ComputedProperties(accessible_name="Skip to main content", role="link"),
    )
    assert can_code_triage(packet) is None


@pytest.mark.parametrize("verdict", ["confirmed", "likely_false_positive", "needs_human"])
def test_triage_routes_keep_actual_model_and_source_metadata(verdict):
    decision = TriageResult(
        verdict=verdict,
        confidence=0.91 if verdict != "needs_human" else 0,
        source="ai-triage",
        model_name="actual-text-model",
        reason="Observed context",
    )
    active, collapsed, _ = route_triaged_findings(
        [{"id": 4, "status": "OPEN", "source": "heuristic"}],
        {"4": decision},
    )
    routed = (active or collapsed)[0]
    assert routed["triage_source"] == routed["source"] == "ai-triage"
    assert routed["triage_model"] == routed["model_name"] == "actual-text-model"


def test_failed_triage_retains_model_provenance_and_detector_status():
    decision = TriageResult(
        verdict="needs_human",
        confidence=0,
        source="ai-triage",
        model_name="unavailable-model",
        reason="ai_error: model unavailable",
        missing_evidence="ai_error",
    )
    active, collapsed, errors = route_triaged_findings(
        [{"id": 5, "status": "OPEN"}],
        {"5": decision},
    )
    assert errors == 1 and not collapsed and active[0]["status"] == "OPEN"
    assert active[0]["triage_source"] == "ai-triage"
    assert active[0]["triage_model"] == "unavailable-model"


@pytest.mark.parametrize(
    ("assessment_verdict", "manual_required", "expected"),
    [
        ("INSUFFICIENT_EVIDENCE", True, "needs_human"),
        ("LIKELY_FALSE_POSITIVE", False, "likely_false_positive"),
    ],
)
def test_informative_purpose_does_not_prove_existing_alt_is_wrong(
    assessment_verdict,
    manual_required,
    expected,
):
    from a11y_audit.ai.schemas import ComputedProperties, EvidencePacket

    caller = AICallWrapper(AppConfig(model="text", vision_model="vision"))

    def backend(system, user, image, schema):
        if schema is ImageAnalysisVerdict:
            return ImageAnalysisVerdict(
                verdict="informative",
                confidence=0.95,
                reason="Synthetic informative purpose",
            ).model_dump_json()
        assert schema is TriageAssessment
        return TriageAssessment(
            verdict=assessment_verdict,
            confidence=0.9,
            reasoning="Synthetic adequacy assessment",
            evidence_used=["target_html", "screenshot_crop_b64"],
            manual_review_required=manual_required,
            wcag_relevance="1.1.1",
        ).model_dump_json()

    caller.set_custom_caller(backend)
    packet = EvidencePacket(
        finding_id="existing-alt",
        rule="alt-text-quality",
        wcag="1.1.1",
        page_url="https://example.test",
        target_html='<img src="mark.png" alt="Company emblem">',
        ancestor_chain=["header", "img"],
        surrounding_text="Organization identity",
        screenshot_crop_b64=png_crop_b64(),
        computed=ComputedProperties(
            accessible_name="Company emblem",
            role="img",
            color="rgb(0,0,0)",
            parent_text_color="rgb(255,255,255)",
        ),
    )
    result = triage_finding(caller, packet)
    assert result.verdict == expected
    assert caller.calls_made == 2
    assert result.source == "ai-triage" and result.model_name == "vision"
    assert caller.recorded_calls[-1]["model"] == "vision"


@pytest.mark.parametrize("cited_field", ["target_html", "screenshot_crop_b64"])
def test_nonvisual_triage_keeps_crop_out_of_text_model_payload(cited_field):
    from a11y_audit.ai.schemas import ComputedProperties, EvidencePacket

    caller = AICallWrapper(AppConfig(model="text-only", vision_model="vision"))
    images = []

    def backend(system, user, image, schema):
        images.append(image)
        return TriageAssessment(
            verdict="CONFIRMED",
            confidence=0.5,
            reasoning="Context needs review",
            evidence_used=[cited_field],
            manual_review_required=False,
            wcag_relevance="2.4.4",
        ).model_dump_json()

    caller.set_custom_caller(backend)
    packet = EvidencePacket(
        finding_id="semantic",
        rule="link-button-clarity",
        wcag="2.4.4",
        page_url="https://fixture.test/",
        target_html='<a href="/item">Click here</a>',
        ancestor_chain=["main", "body"],
        surrounding_text="A resource catalog",
        screenshot_crop_b64=png_crop_b64(),
        computed=ComputedProperties(
            accessible_name="Click here", role="link", color="#000000", parent_text_color="#000000"
        ),
    )
    result = triage_finding(caller, packet)
    assert result.verdict == ("confirmed" if cited_field == "target_html" else "needs_human")
    assert images == [None]
