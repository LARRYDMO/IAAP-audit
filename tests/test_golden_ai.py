"""Automated evaluation test for golden labeled accessibility triage dataset."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from a11y_audit.ai.call_wrapper import AICallResult, AICallWrapper
from a11y_audit.ai.schemas import (
    ComputedProperties,
    EvidencePacket,
    ImageAnalysisVerdict,
    ImagePurposeDecision,
    TriageAssessment,
)
from a11y_audit.ai.triage import can_code_triage, triage_finding
from a11y_audit.config import AppConfig
from a11y_audit.evidence.packet import (
    calculate_contrast_ratio,
    validate_evidence_preflight,
)
from tests.helpers import png_crop_b64


class _MockGoldenCaller(AICallWrapper):
    """Fake provider for fixture contracts; these responses do not measure model accuracy."""

    def __init__(
        self,
        golden_items: list[dict[str, Any]],
        config: AppConfig | None = None,
    ) -> None:
        cfg = config or AppConfig(
            model="qwen2.5:7b",
            vision_model="qwen2.5vl:7b",
            # This synthetic routing test opts into every fixture rule explicitly.
            # Production defaults continue to restrict which rules may use a model.
            ai_enabled_rules=sorted({item["rule"] for item in golden_items}),
        )
        super().__init__(config=cfg)
        self.item_map = {item["id"]: item for item in golden_items}
        self.call_count = 0
        self.models_called: list[str] = []

    def ask(
        self,
        system: str,
        user_text: str,
        image_b64: str | None = None,
        schema_cls: Any = None,
        prompt_version: str = "v1",
        task_name: str = "eval",
        model_override: str | None = None,
        cache_key_override: str | None = None,
        **kwargs: Any,
    ) -> AICallResult:
        self.call_count += 1
        active_model = model_override
        if not active_model and image_b64 and getattr(self.config, "vision_model", None):
            active_model = self.config.vision_model
        if not active_model:
            active_model = self.model
        self.models_called.append(active_model)

        if schema_cls in {ImagePurposeDecision, ImageAnalysisVerdict}:
            # The vision prompt intentionally excludes existing alt text and
            # audit instrumentation. Match only the supplied markup block, so
            # labels cannot leak through unrelated prompt context.
            def supplied_markup(html: str) -> str:
                clean = re.sub(r"\s+data-a11y-[a-z0-9_-]+=['\"][^'\"]*['\"]", "", html)
                return re.sub(
                    r"\s+alt=(?:\"[^\"]*\"|'[^']*'|[^\s>]+)",
                    "", clean, flags=re.IGNORECASE,
                )[:400]

            prefix = "Element Markup:\n"
            suffix = "\n\nLayout Context:\n"
            assert prefix in user_text and suffix in user_text
            markup = user_text.split(prefix, 1)[1].split(suffix, 1)[0]
            matches = [item for item in self.item_map.values()
                       if supplied_markup(item["target_html"]) == markup]
        else:
            # Production prompts omit run-local finding IDs. Match the actual
            # supplied semantic evidence instead, and refuse ambiguous fixtures.
            prefix = "Evidence Packet:\n"
            packet_text = user_text.split(prefix, 1)[1].lstrip() if prefix in user_text else ""
            packet = json.JSONDecoder().raw_decode(packet_text)[0] if packet_text else {}
            matches = [item for item in self.item_map.values() if all(
                packet.get(key) == item.get(key, "" if key == "surrounding_text" else None)
                for key in ("rule", "wcag", "target_html", "ancestor_chain", "surrounding_text")
            ) and all(packet.get("computed", {}).get(key) == value
                      for key, value in item["computed"].items())]
        assert len(matches) <= 1, "Synthetic response lookup requires unique stable evidence"
        matched_item = matches[0] if matches else None

        if matched_item:
            if schema_cls in {ImagePurposeDecision, ImageAnalysisVerdict}:
                res = schema_cls(
                    **({"classification": "informative"} if schema_cls is ImagePurposeDecision
                       else {"verdict": "informative"}),
                    confidence=0.92,
                    reason=f"Synthetic mock contract response: {matched_item['description']}",
                )
            else:
                res = TriageAssessment(
                    verdict={
                        "confirmed": "CONFIRMED",
                        "likely_false_positive": "LIKELY_FALSE_POSITIVE",
                        "needs_human": "NEEDS_MANUAL_REVIEW",
                    }[matched_item["expected_verdict"]],
                    confidence=0.92,
                    reasoning=f"Synthetic mock contract response: {matched_item['description']}",
                    evidence_used=["target_html", "computed", "surrounding_text"],
                    manual_review_required=matched_item["expected_verdict"] == "needs_human",
                    wcag_relevance=matched_item["wcag"],
                )
        else:
            if schema_cls in {ImagePurposeDecision, ImageAnalysisVerdict}:
                res = schema_cls(
                    **({"classification": "needs_human"} if schema_cls is ImagePurposeDecision
                       else {"verdict": "unknown"}),
                    confidence=0.0,
                    reason="Unmatched evaluation item",
                )
            else:
                res = TriageAssessment(
                    verdict="NEEDS_MANUAL_REVIEW", confidence=0.0,
                    reasoning="Unmatched evaluation item", evidence_used=[],
                    manual_review_required=True, wcag_relevance="Unknown",
                )

        return AICallResult(
            data=res,
            model=active_model,
            prompt_version=prompt_version,
            input_hash="mock-hash",
            confidence=res.confidence,
            created_at="2026-10-24T12:00:00Z",
            latency_seconds=0.05,
            raw_output=res.model_dump_json(),
            cached=False,
        )


def test_golden_dataset_structure_and_completeness():
    dataset_path = Path(__file__).resolve().parent.parent / "eval" / "golden_dataset.json"
    assert dataset_path.exists(), "golden_dataset.json must exist in eval/"

    items = json.loads(dataset_path.read_text(encoding="utf-8"))
    assert len(items) >= 12, f"Golden dataset should have >= 12 items, found {len(items)}"

    ids = [item["id"] for item in items]
    assert len(ids) == len(set(ids)), "IDs must be unique"

    neo_logo = next((i for i in items if i["id"] == "GOLDEN-001"), None)
    assert neo_logo is not None, "Neo Group Logo must be present in golden dataset"
    assert neo_logo["expected_verdict"] == "likely_false_positive"
    assert neo_logo["expected_severity"] == "low"


def test_evidence_preflight_validation():
    """Verify evidence preflight strictly flags missing fields and skips model calls."""
    valid_packet = EvidencePacket(
        finding_id="TEST-001",
        wcag="1.4.1",
        rule="color-alone",
        page_url="https://example.com",
        target_html="<a href='/help'>Help</a>",
        ancestor_chain=["nav", "a"],
        surrounding_text="Help menu bar",
        computed=ComputedProperties(
            accessible_name="Help",
            role="link",
            text_decoration="none",
            color="rgb(0, 0, 0)",
            parent_text_color="rgb(0, 0, 0)",
            is_inside_nav_or_footer=True,
            is_inside_text_block=False,
        ),
    )
    is_valid, missing = validate_evidence_preflight(valid_packet, is_vision_capable=False)
    assert is_valid
    assert not missing

    # Incomplete packet: missing ancestor chain and target html
    bad_packet = EvidencePacket(
        finding_id="TEST-BAD",
        wcag="1.4.1",
        rule="color-alone",
        page_url="https://example.com",
        target_html="element",
        ancestor_chain=[],
        surrounding_text="Some text",
        computed=ComputedProperties(),
    )
    is_valid, missing = validate_evidence_preflight(bad_packet, is_vision_capable=False)
    assert not is_valid
    assert "target_html" in missing
    assert "ancestor_chain" in missing
    assert "computed.color" in missing

    # Test that preflight in triage_finding prevents calling caller.ask()
    mock_caller = _MockGoldenCaller([])
    triage_res = triage_finding(mock_caller, bad_packet)
    assert triage_res.verdict == "needs_human"
    assert triage_res.confidence is None
    assert triage_res.ai_status == "BLOCKED"
    assert "evidence_incomplete" in triage_res.reason
    assert mock_caller.call_count == 0, "Model must NOT be called when evidence is incomplete!"


def test_contrast_ratio_helper():
    """Verify relative luminance and contrast ratio formulas."""
    black = "rgb(0, 0, 0)"
    white = "rgb(255, 255, 255)"
    ratio = calculate_contrast_ratio(black, white)
    assert ratio is not None
    assert abs(ratio - 21.0) < 0.1

    same = calculate_contrast_ratio(white, white)
    assert same is not None
    assert abs(same - 1.0) < 0.05


def test_golden_dataset_code_triage_accuracy():
    """Verify that deterministic code pre-filters accurately triage contextual false alarms."""
    dataset_path = Path(__file__).resolve().parent.parent / "eval" / "golden_dataset.json"
    items = json.loads(dataset_path.read_text(encoding="utf-8"))

    # Neo Logo (GOLDEN-001)
    neo_item = next(i for i in items if i["id"] == "GOLDEN-001")
    packet = EvidencePacket(
        finding_id=neo_item["id"],
        wcag=neo_item["wcag"],
        rule=neo_item["rule"],
        page_url="https://example.com",
        target_html=neo_item["target_html"],
        ancestor_chain=neo_item["ancestor_chain"],
        surrounding_text=neo_item.get("surrounding_text", ""),
        computed=ComputedProperties(**neo_item["computed"]),
    )
    triage = can_code_triage(packet)
    # A logo-like name alone cannot establish that supplied alt accurately describes pixels.
    assert triage is None

    # Nav link (GOLDEN-002)
    nav_item = next(i for i in items if i["id"] == "GOLDEN-002")
    nav_packet = EvidencePacket(
        finding_id=nav_item["id"],
        wcag=nav_item["wcag"],
        rule=nav_item["rule"],
        page_url="https://example.com",
        target_html=nav_item["target_html"],
        ancestor_chain=nav_item["ancestor_chain"],
        surrounding_text=nav_item.get("surrounding_text", ""),
        computed=ComputedProperties(**nav_item["computed"]),
    )
    nav_triage = can_code_triage(nav_packet)
    assert nav_triage is not None
    assert nav_triage.verdict == "likely_false_positive"

    # Skip to main content (GOLDEN-003)
    skip_item = next(i for i in items if i["id"] == "GOLDEN-003")
    skip_packet = EvidencePacket(
        finding_id=skip_item["id"],
        wcag=skip_item["wcag"],
        rule=skip_item["rule"],
        page_url="https://example.com",
        target_html=skip_item["target_html"],
        ancestor_chain=skip_item["ancestor_chain"],
        surrounding_text=skip_item.get("surrounding_text", ""),
        computed=ComputedProperties(**skip_item["computed"]),
    )
    skip_triage = can_code_triage(skip_packet)
    # Skip-link naming does not prove actual keyboard reachability or focused visibility.
    assert skip_triage is None


def test_golden_dataset_end_to_end_evaluation_and_resolution_rate():
    """Exercise fixture routing with authored fake responses, not production AI accuracy."""
    dataset_path = Path(__file__).resolve().parent.parent / "eval" / "golden_dataset.json"
    items = json.loads(dataset_path.read_text(encoding="utf-8"))
    mock_caller = _MockGoldenCaller(items)

    correct_verdicts = 0
    resolved_count = 0
    total = len(items)

    for item in items:
        packet = EvidencePacket(
            finding_id=item["id"],
            wcag=item["wcag"],
            rule=item["rule"],
            page_url="https://example.com",
            target_html=item["target_html"],
            ancestor_chain=item["ancestor_chain"],
            surrounding_text=item.get("surrounding_text", ""),
            computed=ComputedProperties(**item["computed"]),
            screenshot_crop_b64=png_crop_b64(),
        )
        res = triage_finding(mock_caller, packet)
        if res.verdict == item["expected_verdict"]:
            correct_verdicts += 1
        if res.verdict in ("confirmed", "likely_false_positive"):
            resolved_count += 1

    accuracy = correct_verdicts / total
    resolution_rate = resolved_count / total

    assert accuracy == 1.0, f"Expected 100% ground-truth agreement, got {accuracy:.1%}"
    assert resolution_rate >= 0.80, (
        f"Resolution rate must be >= 80%, got {resolution_rate:.1%} "
        f"({resolved_count}/{total} resolved)"
    )
