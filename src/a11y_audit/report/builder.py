"""Accessible HTML, PDF, and optional DOCX report generation."""

import base64
import contextlib
import csv
import hashlib
import io
import json
import logging
import math
import re
import sqlite3
import tempfile
from collections import Counter
from collections.abc import Callable, Mapping
from html.parser import HTMLParser
from pathlib import Path
from time import perf_counter
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..ai.decorative import IMAGE_TRIAGE_PROMPT_VERSION
from ..coverage.matrix import build_matrix, matrix_counts
from ..decision.engine import DecisionEngine
from ..decision.fingerprint import (
    group_findings_by_root_cause,
    merge_same_element_duplicates,
)
from ..decision.lifecycle import get_finding_lifecycle
from ..decision.occurrences import load_finding_occurrence_data
from ..decision.quality_gate import (
    _extract_selector_from_html,
    validate_finding_quality,
)
from ..pageset import PageSet
from ..remediation.templates import normalize_wcag_references
from ..url_utils import sanitize_html_snippet, sanitize_text, sanitize_url
from .integrity import (
    _PresentationText,
    ai_distribution,
    canonical_metrics,
    finalize_findings,
    lint_presentation,
    reconcile_register,
    user_groups,
    validate_metrics,
)
from .json_projection import project_report_json
from .occurrences import (
    recorded_page_count,
    recorded_page_urls,
    review_occurrence,
    update_review_occurrences,
)
from .privacy import public_check_data, public_report_data, safe_csv_cell
from .readable_projection import project_readable_presentation

_BANNED_WORDS = re.compile(r"\bcompliant\b|(?<!CPACC/WAS )\bcertified\b", re.IGNORECASE)
LOGGER = logging.getLogger(__name__)
_PRINCIPLES = {
    "1": "Perceivable",
    "2": "Operable",
    "3": "Understandable",
    "4": "Robust",
}
_IMAGE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


_PROSE_KEYS = frozenset({
    "text", "title", "description", "recommendation", "expected_condition",
    "observed_condition", "reproduction_steps", "triage_reason", "manual_review_reason",
    "reason", "message", "help", "detail", "error", "note", "comment", "human_check",
})


def _safe_text(value: Any, key: str = "text") -> str:
    """Convert report data to wording that does not make prohibited claims."""
    text = "" if value is None else str(value)
    if text.startswith("data:image/"):
        return text
    if text.lstrip().startswith(("{", "[")):
        try:
            structured = json.loads(text)
        except (TypeError, ValueError):
            pass
        else:
            if isinstance(structured, (dict, list)):
                return json.dumps(public_check_data(structured, text_transform=_safe_text))
    if key not in _PROSE_KEYS:
        return text
    return _BANNED_WORDS.sub(
        lambda match: (
            "meeting requirements"
            if match.group(0).lower() == "compliant"
            else "officially reviewed"
        ),
        text,
    )


def _row_dict(row: sqlite3.Row | Mapping[str, Any]) -> dict[str, Any]:
    """Make SQLite rows and ordinary mappings template-friendly."""
    return {key: _safe_text(value, key=key) for key, value in dict(row).items()}


def _template_environment() -> Environment:
    """Create the report template environment."""
    template_dir = Path(__file__).with_name("templates")
    return Environment(
        loader=FileSystemLoader(template_dir),
        autoescape=select_autoescape(["html", "xml"]),
    )


def _clean_text(
    s: Any, *, source: bool = False, protected: tuple[str, ...] = (),
) -> str:
    """Sanitize report text against markdown fences, obsolete standards, and placeholders."""
    if not s:
        return ""
    text = str(s)
    # Strip markdown backticks / code fences
    text = (
        text.replace("```html", "")
        .replace("```css", "")
        .replace("```javascript", "")
        .replace("```", "")
    )
    # Ensure WCAG 2.2 references (replace WCAG 2.1 with WCAG 2.2)
    if not source:
        text = normalize_wcag_references(text, protected=protected)
    # Strip HTML comments
    text = re.sub(r"<!--[\s\S]*?-->", "", text)
    text = text.replace("<!--", "").replace("-->", "")
    # Replace placeholder alt text
    text = text.replace("Concise description of image purpose", "Descriptive purpose of image")
    text = text.replace("Concise description", "Descriptive purpose")
    # Replace Once the HTML
    text = re.sub(
        r"Once the HTML code is provided[\s\S]*?(?:affected element\.|$)",
        "Adjust layout styling and dimensions to provide a minimum 24x24 CSS pixel target size.",
        text,
        flags=re.IGNORECASE,
    )
    text = text.replace("Once the HTML code is provided", "Adjust layout styling")
    text = text.replace("Once the HTML", "When the markup")
    # Replace accessible-fix
    text = text.replace('class="accessible-fix"', "").replace(
        "accessible-fix", "accessible-control"
    )
    # Replace placeholder aria-label
    text = re.sub(
        r'aria-label=["\'](<rule-id>|[a-z0-9_-]+-(?:name|quality|alone|visible|contrast|size))["\']',
        'aria-label="Accessible control"',
        text,
        flags=re.IGNORECASE,
    )
    return text.strip()


def _sanitize_secrets_in_obj(obj: Any) -> Any:
    """Apply the shared export boundary once, preserving the legacy public helper."""
    return public_report_data(obj)


_CRITERIA_INFO = {
    "1.1.1": ("Non-text Content", "A"),
    "1.3.1": ("Info and Relationships", "A"),
    "1.3.5": ("Identify Input Purpose", "AA"),
    "1.4.3": ("Contrast (Minimum)", "AA"),
    "1.4.11": ("Non-text Contrast", "AA"),
    "2.1.1": ("Keyboard", "A"),
    "2.2.2": ("Pause, Stop, Hide", "A"),
    "2.4.1": ("Bypass Blocks", "A"),
    "2.4.2": ("Page Titled", "A"),
    "2.4.3": ("Focus Order", "A"),
    "2.4.4": ("Link Purpose (In Context)", "A"),
    "2.4.7": ("Focus Visible", "AA"),
    "2.5.8": ("Target Size (Minimum)", "AA"),
    "3.3.2": ("Labels or Instructions", "A"),
    "4.1.2": ("Name, Role, Value", "A"),
}


def _sanitize_reference_audit(data: Any) -> Any:
    """Sanitize reference audit data against prohibited wording and placeholders."""
    if isinstance(data, dict):
        sanitized = {k: _sanitize_reference_audit(v) for k, v in data.items()}
        wcag = str(sanitized.get("wcag_criterion", "")).strip()
        if wcag in _CRITERIA_INFO:
            title, level = _CRITERIA_INFO[wcag]
            sanitized.setdefault("wcag_title", title)
            sanitized.setdefault("level", level)
        if not sanitized.get("url") and sanitized.get("page_url"):
            sanitized["url"] = sanitized["page_url"]
        if not sanitized.get("verification_observation") and sanitized.get("observation"):
            sanitized["verification_observation"] = sanitized["observation"]
        if not sanitized.get("user_group") and sanitized.get("users_affected"):
            ua = sanitized["users_affected"]
            sanitized["user_group"] = ", ".join(ua) if isinstance(ua, list) else str(ua)
        return sanitized
    if isinstance(data, list):
        return [_sanitize_reference_audit(v) for v in data]
    if isinstance(data, str):
        return _clean_text(_safe_text(data))
    return data


def _load_reference_audit(scan_urls: list[str]) -> dict[str, Any] | None:
    """Load reference baseline audit register if one matches the audited domains."""
    data_dir = Path(__file__).resolve().parents[3] / "data"
    if not data_dir.exists():
        data_dir = Path("data")
    if not data_dir.exists():
        return None
    for ref_file in sorted(data_dir.glob("reference_audit_*.json")):
        try:
            with open(ref_file, encoding="utf-8") as f:
                data = json.load(f)
            target_domains = [d.lower().strip() for d in data.get("target_domains", [])]
            expanded_domains = set(target_domains)
            for d in target_domains:
                if d.startswith("www."):
                    expanded_domains.add(d[4:])
                else:
                    expanded_domains.add(f"www.{d}")
            for url in scan_urls:
                url_lower = str(url).lower()
                for domain in expanded_domains:
                    if domain and domain in url_lower:
                        return _sanitize_reference_audit(data)
        except Exception as e:
            LOGGER.warning("Failed to load reference audit %s: %s", ref_file, e)
    return None


def _normalize_finding_detail(item: dict[str, Any]) -> dict[str, Any]:
    """Extract and reconcile detail fields from serialized detail and condition strings."""
    detail_dict: dict[str, Any] = {}
    detail_raw = item.get("detail") or item.get("finding_detail")
    if detail_raw:
        try:
            parsed = json.loads(detail_raw) if isinstance(detail_raw, str) else detail_raw
            detail_dict = dict(parsed) if isinstance(parsed, Mapping) else {}
        except (ValueError, TypeError):
            detail_dict = {}

    expected = str(item.get("expected_condition") or "")
    observed = str(item.get("observed_condition") or "")

    # Reconcile large text & contrast threshold
    if "3:1" in expected or "large text" in expected:
        detail_dict["required_ratio"] = 3.0
        detail_dict["text_classification"] = "large text"
    elif "4.5:1" in expected or "normal text" in expected:
        detail_dict["required_ratio"] = 4.5
        detail_dict["text_classification"] = "normal text"

    fg_match = re.search(r"fg:\s*([#\w\(\),\.\s]+?)(?:,|$|\))", observed)
    if fg_match:
        detail_dict["fg_color"] = fg_match.group(1).strip()

    bg_match = re.search(r"bg:\s*([#\w\(\),\.\s]+?)(?:,|$|\))", observed)
    if bg_match:
        detail_dict["bg_color"] = bg_match.group(1).strip()

    ratio_match = re.search(r"ratio\s*([0-9\.]+):1", observed)
    if ratio_match:
        with contextlib.suppress(ValueError):
            detail_dict["contrast_ratio"] = float(ratio_match.group(1))

    return detail_dict


_TOOL_TARGET_SELECTOR = re.compile(r"(?:[\w|*:-]+)?\[\s*data-a11y-[^\]]+\]", re.I)
_UNMEASURED_TARGET = (
    "the recorded HTML and screenshot if available (original-source selector unmeasured)"
)


def _measured_source_selector(item: dict[str, Any], detail: dict[str, Any]) -> str:
    """Read the unique source locator measured for this observation, if recorded."""
    source_selector = str(detail.get("remediation_selector") or "").strip()
    packet = detail.get("evidence_packet") or {}
    packet_url = packet.get("page_url") if isinstance(packet, dict) else None
    same_page = not packet_url or sanitize_url(packet_url) == sanitize_url(item.get("url"))
    measured = (
        detail.get("selector_match_count") == 1
        and not isinstance(detail.get("selector_match_count"), bool)
        and detail.get("selector_supported") is not False
        and same_page
        and source_selector
        and not _TOOL_TARGET_SELECTOR.search(source_selector)
    )
    return source_selector if measured else ""


def _reproduction_target(item: dict[str, Any], detail: dict[str, Any], selector: str) -> str:
    """Use only this observation's measured source locator for a transient target."""
    return _measured_source_selector(item, detail) or (
        _UNMEASURED_TARGET if _TOOL_TARGET_SELECTOR.search(selector) else selector
    )


def _repair_selector_navigation(
    steps: str, item: dict[str, Any], detail: dict[str, Any], selector: str
) -> str:
    """Separate a recorded selector from the page URL in a navigation instruction."""
    if not selector or selector.startswith(("https://", "http://")):
        return steps
    lines = steps.splitlines()
    navigation = re.compile(
        r"(?i)^(\s*)(?:(\d+)\.\s*)?(?:navigate to|open|visit|load)\s+[\"']?"
        + re.escape(selector)
        + r"[\"']?\.?\s*$"
    )
    for index, line in enumerate(lines):
        match = navigation.fullmatch(line)
        if not match:
            continue
        url = sanitize_url(item.get("url"))
        action = (
            f"Navigate to '{url}'."
            if url.startswith(("https://", "http://"))
            else "Locate the page using the recorded page evidence."
        )
        target = _measured_source_selector(item, detail) or _UNMEASURED_TARGET
        indent, number = match.groups()
        if number:
            following = [
                re.sub(r"^(\s*)(\d+)(\.\s+)", lambda m: f"{m[1]}{int(m[2]) + 1}{m[3]}", remaining)
                for remaining in lines[index + 1 :]
            ]
            lines[index:] = [
                f"{indent}{number}. {action}",
                f"{indent}{int(number) + 1}. Inspect '{target}'.",
                *following,
            ]
        else:
            lines[index : index + 1] = [f"{indent}{action}", f"{indent}Inspect '{target}'."]
        break
    return "\n".join(lines)


def _public_reproduction_targets(steps: str, selector: str, target: str) -> str:
    """Replace tool locators in prose while retaining reference URLs and raw evidence."""
    parts = re.split(r"(https?://[^\s<>]+)", steps)
    for index in range(0, len(parts), 2):
        prose = parts[index]
        if selector and _TOOL_TARGET_SELECTOR.search(selector):
            prose = prose.replace(selector, target)
        # A sibling's transient locator must never inherit the representative's measurement.
        parts[index] = _TOOL_TARGET_SELECTOR.sub(_UNMEASURED_TARGET, prose)
    return "".join(parts)


def _reproduction_steps(
    item: dict[str, Any],
    detail_dict: dict[str, Any],
    rule_id: str,
    selector: str,
    criterion: str,
) -> str:
    """Return reproduction steps, generating sensible defaults when missing."""
    public_target = _reproduction_target(item, detail_dict, selector)
    existing = item.get("reproduction_steps") or detail_dict.get("reproduction_steps")
    placeholder = bool(existing and re.search(r"Navigate to ['\"]?Cross-page", str(existing)))
    clean_r = rule_id.lower()
    if clean_r.startswith("pdf-") and (
        not existing
        or "in DOM" in str(existing)
        or "pdf:structTree" in str(existing)
        or "'body'" in str(existing)
    ):
        from .catalogue import _pdf_component_label

        pdf_label = _pdf_component_label(
            item,
            detail_dict or {},
            str(item.get("dom_snippet") or item.get("before_code") or ""),
        )
        return (
            f"1. Open '{pdf_label}' in Adobe Acrobat Pro (or its source Word/InDesign document).\n"
            "2. Check File -> Properties (Description / Initial View) and the Tags panel.\n"
            f"3. Verify against WCAG {criterion} ({clean_r}) requirements."
        )
    if existing and not placeholder:
        steps = _repair_selector_navigation(str(existing), item, detail_dict, selector)
        return _public_reproduction_targets(steps, selector, public_target)

    if item.get("url") == "Cross-page" or item.get("scan_check_result_id"):
        urls = recorded_page_urls({**item, "finding_detail": detail_dict})
        if not urls:
            return (
                "1. Recover the affected page URLs from the saved scan-level evidence; "
                "the affected page scope was not recorded.\n"
                f"2. Compare the recorded evidence for WCAG {criterion} on those pages "
                "and document the comparison before deciding the result."
            )
        listed = "\n".join(f"   - {url}" for url in urls)
        comparison = (
            "Compare the recorded help mechanisms, their landmark placement and relative order"
            if rule_id == "consistent-help"
            else f"Compare the recorded '{rule_id}' evidence"
        )
        return (
            f"1. Open these recorded affected pages:\n{listed}\n"
            f"2. {comparison} across those pages.\n"
            f"3. Verify the observed differences against WCAG {criterion} and record "
            "the page-specific evidence and auditor decision."
        )

    clean_r = rule_id.lower()
    url_str = sanitize_url(item.get("url")) or "page"
    observed = str(item.get("observed_condition") or "")
    target = public_target or item.get("target") or detail_dict.get("selector")
    if not target and ("Elements not reached:" in observed or "Obscured elements:" in observed):
        target = "flagged interactive elements"
    elif not target:
        target = "element"

    if "contrast" in clean_r:
        meas = detail_dict.get("contrast_ratio")
        measured = (
            f" (recorded {meas}:1)"
            if isinstance(meas, (int, float)) and not isinstance(meas, bool) and math.isfinite(meas)
            else " and record the actual ratio"
        )
        return (
            f"1. Navigate to '{url_str}'.\n"
            f"2. Inspect '{target}' in browser DevTools.\n"
            f"3. Measure contrast against background{measured}."
        )
    if "trap" in clean_r:
        return (
            f"1. Navigate to '{url_str}'.\n"
            f"2. Tab to '{target}'.\n"
            "3. Attempt forward exit via Tab and reverse exit via Shift+Tab "
            "(focus remains trapped)."
        )
    if "visible" in clean_r:
        review = str(item.get("result") or item.get("status") or "").upper() in {
            "REVIEW",
            "NEEDS_REVIEW",
            "INCONCLUSIVE",
            "NOT_TESTED",
        }
        observation = (
            "Inspect and record the actual visible focus cue in context."
            if review
            else "Observe absence of visible outline, border, or box-shadow indicator."
        )
        return (
            f"1. Navigate to '{url_str}'.\n"
            f"2. Press Tab until '{target}' receives focus.\n"
            f"3. {observation}"
        )
    if "obscured" in clean_r:
        return (
            f"1. Navigate to '{url_str}'.\n"
            f"2. Press Tab until '{target}' receives focus.\n"
            "3. Observe sticky/fixed navigation overlay covering the component "
            "at the current scroll position."
        )
    if "reachable" in clean_r:
        return (
            f"1. Navigate to '{url_str}'.\n"
            "2. Tab sequentially through interactive controls from document start.\n"
            f"3. Observe that focus order bypasses '{target}'."
        )
    if clean_r.startswith("pdf-"):
        from .catalogue import _pdf_component_label

        pdf_label = _pdf_component_label(
            item,
            item.get("finding_detail") or item.get("detail") or {},
            str(item.get("dom_snippet") or item.get("before_code") or ""),
        )
        return (
            f"1. Open '{pdf_label}' in Adobe Acrobat Pro (or its source Word/InDesign document).\n"
            "2. Check File -> Properties (Description / Initial View) and the Tags panel.\n"
            f"3. Verify against WCAG {criterion} ({clean_r}) requirements."
        )
    return (
        f"1. Navigate to '{url_str}'.\n"
        f"2. Inspect '{target}' in DOM.\n"
        f"3. Test against WCAG {criterion} requirements."
    )


def _capture_qualifications(item: dict[str, Any]) -> list[dict[str, Any]]:
    """Expose recorded negative capture qualifications without changing check results."""
    qualifications: dict[str, dict[str, Any]] = {}

    def add(value: dict[str, Any], capture_scope: bool, explicit_reason: Any = None) -> None:
        unavailable = (
            value.get("qualified") is False
            or value.get("pixels_captured") is False
            or capture_scope
            and (
                value.get("usable") is False
                or str(value.get("status") or "").lower()
                in {
                    "unavailable",
                    "failed",
                    "blocked",
                    "timed_out",
                    "error",
                }
            )
        )
        if not unavailable and not explicit_reason:
            return
        reason = str(
            explicit_reason
            or value.get("reason")
            or value.get("failure_reason")
            or value.get("capture_failure_reason")
            or "No capture reason was recorded."
        )
        entry = qualifications.setdefault(reason, {"reason": reason})
        for key in ("method", "blocked_samples", "samples", "limitation", "reason_code"):
            if value.get(key) is not None:
                entry[key] = value[key]

    def visit(value: Any, depth: int = 0, capture_scope: bool = False) -> None:
        if depth > 7:
            return
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                return
        if isinstance(value, list):
            for entry in value:
                visit(entry, depth + 1, capture_scope)
        elif isinstance(value, dict):
            add(value, capture_scope, value.get("capture_failure_reason"))
            for key in (
                "finding_detail",
                "detail",
                "raw_detail",
                "evidence_packet",
                "raw_evidence",
                "screenshot_capture",
                "capture_qualification",
                "observations",
                "occurrences",
            ):
                visit(
                    value.get(key),
                    depth + 1,
                    key in {"screenshot_capture", "capture_qualification"},
                )

    visit(item)
    return list(qualifications.values())


def format_check_detail_table(content: str) -> dict[str, str] | None:
    """Parse raw check_detail JSON into a clean, labelled key-value dictionary."""
    if not content or not content.strip().startswith("{"):
        return None
    try:
        data = json.loads(content)
        if not isinstance(data, dict):
            return None
        res: dict[str, str] = {}
        if data.get("id"):
            res["Rule"] = str(data["id"])
        if data.get("help"):
            res["Requirement"] = str(data["help"])
        elif data.get("title"):
            res["Requirement"] = str(data["title"])
        if data.get("impact"):
            res["Impact"] = str(data["impact"]).capitalize()
        nodes = data.get("nodes") or []
        target_node = data.get("target_node") or (nodes[0] if nodes else {})
        if target_node and isinstance(target_node, dict):
            any_checks = target_node.get("any") or target_node.get("all") or []
            if any_checks and isinstance(any_checks, list):
                msg = any_checks[0].get("message")
                if msg:
                    res["Failure Reason"] = str(msg)
            if target_node.get("target"):
                res["Target"] = ", ".join(str(t) for t in target_node["target"])
        elif data.get("description"):
            res["Description"] = str(data["description"])
        return res if res else None
    except Exception:
        return None


def _verified_evidence_bytes(item: dict[str, Any], data: bytes | None) -> bool:
    """Qualify bytes against the recorded digest before embedding them."""
    expected_hash = item.get("sha256")
    if data and expected_hash and hashlib.sha256(data).hexdigest() != expected_hash:
        item.update(
            data_uri=None,
            evidence_type="note",
            integrity_status="HASH_MISMATCH",
            content="Screenshot unavailable (recorded hash mismatch)",
        )
        return False
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data or b"")) as screenshot:
            screenshot.verify()
    except (OSError, ValueError, TypeError):
        item.update(
            data_uri=None,
            evidence_type="note",
            integrity_status="INVALID_IMAGE",
            content="Screenshot unavailable (invalid image bytes)",
        )
        return False
    item["integrity_status"] = "VERIFIED" if data and expected_hash else "UNKNOWN"
    return True


def _sanitize_structured_check_content(content: str) -> str | None:
    """Parse check JSON before text redaction can corrupt opaque binary fields."""
    if not content.lstrip().startswith(("{", "[")):
        return None
    try:
        parsed = json.loads(content)
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, (dict, list)):
        return None
    return json.dumps(public_check_data(parsed, text_transform=_safe_text))


def _load_evidence(
    conn: sqlite3.Connection,
    finding_id: Any,
    scan_id: int,
    scan_output_dir: str | None,
    *,
    blank_assessments: dict[str, bool] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    """Embed integrity-qualified images without discarding a target's context view."""
    ev_rows = conn.execute(
        "SELECT e.* FROM evidence e WHERE e.finding_id = ? ORDER BY e.id",
        (finding_id,),
    ).fetchall()
    total_count = len(ev_rows)
    if not ev_rows:
        return [], 0

    # Every image keeps its own evidence ID.  Compact text independently; a crop
    # must not displace its context view or another measured occurrence's image.
    selected_rows = []
    text_count = 0

    # First pass: retain every recorded screenshot for exact occurrence binding.
    for row in ev_rows:
        etype = str(row["evidence_type"] or "").lower()
        fpath = str(row["file_path"] or "").lower()
        content = str(row["content"] or "")
        is_img = (
            content.startswith("data:image")
            or "screenshot" in etype
            or fpath.endswith((".png", ".jpg", ".jpeg", ".webp"))
        )
        if is_img:
            selected_rows.append(row)

    # Second pass: select up to 3 informative text items
    for row in ev_rows:
        if row in selected_rows:
            continue
        etype = str(row["evidence_type"] or "").lower()
        fpath = str(row["file_path"] or "").lower()
        content = str(row["content"] or "")
        is_img = (
            content.startswith("data:image")
            or "screenshot" in etype
            or fpath.endswith((".png", ".jpg", ".jpeg", ".webp"))
        )
        if not is_img and text_count < 3:
            selected_rows.append(row)
            text_count += 1
            if text_count >= 3:
                break

    if not selected_rows:
        selected_rows = list(ev_rows[:3])

    from ..crawler.render_quality import is_blank_screenshot_bytes

    def blank_assessment(data: bytes) -> bool:
        # Called only after this row's unchanged digest/image qualification.
        # Share only a byte-derived boolean, never target/image/identity data.
        digest = hashlib.sha256(data).hexdigest()
        if blank_assessments is not None and digest in blank_assessments:
            return blank_assessments[digest]
        result = is_blank_screenshot_bytes(data)
        if blank_assessments is not None and len(blank_assessments) < 2048:
            blank_assessments[digest] = result
        return result

    evidence_list: list[dict[str, Any]] = []
    for evidence in selected_rows:
        ev_dict = _row_dict(evidence)
        content = ev_dict.get("content") or ""
        file_path = ev_dict.get("file_path")
        etype = str(ev_dict.get("evidence_type") or "").lower()
        if not content.startswith("data:image"):
            structured = _sanitize_structured_check_content(content)
            if structured is not None:
                content = structured
            elif "snippet" in etype or "<" in content:
                content = sanitize_html_snippet(content)
            else:
                content = sanitize_text(content)
            ev_dict["content"] = content
            if "detail" in etype or content.startswith("{"):
                tbl = format_check_detail_table(str(evidence["content"] or ""))
                if tbl:
                    ev_dict["table_data"] = tbl
        is_screenshot = (
            "screenshot" in etype
            or content.startswith("data:image")
            or bool(
                file_path and str(file_path).lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
            )
        )

        raw_bytes: bytes | None = None

        if content.startswith("data:image"):
            if ";base64," in content:
                with contextlib.suppress(Exception):
                    raw_bytes = base64.b64decode(content.split(";base64,", 1)[1])
            if not _verified_evidence_bytes(ev_dict, raw_bytes):
                evidence_list.append(ev_dict)
                continue
            if (
                raw_bytes
                and etype not in {"screenshot_crop", "element_screenshot"}
                and blank_assessment(raw_bytes)
            ):
                ev_dict["data_uri"] = None
                ev_dict["evidence_type"] = "note"
                ev_dict["content"] = "Screenshot unavailable (blank render)"
                evidence_list.append(ev_dict)
                continue
            ev_dict["data_uri"] = content
        else:
            if file_path:
                p = Path(file_path)
                if not p.is_file() and scan_output_dir:
                    for alt in (
                        Path(scan_output_dir) / p.name,
                        Path(scan_output_dir) / str(scan_id) / p.name,
                    ):
                        if alt.is_file():
                            p = alt
                            break
                mime = _IMAGE_MIME.get(p.suffix.lower())
                if p.is_file() and mime:
                    with contextlib.suppress(OSError):
                        raw_bytes = p.read_bytes()

                    if not _verified_evidence_bytes(ev_dict, raw_bytes):
                        evidence_list.append(ev_dict)
                        continue

                    if (
                        is_screenshot
                        and raw_bytes
                        and etype not in {"screenshot_crop", "element_screenshot"}
                        and blank_assessment(raw_bytes)
                    ):
                        ev_dict["data_uri"] = None
                        ev_dict["evidence_type"] = "note"
                        ev_dict["content"] = "Screenshot unavailable (blank render)"
                        evidence_list.append(ev_dict)
                        continue

                    if raw_bytes:
                        b64 = base64.b64encode(raw_bytes).decode("ascii")
                        ev_dict["data_uri"] = f"data:{mime};base64,{b64}"
                    else:
                        ev_dict["data_uri"] = None
                        ev_dict["evidence_type"] = "note"
                        ev_dict["content"] = "Screenshot unavailable (blank render)"
                elif is_screenshot:
                    ev_dict["file_path"] = file_path
                    ev_dict["data_uri"] = None
        evidence_list.append(ev_dict)
    return evidence_list, total_count


def _enrich_report_occurrences(
    conn: sqlite3.Connection, item: dict[str, Any], evidence: list[dict[str, Any]]
) -> None:
    """Refresh only each occurrence's own execution and evidence for presentation.

    Packets are written after initial occurrence creation.  Reading the related
    check supplies that capture qualification without copying a representative
    element's measurements or pixels onto another target.  Nothing is persisted.
    """
    by_id = {str(entry.get("id")): entry for entry in evidence if entry.get("id") is not None}
    for entry in item.get("all_evidence") or []:
        if entry.get("evidence_type") != "screenshot_target_metadata":
            continue
        try:
            metadata = json.loads(entry.get("content") or "{}")
        except (ValueError, TypeError):
            continue
        if not isinstance(metadata, dict):
            continue
        for image in metadata.get("images") or []:
            if not isinstance(image, dict):
                continue
            target = by_id.get(str(image.get("evidence_id")))
            if target is not None and target.get("page_id") == str(entry.get("page_id")):
                target["metadata"] = metadata
    item["all_evidence"] = [
        {**entry, **by_id.get(str(entry.get("id")), {})}
        for entry in item.get("all_evidence") or []
    ]
    for occurrence in item.get("occurrences") or []:
        occurrence["evidence"] = [
            {**entry, **by_id.get(str(entry.get("id")), {})}
            for entry in occurrence.get("evidence") or []
        ]
        occurrence["screenshots"] = [
            entry for entry in occurrence["evidence"] if entry.get("data_uri")
        ]
        check_id = occurrence.get("check_result_id")
        if not check_id:
            continue
        row = conn.execute(
            "SELECT page_id,rule_id,detail FROM check_results WHERE id=?", (check_id,)
        ).fetchone()
        if not row or row["page_id"] != occurrence.get("page_id"):
            continue
        if row["rule_id"] != occurrence.get("rule_id"):
            continue
        try:
            refreshed = json.loads(row["detail"] or "{}")
        except (ValueError, TypeError):
            continue
        if not isinstance(refreshed, dict):
            continue
        selector = str(occurrence.get("selector") or "")
        recorded_selector = refreshed.get("selector") or refreshed.get("stable_locator")
        # Aggregate checks can record several focus targets.  Their one packet
        # is not proof of every member.  Refresh only an exact recorded selector.
        if not isinstance(recorded_selector, str) or recorded_selector != selector:
            continue
        prior = occurrence.get("detail") or {}
        prior = prior if isinstance(prior, dict) else {}
        occurrence["detail"] = {**prior, **refreshed}


def build_finding_presentation(item: dict[str, Any]) -> dict[str, Any]:
    """Generate title, severity, observed values, and fix text from a single source object."""
    lifecycle = get_finding_lifecycle(item)
    rule_id = str(item.get("rule_id") or item.get("cr_rule_id") or "")
    item["rule_id"] = rule_id
    selector = str(item.get("selector") or "").strip()
    raw_detail = item.get("detail") or {}
    try:
        raw_detail = json.loads(raw_detail) if isinstance(raw_detail, str) else raw_detail
    except (ValueError, TypeError):
        raw_detail = {}
    supported_target = (
        not isinstance(raw_detail, dict) or raw_detail.get("selector_supported") is not False
    )
    if supported_target and selector.lower() in {"component", "element", ""}:
        extracted = _extract_selector_from_html(
            str(item.get("dom_snippet") or item.get("html") or item.get("before_code") or "")
        )
        selector = extracted or (
            ":root"
            if rule_id in {"reflow", "bypass", "page-title", "document-title", "page-language"}
            else "body"
        )
    item["selector"] = selector
    criterion = str(item.get("wcag_criterion") or "")

    # Older inline-link checks described a contrast ratio alone as sufficient.
    # Keep the stored check unchanged and avoid treating it as a large-text rule.
    if rule_id == "color-alone" and re.fullmatch(
        r"Underline or 3(?:\.0+)?:1 contrast with surrounding text\.?",
        str(item.get("expected_condition") or "").strip(), re.I,
    ):
        item["expected_condition"] = (
            "Distinguish inline links from surrounding text with a persistent "
            "non-colour cue, such as an underline."
        )

    # 1. Observed values & normalized detail from the single source object
    detail_dict = _normalize_finding_detail(item)
    item["finding_detail"] = detail_dict
    from .catalogue import shorten_selector_for_display

    raw_snippet = str(
        item.get("dom_snippet") or item.get("html") or item.get("before_code") or ""
    )
    item["display_selector"] = shorten_selector_for_display(
        selector,
        dom_snippet=raw_snippet,
        detail=detail_dict,
        rule_id=rule_id,
    )
    item["capture_qualifications"] = _capture_qualifications(item)
    observed = str(item.get("observed_condition") or "")
    if "contrast" in rule_id.lower():
        fg = detail_dict.get("fg_color")
        bg = detail_dict.get("bg_color")
        ratio = detail_dict.get("contrast_ratio")
        if fg and bg and ratio and (not observed or "Measured contrast ratio" not in observed):
            observed = f"Measured contrast ratio {ratio}:1 (fg: {fg}, bg: {bg})."
        from ..decision.severity_rubric import describe_actual_defect

        item["original_description"] = item.get("description")
        item["description"] = describe_actual_defect(rule_id, selector, detail=detail_dict)
    elif rule_id == "color-alone":
        from ..decision.severity_rubric import describe_actual_defect

        item["original_description"] = item.get("description")
        item["description"] = describe_actual_defect(
            rule_id,
            selector,
            str(item.get("dom_snippet") or item.get("html") or item.get("before_code") or ""),
            detail_dict,
        )
    elif rule_id.startswith("pdf-"):
        from ..decision.severity_rubric import describe_actual_defect

        item["original_description"] = item.get("description")
        item["description"] = describe_actual_defect(
            rule_id,
            item["display_selector"],
            str(item.get("dom_snippet") or item.get("html") or item.get("before_code") or ""),
            detail_dict,
        )
    if observed:
        item["observed_condition"] = observed

    # 2. Fix text from the same source object
    from ..checks._common import truncate_html_at_tag_boundary
    from ..remediation.templates import generate_rule_fix

    snippet_val = str(item.get("dom_snippet") or item.get("html") or item.get("before_code") or "")
    snippet_val = truncate_html_at_tag_boundary(snippet_val, max_length=400)
    item["dom_snippet"] = snippet_val
    item["before_code"] = snippet_val

    rule_fix = generate_rule_fix(
        rule_id=rule_id,
        selector=selector,
        dom_snippet=snippet_val,
        detail=detail_dict,
        page_url=str(item.get("url") or ""),
    )
    rec = rule_fix.recommended_change
    after = rule_fix.after_code
    verif = rule_fix.validation_criteria

    if rule_id == "consistent-help":
        item["recommendation"] = rec
        item["after_code"] = ""
    elif (
        rule_id == "form-field-multiple-labels"
        and detail_dict.get("root_cause_mechanism") == "missing_control_name"
    ):
        # Historical records used a broad rule ID even for unnamed controls.
        item["description"] = rule_fix.root_cause
        item["recommendation"] = rec
        item["after_code"] = ""

    if rule_id in {"image-alt", "alt-text-quality"}:
        from ..decision.severity_rubric import describe_actual_defect
        from ..remediation.image_purpose import ImageContext

        # Saved prose and temporary previews may have guessed a function from a filename.
        # Refresh the report projection only. Retain raw checks and live rescans.
        item["title"] = "Check the image alternative"
        item["description"] = describe_actual_defect(rule_id, selector, snippet_val, detail_dict)
        item["observed_condition"] = ImageContext(snippet_val).observation
        item["recommendation"] = rec
        item["after_code"] = after
        previous = item.get("remediation_verification")
        try:
            parsed = json.loads(previous) if isinstance(previous, str) else previous
        except ValueError:
            parsed = None
        if isinstance(parsed, dict) and parsed.get("verification_scope") == "live_target_rescan":
            item["rescan_observation"] = parsed
        item["remediation_verification"] = " ".join(verif)
        if item.get("occurrences"):
            refreshed = []
            for location in item["occurrences"]:
                if (location.get("rule_id") or rule_id) in {"image-alt", "alt-text-quality"}:
                    local_fix = generate_rule_fix(
                        location.get("rule_id") or rule_id,
                        str(location.get("selector") or ""),
                        str(location.get("html") or location.get("dom_snippet") or ""),
                        location.get("detail") if isinstance(location.get("detail"), dict) else {},
                    )
                    location = {
                        **location, "recommendation": local_fix.recommended_change,
                        "observed_condition": ImageContext(local_fix.before_code).observation,
                    }
                refreshed.append(location)
            item["occurrences"] = refreshed

    existing_rec = str(item.get("recommendation") or "")
    needs_rec_override = (
        not existing_rec
        or "Ensure component is navigable via Tab without trapping focus" in existing_rec
        or (detail_dict.get("required_ratio") == 3.0 and "4.5:1" in existing_rec)
        or ("foreground text" in existing_rec and bool(detail_dict.get("fg_color")))
        or "accessible-fix" in existing_rec
        or "Once the HTML" in existing_rec
        or "WCAG 2.1" in existing_rec
        or "```" in existing_rec
        or "aria-label=" in existing_rec
        or rule_id
        in {
            "keyboard-reachable",
            "select-name",
            "link-name",
            "color-contrast",
            "color-contrast-enhanced",
            "contextual-contrast",
            "target-size",
        }
    )
    if needs_rec_override:
        item["recommendation"] = rec

    if (
        not item.get("after_code")
        or "Update element in source" in str(item.get("after_code"))
        or "source component/template" in str(item.get("after_code"))
        or "accessible-fix" in str(item.get("after_code"))
        or "<!--" in str(item.get("after_code"))
        or "```" in str(item.get("after_code"))
        or rule_id
        in {
            "keyboard-reachable",
            "select-name",
            "link-name",
            "color-contrast",
            "color-contrast-enhanced",
            "contextual-contrast",
            "target-size",
        }
    ):
        item["after_code"] = after

    verif_val = item.get("remediation_verification")
    item["preview_verification"] = None
    if isinstance(verif_val, str) and verif_val.startswith("{"):
        try:
            parsed_v = json.loads(verif_val)
            if isinstance(parsed_v, dict):
                if parsed_v.get("verification_scope") == "live_target_rescan":
                    item["rescan_observation"] = parsed_v
                elif (
                    parsed_v.get("validation_scope") == "browser_snapshot"
                    or parsed_v.get("source_applied") is False
                ):
                    item["preview_verification"] = {
                        **parsed_v,
                        "scope": "temporary_browser_preview",
                    }
                else:
                    item["legacy_verification_observation"] = {**parsed_v, "scope": "UNKNOWN"}
                if parsed_v.get("details"):
                    item["remediation_verification"] = parsed_v["details"]
        except Exception:
            pass
    elif not verif_val or isinstance(verif_val, list):
        item["remediation_verification"] = " • ".join(verif)

    # A prior attribute-only preview cannot validate a scripted destination,
    # forced focus loss or a missing label association. Keep the stored evidence
    # and any actual rescan observation separate from the current repair advice.
    if (
        rule_id in {"keyboard-reachable", "link-name", "select-name"}
        and not after and item.get("preview_verification")
    ):
        item["preview_verification"] = None
        item["remediation_verification"] = (
            "Review required. An earlier browser preview does not verify this manual repair."
        )

    rec_text = str(item.get("recommendation") or "")
    if "to satisfy" in rec_text and "Review '" in rec_text:
        from ..remediation.templates import get_rule_specific_manual_sentence

        act_sent = get_rule_specific_manual_sentence(
            rule_id, selector=selector, criterion=criterion, detail=detail_dict
        )
        rec_text = f"Manual fix required: {act_sent}."
        item["recommendation"] = rec_text

    if rec_text.startswith("Manual fix required"):
        item["after_code"] = ""
    item.update(lifecycle)

    if detail_dict.get("duplicate_title_proposals") and not item.get("duplicate_title_proposals"):
        item["duplicate_title_proposals"] = detail_dict["duplicate_title_proposals"]

    item["recommendation"] = _clean_text(item["recommendation"],
                                         protected=(selector, str(item.get("url") or "")))
    item["after_code"] = _clean_text(item["after_code"], source=True)
    item["before_code"] = _clean_text(item.get("before_code") or "", source=True)
    desc = _clean_text(item.get("description") or "",
                       protected=(selector, str(item.get("url") or "")))
    has_proposals = (
        item.get("duplicate_title_proposals")
        or "Proposed unique page titles:" in desc
        or "| Page URL |" in desc
    )
    if has_proposals:
        desc = re.split(
            r"(?:Proposed unique page titles:|\n\| Page URL|\| Page URL)",
            desc,
        )[0].strip()

    # Take every (affects N URLs) from one PageSet source (no double counts)
    desc = re.sub(r"\s*\(affects\s+\d+\s+URLs?\)", "", desc).strip()
    urls_list = item.get("affected_urls_list") or []
    from ..url_utils import sanitize_url

    unique_urls = {sanitize_url(u) for u in urls_list if u and sanitize_url(u) != "Cross-page"}
    if not unique_urls and item.get("url") and sanitize_url(item["url"]) != "Cross-page":
        unique_urls.add(sanitize_url(item["url"]))

    cnt = len(unique_urls)
    if cnt > 1:
        aff_str = f"affects {cnt} URLs"
        desc = f"{desc} ({aff_str})" if desc else aff_str
    item["description"] = desc
    item["remediation_verification"] = _clean_text(item["remediation_verification"])

    item["reproduction_steps"] = _reproduction_steps(
        item, detail_dict, rule_id, selector, criterion
    )

    # 3. Title from the same source object
    if not item.get("title") or item["title"] == rule_id:
        item["title"] = detail_dict.get("title") or rule_id

    # 4. Severity explanation & rubric from the same source object
    from ..decision.severity_rubric import evaluate_element_rubric

    detail_dict.setdefault("status", item.get("status"))
    detail_dict.setdefault("result", item.get("result"))

    rubric_prio, rubric_sev, factors = evaluate_element_rubric(
        rule_id=rule_id,
        element_html=snippet_val,
        selector=selector,
        finding_data=item,
        proposal=item.get("severity_proposal") or detail_dict,
        page_count=len(item.get("affected_urls_list") or []),
    )
    item["priority"] = rubric_prio
    item["severity"] = rubric_sev
    item["rubric_factors"] = factors

    is_review_finding = (
        item.get("status") in {"NEEDS_REVIEW", "REVIEW"}
        or item.get("result") in {"NEEDS_REVIEW", "REVIEW"}
        or rule_id
        in {"unique-page-title", "pdf-embedded-lang-parts", "pdf-viewer-controls-obscured"}
    )
    rationale_text = factors.get("rationale", "")
    if is_review_finding:
        rationale_text = re.sub(r"\bfails\b", "flagged for review under", rationale_text)

    item["severity_rationale"] = (
        f"Priority {rubric_prio} ({rubric_sev}) — {rationale_text} "
        f"(Rubric factors: blocks_task={factors['blocks_task']}, "
        f"affects={factors['affects_assistive_tech']}, "
        f"critical_flow={factors['on_critical_flow']})."
    )

    return item


def _finding_data(
    conn: sqlite3.Connection,
    scan_id: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Load findings, inconclusive checks, and likely false positives with context."""
    # Bounded to this one export load; no process/global or cross-report state.
    blank_assessments: dict[str, bool] = {}
    findings: list[dict[str, Any]] = []
    likely_false_positives: list[dict[str, Any]] = []
    rows = conn.execute(
        """
        SELECT * FROM (
            SELECT f.*, cr.result, cr.confidence AS check_confidence,
                   cr.detail, cr.rule_id AS cr_rule_id, p.url
            FROM findings f
            JOIN check_results cr ON cr.id = f.check_result_id
            JOIN pages p ON p.id = cr.page_id
            WHERE p.scan_id = ?
              AND (
                  cr.result IN ('FAIL', 'NEEDS_REVIEW')
                  OR f.status IN ('OPEN', 'REVIEW', 'NEEDS_REVIEW', 'LIKELY_FALSE_POSITIVE')
                  OR f.triage_verdict = 'likely_false_positive'
              )
            UNION ALL
            SELECT f.*, scr.result, scr.confidence AS check_confidence,
                   scr.detail, scr.rule_id AS cr_rule_id,
                   'Cross-page' AS url
            FROM findings f
            JOIN scan_check_results scr ON scr.id = f.scan_check_result_id
            WHERE scr.scan_id = ?
              AND (
                  scr.result IN ('FAIL', 'NEEDS_REVIEW')
                  OR f.status IN ('OPEN', 'REVIEW', 'NEEDS_REVIEW', 'LIKELY_FALSE_POSITIVE')
                  OR f.triage_verdict = 'likely_false_positive'
              )
        )
        ORDER BY CASE severity
          WHEN 'CRITICAL' THEN 1 WHEN 'HIGH' THEN 2
          WHEN 'MEDIUM' THEN 3 WHEN 'LOW' THEN 4 ELSE 5 END,
          public_id
        """,
        (scan_id, scan_id),
    ).fetchall()
    scan_row = conn.execute("SELECT output_dir FROM scans WHERE id = ?", (scan_id,)).fetchone()
    scan_output_dir = (
        (scan_row["output_dir"] if isinstance(scan_row, sqlite3.Row) else scan_row[0])
        if scan_row
        else None
    )

    for row in rows:
        item = _row_dict(row)
        if not item.get("rule_id") and item.get("cr_rule_id"):
            item["rule_id"] = item["cr_rule_id"]

        # Parse affected_urls list
        urls_raw = item.get("affected_urls")
        affected_list: list[str] = []
        if urls_raw:
            try:
                parsed_urls = json.loads(urls_raw)
                if isinstance(parsed_urls, list):
                    affected_list = [str(u) for u in parsed_urls]
                elif isinstance(parsed_urls, str):
                    affected_list = [parsed_urls]
            except (ValueError, TypeError):
                affected_list = [urls_raw]
        if not affected_list and item.get("url"):
            affected_list = [str(item["url"])]
        item["affected_urls_list"] = affected_list

        if str(item.get("rule_id") or item.get("cr_rule_id") or "") == "focus-visible":
            occurrence_rows = conn.execute(
                """
                SELECT e.content, p.url FROM evidence e
                LEFT JOIN pages p ON p.id = e.page_id
                WHERE e.finding_id = ? AND e.evidence_type = 'check_detail'
                ORDER BY e.id
                """,
                (row["id"],),
            ).fetchall()
            tested_pages: set[str] = set()
            tested_elements: set[tuple[str, str]] = set()
            focus_occurrences: set[tuple[str, str]] = set()
            for occurrence_row in occurrence_rows:
                try:
                    occurrence_detail = json.loads(occurrence_row["content"] or "{}")
                except (ValueError, TypeError):
                    continue
                fallback_url = str(occurrence_row["url"] or "")
                tested_pages.update(
                    str(url) for url in occurrence_detail.get("pages_tested", []) if url
                )
                if not occurrence_detail.get("pages_tested") and fallback_url:
                    tested_pages.add(fallback_url)
                for entry in occurrence_detail.get("tested_elements", []):
                    url = str(entry.get("page_url") or fallback_url)
                    locator = str(entry.get("locator") or entry.get("selector") or "")
                    if url and locator:
                        tested_elements.add((url, locator))
                if not occurrence_detail.get("tested_elements") and fallback_url:
                    for transition in occurrence_detail.get("transitions", []):
                        locator = str(transition.get("selector") or "")
                        if locator:
                            tested_elements.add((fallback_url, locator))
                for entry in occurrence_detail.get("focus_occurrences", []):
                    url = str(entry.get("page_url") or fallback_url)
                    locator = str(entry.get("locator") or entry.get("selector") or "")
                    if url and locator:
                        focus_occurrences.add((url, locator))
                if not occurrence_detail.get("focus_occurrences") and fallback_url:
                    for selector_value in occurrence_detail.get("elements", []):
                        if selector_value:
                            focus_occurrences.add((fallback_url, str(selector_value)))
            item["tested_pages"] = sorted(tested_pages)
            item["tested_page_count"] = len(tested_pages)
            item["tested_element_count"] = len(tested_elements)
            item["focus_occurrence_count"] = len(focus_occurrences)
            item["focus_occurrences"] = [
                {"page_url": url, "locator": locator} for url, locator in sorted(focus_occurrences)
            ]
            if focus_occurrences:
                item["occurrence_count"] = len(focus_occurrences)

        if item.get("detail"):
            try:
                detail_dict = json.loads(item["detail"])
                if isinstance(detail_dict, dict):
                    for k in (
                        "pixels_captured",
                        "capture_method",
                        "capture_failure_reason",
                        "byte_size",
                        "is_non_blank",
                        "vision_triage",
                        "ai_classification",
                        "ai_reason",
                        "ai_status",
                        "ai_error",
                        "duplicate_title_proposals",
                    ):
                        if k in detail_dict and item.get(k) is None:
                            item[k] = detail_dict[k]
            except Exception:
                pass

        evidence_list, total_ev_count = _load_evidence(
            conn, row["id"], scan_id, scan_output_dir, blank_assessments=blank_assessments
        )
        item["evidence"] = evidence_list
        item["total_evidence_count"] = total_ev_count
        item.update(load_finding_occurrence_data(conn, row["id"]))
        _enrich_report_occurrences(conn, item, evidence_list)

        item = build_finding_presentation(item)
        if str(item.get("rule_id") or "").startswith("pdf-"):
            from ..checks.pdf_checker import load_pdf_finding_scope

            item.update(load_pdf_finding_scope(conn, scan_id, str(item["rule_id"]), row["id"]))
        item["evidence"] = evidence_list

        status_val = str(item.get("status") or "").upper()
        triage_verdict = str(item.get("triage_verdict") or "").lower()
        canonical = item.get("finding_status")
        if canonical == "FALSE_POSITIVE" or (
            not canonical
            and (status_val == "LIKELY_FALSE_POSITIVE" or triage_verdict == "likely_false_positive")
        ):
            likely_false_positives.append(item)
        else:
            findings.append(item)

    # Filter out findings failing quality gate and merge duplicates
    merged_items = merge_same_element_duplicates(findings)
    final_findings: list[dict[str, Any]] = []
    for f in merged_items:
        valid, _ = validate_finding_quality(f)
        if not valid:
            f["quality_warning"] = (
                "The original finding is retained, but its presentation/evidence needs review."
            )
        final_findings.append(f)
    findings = group_findings_by_root_cause(final_findings)

    # 3. Determinism: sort findings by (priority, criterion, rule, url, selector)
    def _finding_sort_key(f: dict[str, Any]) -> tuple[Any, ...]:
        prio_map = {"P1": 1, "P2": 2, "P3": 3, "P4": 4}
        prio = prio_map.get(str(f.get("priority") or "").upper(), 99)
        crit_str = str(f.get("wcag_criterion") or f.get("criterion") or "")
        crit_parts = tuple(int(p) if p.isdigit() else p for p in crit_str.split(".") if p)
        rule = str(f.get("rule_id") or f.get("cr_rule_id") or "")
        url = str(f.get("url") or "")
        sel = str(f.get("selector") or "")
        return (prio, crit_parts, rule, url, sel)

    findings.sort(key=_finding_sort_key)

    for f in findings:
        f["capture_qualifications"] = _capture_qualifications(f)
        f["id"] = f.get("public_id") or str(f.get("id"))
        in_scope_raw = f.get("in_scope")
        if in_scope_raw is None:
            f["in_scope"] = True
        elif isinstance(in_scope_raw, str):
            f["in_scope"] = in_scope_raw.lower() in ("1", "true", "yes")
        else:
            f["in_scope"] = bool(in_scope_raw)

        j_raw = f.get("journeys")
        j_list: list[str] = []
        if j_raw:
            try:
                parsed_j = json.loads(j_raw) if isinstance(j_raw, str) else j_raw
                if isinstance(parsed_j, list):
                    j_list = [str(x) for x in parsed_j]
                elif parsed_j:
                    j_list = [str(parsed_j)]
            except Exception:
                j_list = [str(j_raw)]
        if not j_list:
            j_list = [] if f["in_scope"] else ["unscoped"]
        f["journeys"] = j_list
        f["journey"] = ", ".join(j_list) if j_list else ("unscoped" if not f["in_scope"] else "")
        # A deterministic certainty marker is not a calibrated model probability.
        conf_val = f.get("confidence") or f.get("triage_confidence")
        if conf_val is not None:
            try:
                f_conf = float(conf_val)
                if f_conf >= 1.0:
                    f["recorded_confidence"] = f_conf
                    f["confidence"] = None
                    f["triage_confidence"] = None
                    f["confidence_basis"] = "Uncalibrated certainty marker; no probability claimed."
                else:
                    f["support_level"] = "MEDIUM" if f_conf >= 0.7 else "LOW"
            except (ValueError, TypeError):
                pass
        if "url" in f and f["url"]:
            f["url"] = sanitize_url(f["url"])
        if "affected_urls_list" in f and f["affected_urls_list"]:
            f["affected_urls_list"] = [sanitize_url(u) for u in f["affected_urls_list"]]
        for occ in f.get("occurrences", []):
            if "page_url" in occ and occ["page_url"]:
                occ["page_url"] = sanitize_url(occ["page_url"])
        if "finding_detail" in f and isinstance(f["finding_detail"], dict):
            ep = f["finding_detail"].get("evidence_packet")
            if isinstance(ep, dict) and ep.get("page_url"):
                ep["page_url"] = sanitize_url(ep["page_url"])
        if "detail" in f and isinstance(f["detail"], str):
            with contextlib.suppress(Exception):
                det = json.loads(f["detail"])
                if isinstance(det, dict):
                    ep = det.get("evidence_packet")
                    if isinstance(ep, dict) and ep.get("page_url"):
                        ep["page_url"] = sanitize_url(ep["page_url"])
                    if det.get("page_url"):
                        det["page_url"] = sanitize_url(det["page_url"])
                    if "pixels_captured" in det:
                        f["pixels_captured"] = det["pixels_captured"]
                    if "capture_method" in det:
                        f["capture_method"] = det["capture_method"]
                    if "capture_failure_reason" in det:
                        f["capture_failure_reason"] = det["capture_failure_reason"]
                    f["detail"] = json.dumps(det)
        elif "detail" in f and isinstance(f["detail"], dict):
            ep = f["detail"].get("evidence_packet")
            if isinstance(ep, dict) and ep.get("page_url"):
                ep["page_url"] = sanitize_url(ep["page_url"])
            if f["detail"].get("page_url"):
                f["detail"]["page_url"] = sanitize_url(f["detail"]["page_url"])
            if "pixels_captured" in f["detail"]:
                f["pixels_captured"] = f["detail"]["pixels_captured"]
            if "capture_method" in f["detail"]:
                f["capture_method"] = f["detail"]["capture_method"]
            if "capture_failure_reason" in f["detail"]:
                f["capture_failure_reason"] = f["detail"]["capture_failure_reason"]
        for k in (
            "title",
            "description",
            "observed_condition",
            "expected_condition",
            "recommendation",
        ):
            if k in f and f[k]:
                f[k] = sanitize_text(f[k])
        for k in ("before_code", "after_code", "dom_snippet", "html"):
            if k in f and f[k]:
                f[k] = sanitize_html_snippet(f[k])

    final_fps: list[dict[str, Any]] = []
    for fp in likely_false_positives:
        reason_str = str(fp.get("triage_reason") or fp.get("description") or "")
        is_code_rule = (
            fp.get("source") == "code-rule"
            or fp.get("triage_source") == "code-rule"
            or "Skipped color-alone" in reason_str
            or "meets WCAG G183" in reason_str
            or "Skip link intentionally" in reason_str
            or (fp.get("model_name") is None and fp.get("triage_model") is None)
        )
        if is_code_rule:
            fp["source"] = "code-rule"
            fp["triage_model"] = None
            fp["triage_confidence"] = None
        else:
            fp["source"] = "ai-triage"
            fp["triage_model"] = fp.get("model_name") or fp.get("triage_model")
            try:
                conf = fp.get("triage_confidence") or fp.get("confidence")
                value = float(conf) if conf is not None else None
                fp["triage_confidence"] = value if value is not None and 0 <= value < 1 else None
            except (ValueError, TypeError):
                fp["triage_confidence"] = None
            fp["support_level"] = (
                "UNRECORDED"
                if fp["triage_confidence"] is None
                else "MEDIUM"
                if fp["triage_confidence"] >= 0.7
                else "LOW"
            )

        fp["rule_id"] = fp.get("rule_id") or fp.get("cr_rule_id")
        fp["url"] = fp.get("url") or fp.get("page_url") or "Cross-page"
        fp["triage_verdict"] = fp.get("triage_verdict") or "likely_false_positive"
        fp["triage_reason"] = (
            fp.get("triage_reason")
            or fp.get("description")
            or "No triage explanation was recorded; review the retained evidence."
        )
        final_fps.append(fp)
    likely_false_positives = final_fps

    inconclusive_grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in conn.execute(
        """
        SELECT * FROM (
            SELECT cr.*, p.url
            FROM check_results cr JOIN pages p ON p.id = cr.page_id
            WHERE p.scan_id = ? AND cr.result IN ('INCONCLUSIVE', 'NEEDS_REVIEW')
            UNION ALL
            SELECT scr.*, 'Cross-page' AS url
            FROM scan_check_results scr
            WHERE scr.scan_id = ? AND scr.result IN ('INCONCLUSIVE', 'NEEDS_REVIEW')
        )
        ORDER BY rule_id
        """,
        (scan_id, scan_id),
    ).fetchall():
        item = _row_dict(row)
        detail_raw = item.get("detail")
        if detail_raw:
            try:
                parsed = json.loads(detail_raw)
                if isinstance(parsed, dict):
                    item["raw_detail"] = parsed
                    desc = str(
                        parsed.get("help")
                        or parsed.get("description")
                        or parsed.get("message")
                        or ""
                    )
                    if desc:
                        item["detail"] = desc
                    elif "nodes" in parsed:
                        count = len(parsed.get("nodes", []))
                        item["detail"] = f"Requires verification ({count} element(s) flagged)"

                    for k in (
                        "is_ai_draft",
                        "label",
                        "human_check",
                        "observations",
                        "ai_classification",
                        "ai_reason",
                        "suggested_alt",
                        "screenshot_crop_b64",
                        "pixels_captured",
                        "capture_method",
                        "capture_failure_reason",
                    ):
                        if k in parsed:
                            item[k] = parsed[k]
            except (ValueError, TypeError):
                if len(str(detail_raw)) > 200:
                    item["detail"] = str(detail_raw)[:200] + "..."

        conf = item.get("confidence")
        if conf is None or str(conf).strip() in {"", "None"}:
            item["confidence_display"] = "n/a (deterministic)"
        else:
            try:
                conf_val = float(conf)
                if conf_val >= 1.0:
                    item["confidence_display"] = "n/a (uncalibrated certainty marker)"
                else:
                    item["confidence_display"] = f"{conf_val:.2f}"
            except (ValueError, TypeError):
                item["confidence_display"] = str(conf)

        # Group genuinely equivalent items by rule, criterion, and root cause/source
        rule_id = str(item.get("rule_id") or "")
        crit = str(item.get("criterion") or "")
        desc_val = str(item.get("detail") or "")
        norm_desc = re.sub(r"\(\d+x\d+\)", "(dimensions)", desc_val)
        norm_desc = re.sub(r"\b\d+\b", "N", norm_desc)
        norm_desc = " ".join(norm_desc.split())[:80]
        g_key = (crit, rule_id, norm_desc)
        recorded_urls = recorded_page_urls(item)
        item["occurrences"] = [review_occurrence(item)]
        if g_key in inconclusive_grouped:
            update_review_occurrences(inconclusive_grouped[g_key], item)
            inconclusive_grouped[g_key]["occurrence_count"] += 1
            urls = inconclusive_grouped[g_key].setdefault("page_urls", [])
            for url in recorded_urls:
                if url not in urls:
                    urls.append(url)
            inconclusive_grouped[g_key]["page_count"] = recorded_page_count(
                inconclusive_grouped[g_key]
            )
        else:
            update_review_occurrences(item, item)
            item["occurrence_count"] = 1
            item["page_urls"] = recorded_urls
            item["page_count"] = recorded_page_count(item)
            inconclusive_grouped[g_key] = item

    for item in inconclusive_grouped.values():
        if "url" in item and item["url"]:
            item["url"] = sanitize_url(item["url"])
        if "page_urls" in item and item["page_urls"]:
            item["page_urls"] = [sanitize_url(u) for u in item["page_urls"]]
        if "detail" in item and item["detail"]:
            structured = _sanitize_structured_check_content(item["detail"])
            item["detail"] = structured if structured is not None else sanitize_text(item["detail"])

    manual_reviews: list[dict[str, Any]] = []
    # Legacy review IDs have no scan/evidence binding. Keep their records intact,
    # but do not apply a decision from another audit to a matching rule/public ID.
    # New reviews use append-only, finding-bound ai_advisory_review evidence.

    return findings, list(inconclusive_grouped.values()), likely_false_positives, manual_reviews


def build_executive_summary(
    findings: list[dict[str, Any]],
    matrix: list[dict[str, Any]],
    inconclusive: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Generate executive summary metrics derived strictly from findings and 55-criterion matrix."""
    severity = Counter(item.get("severity") or "UNKNOWN" for item in findings)
    priority = Counter(item.get("priority") or "P4" for item in findings)
    principles = Counter(
        _PRINCIPLES.get(str(item.get("wcag_criterion", "")).split(".", 1)[0], "Other")
        for item in findings
    )
    total_occurrences = sum(int(item.get("occurrence_count") or 1) for item in findings)
    inconclusive_count = len(inconclusive) if inconclusive is not None else 0

    summary_data = {
        "finding_count": len(findings),
        "total_occurrences": total_occurrences,
        "inconclusive_count": inconclusive_count,
        "severity": sorted(severity.items()),
        "priority": sorted(priority.items()),
        "principles": sorted(principles.items()),
    }

    cov_counts = matrix_counts(matrix)
    total_criteria = len(matrix)
    tested_automated = cov_counts.get("TESTED_AUTOMATED", 0)
    tested_partial = cov_counts.get("TESTED_PARTIAL", 0)
    pure_manual = cov_counts.get("NEEDS_MANUAL_REVIEW", 0)
    criteria_evaluated = tested_automated + tested_partial
    automation_pct = (criteria_evaluated / total_criteria * 100.0) if total_criteria > 0 else 0.0

    capability_counts = Counter(item.get("capability", "MANUAL") for item in matrix)
    execution_counts = Counter(item.get("execution_status", "NOT_EXECUTED") for item in matrix)
    outcome_counts = Counter(item.get("audit_outcome", "NOT_TESTED") for item in matrix)

    criterion_pass = outcome_counts.get("PASS", 0)
    criterion_fail = outcome_counts.get("FAIL", 0)
    criterion_review = outcome_counts.get("NEEDS_REVIEW", 0)
    criterion_na = outcome_counts.get("NOT_APPLICABLE", 0)
    criterion_not_tested = outcome_counts.get("NOT_TESTED", 0)
    criterion_denominator = criterion_pass + criterion_fail + criterion_review
    criterion_pass_rate = (
        (criterion_pass / criterion_denominator) if criterion_denominator > 0 else 0.0
    )

    import statistics

    pass_items = [item for item in matrix if item.get("audit_outcome") == "PASS"]
    pass_pages = [
        int(item.get("pages_checked", item.get("pages_executed")) or 0) for item in pass_items
    ]
    median_pass_pages = int(round(statistics.median(pass_pages))) if pass_pages else 0
    page_unit = "page" if median_pass_pages == 1 else "pages"
    pass_headline = (
        f"{len(pass_items)} criteria PASS on the pages where they ran "
        f"(median {median_pass_pages} {page_unit}; parsed documents counted separately)"
    )

    criterion_metrics = {
        "pass_count": criterion_pass,
        "fail_count": criterion_fail,
        "review_count": criterion_review,
        "not_applicable_count": criterion_na,
        "not_tested_count": criterion_not_tested,
        "evaluated_denominator": criterion_denominator,
        "pass_rate": criterion_pass_rate,
        "median_pass_pages": median_pass_pages,
        "pass_headline": pass_headline,
        "summary_display": (
            f"{criterion_pass} PASS / {criterion_fail} FAIL / {criterion_review} REVIEW"
        ),
    }

    automation_summary = {
        "total_criteria": total_criteria,
        "criteria_evaluated": criteria_evaluated,
        "pure_manual": pure_manual,
        "automation_percentage": round(automation_pct, 1),
        "tested_automated": tested_automated,
        "tested_partial": tested_partial,
        "needs_manual_review": pure_manual,
        "capability_automated": capability_counts.get("AUTOMATED", 0),
        "capability_partial": capability_counts.get("PARTIAL", 0),
        "capability_manual": capability_counts.get("MANUAL", 0),
        "executed_count": execution_counts.get("EXECUTED", 0),
        "not_executed_count": execution_counts.get("NOT_EXECUTED", 0),
        "manual_required": sum(
            row.get("audit_outcome") not in {"PASS", "NOT_APPLICABLE"} for row in matrix
        ),
        "manual_optional": sum(row.get("audit_outcome") == "PASS" for row in matrix),
        "manual_no": sum(row.get("audit_outcome") == "NOT_APPLICABLE" for row in matrix),
        "outcome_pass": criterion_pass,
        "outcome_fail": criterion_fail,
        "outcome_review": criterion_review,
        "outcome_na": criterion_na,
        "outcome_not_tested": criterion_not_tested,
    }

    return summary_data, criterion_metrics, automation_summary


RULE_MANUAL_REVIEW_GUIDANCE: dict[str, dict[str, str]] = {
    "pdf-viewer-controls-obscured": {
        "why_undecided": (
            "toolbar=0 hides zoom/search controls and navpanes=0 hides document outlines; "
            "automated tool cannot test browser-level zoom or interactive PDF controls."
        ),
        "how_to_verify": (
            "open the page, try browser zoom and keyboard PDF controls to verify document content "
            "resizes cleanly without obscuring reading area."
        ),
    },
    "pdf-embedded-lang-parts": {
        "why_undecided": (
            "Document contains Devanagari (Hindi/Marathi) text embedded inside an "
            "English host page;"
            "tool cannot verify whether assistive technology language engines switch pronunciation."
        ),
        "how_to_verify": (
            "Inspect embedded document /Lang metadata and iframe hreflang attributes to confirm "
            "screen reader multi-lingual pronunciation switching."
        ),
    },
    "unique-page-title": {
        "why_undecided": (
            "Identical window title text is shared across multiple pages; tool cannot determine "
            "whether the shared title sufficiently differentiates page topic or purpose."
        ),
        "how_to_verify": (
            "Compare page contents and verify that each window/tab title uniquely differentiates "
            "the specific topic or service."
        ),
    },
    "alt-text-quality": {
        "why_undecided": "The image alternative requires a contextual check.",
        "how_to_verify": (
            "Compare the alternative with the image in context. Confirm that it conveys "
            "the same information or action. Use an empty alt only for decorative or "
            "redundant images."
        ),
    },
    "image-alt": {
        "why_undecided": "The image's information or function needs confirmation.",
        "how_to_verify": (
            "Inspect the image and its surroundings. Confirm that important content has "
            "an equivalent alternative, image controls are named for their action and "
            "purely decorative images use an empty alt."
        ),
    },
    "color-alone": {
        "why_undecided": (
            "Interactive links or status cues lack non-color styling (e.g. underline/border); "
            "tool cannot confirm whether color is sole mechanism conveying interactive state."
        ),
        "how_to_verify": (
            "View page in grayscale or high-contrast mode; verify links and active states remain "
            "discernible through non-color visual cues."
        ),
    },
    "link-button-clarity": {
        "why_undecided": (
            "Link or button visible text is brief or generic; tool cannot ascertain "
            "whether surrounding "
            "context sufficiently identifies destination or action."
        ),
        "how_to_verify": (
            "Read link or button text out of context using a screen reader links "
            "list; confirm purpose "
            "is clear from the label or immediate sentence."
        ),
    },
    "link-name": {
        "why_undecided": (
            "Link element has no discernible accessible name; destination cannot be deduced from "
            "markup alone."
        ),
        "how_to_verify": (
            "Inspect link in accessibility tree; verify accessible name or aria-"
            "label clearly conveys "
            "target destination."
        ),
    },
    "button-name": {
        "why_undecided": (
            "Button control has no visible or programmatic label; tool cannot infer intent from "
            "icon markup alone."
        ),
        "how_to_verify": (
            "Check button in accessibility inspector; ensure aria-label or visible text accurately "
            "identifies the button's action."
        ),
    },
    "heading-label-quality": {
        "why_undecided": (
            "Heading text or form label is terse; tool cannot judge whether it "
            "adequately describes "
            "section topic or input purpose."
        ),
        "how_to_verify": (
            "Review headings and form labels with content editors; ensure labels "
            "clearly guide user "
            "input and headings structure content."
        ),
    },
    "label-in-name": {
        "why_undecided": (
            "Accessible name does not start with or match visible label text; "
            "speech-input users may "
            "fail activation."
        ),
        "how_to_verify": (
            "Speak visible label command using speech recognition; verify control responds without "
            "requiring alternative phonetic commands."
        ),
    },
    "color-contrast": {
        "why_undecided": (
            "Text renders over complex background image or CSS gradient; automated sampling cannot "
            "establish definitive worst-case contrast."
        ),
        "how_to_verify": (
            "Sample the lightest and darkest backgrounds behind the text. Verify at least "
            "4.5:1 for normal text or 3:1 for large text."
        ),
    },
    "contextual-contrast": {
        "why_undecided": (
            "Text renders over variable image background; tool cannot confirm legibility under all "
            "viewport scales."
        ),
        "how_to_verify": (
            "Test legibility across viewports and confirm contrast ratio meets "
            "4.5:1 (or 3:1 for large text) "
            "across all areas."
        ),
    },
    "focus-visible": {
        "why_undecided": (
            "The recorded focus transition does not establish whether its indicator is visible. "
            "SC 2.4.7 requires a visible indicator; it does not prescribe a 3:1 ratio."
        ),
        "how_to_verify": (
            "Tab through controls and verify a visible focus indicator in context under SC 2.4.7. "
            "When Level AAA is selected, separately evaluate the contrast and area "
            "requirements of SC 2.4.13. A visible indicator alone does not establish "
            "those conditions."
        ),
    },
    "focus-not-obscured": {
        "why_undecided": (
            "Focusable element is near fixed/sticky page banners; dynamic scroll "
            "positions may obscure "
            "focused control."
        ),
        "how_to_verify": (
            "Tab through page with sticky navigation active; verify focused "
            "elements are not hidden "
            "behind headers, footers, or banners."
        ),
    },
    "target-size": {
        "why_undecided": (
            "Interactive pointer target is under 24x24 CSS pixels; tool cannot determine whether "
            "spacing or inline text exceptions apply."
        ),
        "how_to_verify": (
            "Measure touch target size plus spacing between adjacent interactive controls; confirm "
            "minimum 24px target area."
        ),
    },
    "accessible-auth": {
        "why_undecided": (
            "Authentication flow may involve cognitive function tests; tool cannot "
            "verify if password "
            "manager or copy-paste is supported."
        ),
        "how_to_verify": (
            "Attempt authentication using password manager and clipboard paste; confirm no CAPTCHA "
            "or puzzle blocks access."
        ),
    },
    "dragging-movements": {
        "why_undecided": (
            "Component utilizes drag gestures; tool cannot verify whether an "
            "alternative single-pointer "
            "click mechanism exists."
        ),
        "how_to_verify": (
            "Operate interface without dragging (e.g. using arrow buttons or click- "
            "to-move); confirm "
            "task completion."
        ),
    },
    "redundant-entry": {
        "why_undecided": (
            "Form requests repetitive information; tool cannot confirm whether auto-population or "
            "selection is provided."
        ),
        "how_to_verify": (
            "Complete multi-step form; verify previously entered personal or billing info is "
            "auto-populated or selectable."
        ),
    },
}

CRITERION_MANUAL_REVIEW_GUIDANCE: dict[str, dict[str, str]] = {
    "1.2.1": {
        "why_undecided": (
            "Prerecorded audio-only or video-only media requires auditor evaluation to "
            "verify presence of synchronized alternatives."
        ),
        "how_to_verify": (
            "Play media files; verify descriptive text transcript or audio track is "
            "provided for non-text media."
        ),
    },
    "1.2.2": {
        "why_undecided": (
            "Synchronized video content requires human review to check caption accuracy, "
            "timing synchronization, and speaker identification."
        ),
        "how_to_verify": (
            "Review closed captions against dialogue, audio sound effects, and speaker "
            "turns across all video media."
        ),
    },
    "1.2.3": {
        "why_undecided": (
            "Video presentation requires human assessment to determine whether audio "
            "description or alternative transcript is required."
        ),
        "how_to_verify": (
            "Evaluate visual cues, onscreen actions, and text in video; verify audio "
            "description track narrates essential visuals."
        ),
    },
    "1.2.5": {
        "why_undecided": (
            "Prerecorded video requires human review to confirm synchronized audio "
            "description conveys visual information."
        ),
        "how_to_verify": (
            "Listen to video with audio description enabled; verify non-verbal actions "
            "and scene context are clearly described."
        ),
    },
    "1.3.2": {
        "why_undecided": (
            "Visual presentation order differs from DOM structure; auditor must verify "
            "linear reading order preserves meaning."
        ),
        "how_to_verify": (
            "Navigate content with screen reader in virtual cursor mode; verify reading "
            "order follows logical content structure."
        ),
    },
    "1.3.3": {
        "why_undecided": (
            "Content instructions may reference sensory characteristics (shape, color, "
            "size); tool cannot interpret linguistic cues."
        ),
        "how_to_verify": (
            "Read page instructions; verify prompts do not rely solely on sensory shape, "
            "sound, or location (e.g. 'right column')."
        ),
    },
    "1.4.1": {
        "why_undecided": (
            "Color is used to convey information or state; tool cannot evaluate if non- "
            "color cues are sufficient for users."
        ),
        "how_to_verify": (
            "Verify charts, required fields, and state changes include icons, text "
            "labels, or patterns alongside color."
        ),
    },
    "1.4.2": {
        "why_undecided": (
            "Audio content playing automatically for more than 3 seconds requires pause, "
            "stop, or independent volume control."
        ),
        "how_to_verify": (
            "Verify any audio that plays automatically has immediate pause/stop controls "
            "or volume adjustment independent of system audio."
        ),
    },
    "1.4.4": {
        "why_undecided": (
            "Page or embedded document zooming behavior requires manual testing up to "
            "200% without loss of content or functionality."
        ),
        "how_to_verify": (
            "Zoom page text to 200% using browser zoom controls; verify all controls, "
            "menus, and text remain legible and operable."
        ),
    },
    "1.4.5": {
        "why_undecided": (
            "Images of text must be audited to verify whether the text presentation is "
            "essential (e.g. logos) or could be styled HTML text."
        ),
        "how_to_verify": (
            "Examine graphic banners and cards; verify actual HTML text and CSS styling "
            "are used instead of raster text images."
        ),
    },
    "1.4.10": {
        "why_undecided": (
            "Reflow check requires evaluating page layout at 320px CSS width without "
            "horizontal scrolling."
        ),
        "how_to_verify": (
            "Set browser window width to 320 CSS pixels; verify responsive reflow avoids "
            "two-dimensional scrolling."
        ),
    },
    "1.4.11": {
        "why_undecided": (
            "Non-text UI components and graphical objects require verifying 3:1 contrast "
            "against adjacent background colors."
        ),
        "how_to_verify": (
            "Measure contrast of button borders, form field boundaries, and graphical "
            "icons against adjacent colors."
        ),
    },
    "1.4.12": {
        "why_undecided": (
            "Text spacing adaptation requires testing custom line-height, paragraph, "
            "letter, and word spacing overrides."
        ),
        "how_to_verify": (
            "Apply WCAG text spacing bookmarklet; confirm no text overlaps, clips, or "
            "spills outside component containers."
        ),
    },
    "1.4.13": {
        "why_undecided": (
            "Content appearing on pointer hover or keyboard focus must be dismissible, "
            "hoverable, and persistent."
        ),
        "how_to_verify": (
            "Trigger tooltips with hover and focus; verify Escape dismisses tooltip and "
            "pointer can move over tooltip without dismiss."
        ),
    },
    "2.1.1": {
        "why_undecided": (
            "Interactive custom widgets require keyboard testing to ensure every action "
            "is operable via keyboard alone."
        ),
        "how_to_verify": (
            "Perform all workflows using keyboard (Tab, Enter, Space, Arrows); ensure no "
            "mouse-only interaction is required."
        ),
    },
    "2.1.2": {
        "why_undecided": (
            "Keyboard trap prevention requires verifying focus can leave all components "
            "using standard keyboard keys."
        ),
        "how_to_verify": (
            "Tab into modal dialogs, carousels, and embedded widgets; confirm standard "
            "Tab or Escape allows exiting the component."
        ),
    },
    "2.1.4": {
        "why_undecided": (
            "Single-character keyboard shortcuts must be audited to verify they can be "
            "turned off or remapped."
        ),
        "how_to_verify": (
            "Test active keyboard shortcuts; verify user preference exists to disable or "
            "remap single-letter shortcuts."
        ),
    },
    "2.2.1": {
        "why_undecided": (
            "Session or process time limits require human verification to ensure warning "
            "and extension mechanisms exist."
        ),
        "how_to_verify": (
            "Trigger timed operations; confirm user receives a warning at least 20 "
            "seconds before expiration with extension option."
        ),
    },
    "2.2.2": {
        "why_undecided": (
            "Moving, blinking, or auto-updating content lasting >5 seconds requires a "
            "mechanism to pause, stop, or hide it."
        ),
        "how_to_verify": (
            "Observe carousels and tickers; verify visible pause button or keyboard "
            "control halts movement completely."
        ),
    },
    "2.3.1": {
        "why_undecided": (
            "Flashes or strobe animations require auditor confirmation that flash "
            "frequency does not exceed 3 flashes per second."
        ),
        "how_to_verify": (
            "Inspect page transitions and animations; ensure no element flashes more "
            "than 3 times in any 1-second period."
        ),
    },
    "2.4.1": {
        "why_undecided": (
            "Bypass blocks requires verifying skip link mechanism jumps directly to "
            "primary content area on keyboard activation."
        ),
        "how_to_verify": (
            "Press Tab immediately on page load; confirm skip link appears visually and "
            "moves keyboard focus directly to main content."
        ),
    },
    "2.4.3": {
        "why_undecided": (
            "Focus order across dynamic components requires manual testing to ensure "
            "tabbing order preserves meaning."
        ),
        "how_to_verify": (
            "Tab sequentially through all page controls; verify focus path logically "
            "matches visual reading order."
        ),
    },
    "2.4.5": {
        "why_undecided": (
            "Multiple ways requires verifying at least two mechanisms exist to locate "
            "pages (e.g. search, site map, navigation)."
        ),
        "how_to_verify": (
            "Confirm users can find destination pages through multiple pathways, such as "
            "a site search input and a navigation menu."
        ),
    },
    "2.4.6": {
        "why_undecided": (
            "Headings and labels must be evaluated by human auditor to verify they "
            "clearly describe page section topic or field purpose."
        ),
        "how_to_verify": (
            "Review headings and form labels; ensure wording accurately and "
            "unambiguously communicates content structure."
        ),
    },
    "2.4.7": {
        "why_undecided": (
            "Focus visible requires auditor confirmation that all interactive elements "
            "show a discernible focus indicator."
        ),
        "how_to_verify": (
            "Tab through all interactive controls; verify focus styling is clearly "
            "visible on every element."
        ),
    },
    "2.5.1": {
        "why_undecided": (
            "Complex gestures (pinch, multipoint swipe) require human check to verify "
            "single-pointer alternative exists."
        ),
        "how_to_verify": (
            "Test gesture-controlled widgets; verify buttons or single-tap controls "
            "provide full functional equivalence."
        ),
    },
    "2.5.2": {
        "why_undecided": (
            "Pointer cancellation requires verifying pointer click actions trigger on "
            "up-event and can be aborted."
        ),
        "how_to_verify": (
            "Click or touch down on controls and drag pointer away before releasing; "
            "confirm action is aborted."
        ),
    },
    "2.5.3": {
        "why_undecided": (
            "Label in name requires checking that accessible name contains visible label "
            "string for speech input users."
        ),
        "how_to_verify": (
            "Verify button/link programmatic accessible name starts with or matches "
            "visible text exactly."
        ),
    },
    "2.5.4": {
        "why_undecided": (
            "Motion actuation requires verification that device shaking/tilting has UI "
            "button alternative and can be disabled."
        ),
        "how_to_verify": (
            "Check if device sensors trigger actions; ensure UI controls can perform the "
            "same action."
        ),
    },
    "3.1.2": {
        "why_undecided": (
            "Language of parts requires review to identify foreign phrases or embedded "
            "documents needing lang attributes."
        ),
        "how_to_verify": (
            "Inspect multilingual phrases or embedded foreign documents; verify "
            "appropriate lang/xml:lang tags exist."
        ),
    },
    "3.2.1": {
        "why_undecided": (
            "On focus behavior requires checking that receiving keyboard focus does not "
            "unexpectedly trigger context change or submit."
        ),
        "how_to_verify": (
            "Tab into form controls; confirm focus does not cause page navigation, "
            "dialog opening, or form submission."
        ),
    },
    "3.2.2": {
        "why_undecided": (
            "On input behavior requires checking that changing an input setting does not "
            "unexpectedly navigate or submit."
        ),
        "how_to_verify": (
            "Select options in dropdowns or check boxes; verify action does not "
            "unexpectedly reload page or submit."
        ),
    },
    "3.2.3": {
        "why_undecided": (
            "Consistent navigation requires multi-page inspection to verify nav menus "
            "appear in same relative order."
        ),
        "how_to_verify": (
            "Compare header and footer navigation order across sampled pages; verify "
            "links appear consistently."
        ),
    },
    "3.2.4": {
        "why_undecided": (
            "Consistent identification requires verifying components with identical "
            "functionality share identical labels across pages."
        ),
        "how_to_verify": (
            "Compare icons, buttons, and search controls across pages; confirm "
            "consistent labels and icons."
        ),
    },
    "3.3.1": {
        "why_undecided": (
            "Error identification requires testing form validation to ensure errors are "
            "described in text and identify the failing field."
        ),
        "how_to_verify": (
            "Submit form with empty required fields; verify error messages identify "
            "specific fields in text."
        ),
    },
    "3.3.3": {
        "why_undecided": (
            "Error suggestion requires checking whether invalid form inputs receive "
            "specific, actionable correction suggestions."
        ),
        "how_to_verify": (
            "Enter invalid email or date; verify error message suggests expected format "
            "or correction."
        ),
    },
    "3.3.4": {
        "why_undecided": (
            "Error prevention for legal/financial data requires checking review, "
            "confirmation, or reversibility mechanisms."
        ),
        "how_to_verify": (
            "Test checkout or financial submission; verify user can review, confirm, or "
            "reverse transaction."
        ),
    },
    "4.1.2": {
        "why_undecided": (
            "Name, role, value requires verifying custom widgets expose appropriate ARIA "
            "roles, states, and properties to assistive tech."
        ),
        "how_to_verify": (
            "Inspect custom controls with accessibility tree inspector; verify correct "
            "role, expanded/selected states."
        ),
    },
    "4.1.3": {
        "why_undecided": (
            "Status messages require verifying dynamic notifications use aria-live "
            "regions so screen readers announce them without focus."
        ),
        "how_to_verify": (
            "Trigger success/error alerts; verify aria-live='polite' or 'assertive' "
            "announces message automatically."
        ),
    },
}


def build_manual_review_queue(
    inconclusive: list[dict[str, Any]],
    matrix: list[dict[str, Any]],
    pages: list[dict[str, Any]] | None = None,
    scope_profile: Any = None,
) -> list[dict[str, Any]]:
    """Build a risk-sorted, deduplicated queue of items requiring human review.

    Each item explicitly states why the tool could not decide and how to verify,
    drawn from rule-specific and criterion-specific tables without shared boilerplate.
    Ordered by journey priority (critical, high, normal, unscoped), then risk.
    """
    queue: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    used_reasons: set[str] = set()

    # Consolidate inconclusive instances by (criterion, rule_id)
    consolidated_items: dict[tuple[str, str], dict[str, Any]] = {}
    for item in inconclusive:
        crit = str(item.get("criterion") or item.get("wcag_criterion") or "")
        rule = str(item.get("rule_id") or "")
        key = (crit, rule)

        occ_count = int(item.get("occurrence_count") or 1)
        urls = recorded_page_urls(item)

        if key in consolidated_items:
            existing = consolidated_items[key]
            update_review_occurrences(existing, item)
            existing["occurrence_count"] = int(existing.get("occurrence_count") or 1) + occ_count
            existing_urls = set(existing.get("page_urls") or [])
            for u in urls:
                if u and u not in existing_urls:
                    existing.setdefault("page_urls", []).append(u)
                    existing_urls.add(u)
            existing["page_count"] = recorded_page_count(existing)
            for field, order in (
                ("priority", {"P1": 0, "P2": 1, "P3": 2, "P4": 3}),
                ("severity", {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}),
            ):
                if order.get(item.get(field), 9) < order.get(existing.get(field), 9):
                    existing[field] = item[field]
        else:
            item_copy = dict(item)
            update_review_occurrences(item_copy, item)
            item_copy["occurrence_count"] = occ_count
            item_copy["page_urls"] = list(urls)
            item_copy["page_count"] = recorded_page_count(item_copy)
            consolidated_items[key] = item_copy

    from ..scope import PRIORITY_RANKS

    for item in consolidated_items.values():
        crit = str(item.get("criterion") or item.get("wcag_criterion") or "")
        rule = str(item.get("rule_id") or "")
        key = (crit, rule)

        occ_count = int(item.get("occurrence_count") or 1)
        page_urls = recorded_page_urls(item)
        page_count = recorded_page_count(item)
        cross_page = item.get("url") == "Cross-page"
        if cross_page:
            page_scope = (
                f"{page_count} recorded page reference(s); {len(page_urls)} unique display URL(s)"
                if page_count
                else "affected page scope not recorded"
            )
            scope_str = f"{occ_count} scan-level check(s); {page_scope}"
        elif page_urls:
            scope_str = f"{occ_count} occurrence(s) across {page_count} page(s)"
        else:
            scope_str = f"{occ_count} occurrence(s); affected page scope not recorded"

        # Journey scoping
        j_names: list[str] = []
        j_prio = "unscoped"
        if scope_profile:
            for u in page_urls:
                matched = scope_profile.match_page(u)
                for m in matched:
                    if m not in j_names:
                        j_names.append(m)
            selector_val = str(item.get("selector") or "")
            if selector_val:
                matched_sel = scope_profile.match_component(
                    selector=selector_val,
                    page_url=page_urls[0] if page_urls else "",
                    page_journeys=j_names,
                )
                for m in matched_sel:
                    if m not in j_names:
                        j_names.append(m)
            j_prio = scope_profile.highest_priority(j_names)

        j_rank = PRIORITY_RANKS.get(j_prio, 3)

        detail_val = item.get("detail")
        detail_str = str(detail_val) if detail_val else ""
        desc_str = str(item.get("description") or "")
        has_workaround = (
            bool(item.get("workaround_exists"))
            or "download" in detail_str.lower()
            or "download" in desc_str.lower()
            or "alternative" in detail_str.lower()
        )

        prio = str(item.get("priority") or "").upper()
        sev = str(item.get("severity") or "").upper()

        # Risk ordering: pdf-viewer-controls-obscured affecting many pages = MEDIUM or higher;
        # scale risk by pages affected and by whether a workaround exists.
        if rule == "pdf-viewer-controls-obscured":
            if page_count >= 10:
                risk = "MEDIUM" if has_workaround else "HIGH"
                risk_rank = 1 if has_workaround else 0
            elif page_count >= 2:
                risk = "MEDIUM"
                risk_rank = 1
            else:
                risk = "LOW"
                risk_rank = 2
        else:
            if prio in ("P1", "P2") or sev in ("CRITICAL", "HIGH"):
                risk = "HIGH"
                risk_rank = 0
            elif prio == "P3" or sev == "MEDIUM" or page_count >= 5:
                risk = "MEDIUM"
                risk_rank = 1
            else:
                risk = "LOW"
                risk_rank = 2

            if page_count >= 15 and risk == "MEDIUM" and not has_workaround:
                risk = "HIGH"
                risk_rank = 0

        # Rule-specific reason and verification from table
        guidance = RULE_MANUAL_REVIEW_GUIDANCE.get(rule) or CRITERION_MANUAL_REVIEW_GUIDANCE.get(
            crit
        )
        if guidance:
            base_reason = guidance["why_undecided"]
            action = guidance["how_to_verify"]
            obs = str(item.get("observed_condition") or "")
            reason = f"{base_reason} ({obs})" if obs and obs not in base_reason else base_reason
        else:
            reason = (
                f"Automated rules for '{rule}' (SC {crit}) detected signals "
                "requiring auditor verification."
            )
            action = (
                "Inspect affected element in browser context to confirm conformance with "
                f"SC {crit}."
            )
        if cross_page:
            if page_urls:
                action = (
                    "Compare the recorded help mechanisms, landmark placement and relative order"
                    if rule == "consistent-help"
                    else f"Compare the recorded '{rule}' evidence"
                ) + f" across the recorded affected page references; verify WCAG {crit}."
            else:
                action = (
                    "Recover the affected page URLs from saved evidence before comparing "
                    f"the scan-level observations against WCAG {crit}."
                )

        # Ensure no shared boilerplate and unique text per queue row
        if reason in used_reasons:
            reason = f"{reason} [Scope: {scope_str}]"
        used_reasons.add(reason)

        selector = str(item.get("selector") or "")
        title = str(item.get("title") or rule or crit)

        queue.append(
            {
                "risk": risk,
                "risk_rank": risk_rank,
                "journey_priority": j_prio.upper(),
                "journey_priority_rank": j_rank,
                "journeys": j_names,
                "journey": ", ".join(j_names) if j_names else "unscoped",
                "priority": prio or risk,
                "criterion": crit,
                "rule_id": rule,
                "title": title,
                "scope": f"{scope_str}; {occ_count} instance(s) grouped",
                "page_count": page_count,
                "page_reference_count": page_count,
                "unique_display_url_count": len(page_urls),
                "page_urls": page_urls,
                "page_scope_known": bool(page_urls),
                "selector": selector,
                "reason_undecided": reason,
                "action": action,
                "manual_steps": f"1. Inspect {selector or 'affected element(s)'}. 2. {action}",
                "evidence_ids": f"{occ_count} occurrence(s)",
                "pixels_captured": item.get("pixels_captured"),
                "capture_method": item.get("capture_method"),
                "capture_failure_reason": item.get("capture_failure_reason"),
                "all_failure_reasons": item.get("all_failure_reasons", []),
                "ai_classification": item.get("ai_classification"),
                "ai_reason": item.get("ai_reason"),
                "confidence_display": item.get("confidence_display")
                or (
                    "n/a (deterministic)"
                    if item.get("confidence") is None
                    else str(item.get("confidence"))
                ),
                "human_decision": item.get("human_decision"),
                "human_reviewer": item.get("human_reviewer"),
                "human_notes": item.get("human_notes"),
                "occurrences": item.get("occurrences", []),
                "selectors": item.get("selectors", []),
                "capture_status_counts": item.get("capture_status_counts", {}),
                "capture_failure_reasons": item.get("capture_failure_reasons", []),
            }
        )
        seen_keys.add(key)

    for item in matrix:
        if item.get("audit_outcome") == "NEEDS_REVIEW":
            crit = str(item.get("criterion") or "")
            if any(k[0] == crit for k in seen_keys):
                continue
            guidance = CRITERION_MANUAL_REVIEW_GUIDANCE.get(crit)
            if guidance:
                reason = guidance["why_undecided"]
                action = guidance["how_to_verify"]
            else:
                steps = item.get("manual_steps", [])
                steps_str = " ".join(steps) if isinstance(steps, list) else str(steps)
                reason = (
                    f"Criterion {crit} evaluates semantic heuristics requiring human verification."
                )
                action = (
                    steps_str
                    or f"Perform manual verification for criterion {crit} across sampled pages."
                )

            if reason in used_reasons:
                reason = f"{reason} [Criterion {crit}]"
            used_reasons.add(reason)

            m_j_names: list[str] = []
            m_j_prio = "unscoped"
            if scope_profile:
                for p in pages or []:
                    u = p.get("url") if isinstance(p, dict) else getattr(p, "url", "")
                    if u:
                        for m in scope_profile.match_page(str(u)):
                            if m not in m_j_names:
                                m_j_names.append(m)
                m_j_prio = scope_profile.highest_priority(m_j_names)
            m_j_rank = PRIORITY_RANKS.get(m_j_prio, 3)

            queue.append(
                {
                    "risk": "MEDIUM",
                    "risk_rank": 1,
                    "journey_priority": m_j_prio.upper(),
                    "journey_priority_rank": m_j_rank,
                    "journeys": m_j_names,
                    "journey": ", ".join(m_j_names) if m_j_names else "unscoped",
                    "priority": "P3",
                    "criterion": crit,
                    "rule_id": crit,
                    "title": item.get("title") or crit,
                    "scope": f"{len(pages or [])} page(s) sampled",
                    "page_count": len(pages or []),
                    "selector": "",
                    "reason_undecided": reason,
                    "action": action,
                    "manual_steps": action,
                    "evidence_ids": "Criterion review",
                }
            )
            seen_keys.add((crit, crit))

    queue.sort(
        key=lambda x: (
            x.get("journey_priority_rank", 3),
            x["risk_rank"],
            -x["page_count"],
            x["criterion"],
            x["rule_id"],
        )
    )
    return queue


_JIRA_FIELDS = (
    "public_id", "id", "wcag_criterion", "criterion", "priority", "url", "selector",
    "remediation_code", "suggested_fix", "remediation", "recommendation", "status",
    "verification_status", "in_scope", "journey", "journeys", "rule_id", "finding_status",
    "remediation_status", "triage_verdict",
)


def _jira_fields(finding: Mapping[str, Any]) -> dict[str, Any]:
    """Select CSV inputs before redaction, excluding unrelated full-size evidence packets."""
    result = {name: finding[name] for name in _JIRA_FIELDS if name in finding}
    for key, fields in (("fix", ("specific", "done_when")), ("detail", ("recommendation",))):
        nested = finding.get(key)
        if isinstance(nested, Mapping):
            result[key] = {field: nested[field] for field in fields if field in nested}
    result["multiple_targets"] = len(finding.get("occurrences") or []) > 1
    return result


def export_jira_csv(findings: list[dict[str, Any]], output_path: str | Path) -> Path:
    """Export findings as Jira import CSV with stable IDs, sanitized URLs, and journey scope."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "id",
        "criterion",
        "priority",
        "URL(sanitized)",
        "selector",
        "fix",
        "verification",
        "in_scope",
        "journey",
        "rule_id",
        "finding_status",
        "remediation_status",
        "verification_status",
        "triage_verdict",
    ]
    rows = []
    for f in public_report_data([_jira_fields(finding) for finding in findings]):
        stable_id = str(f.get("public_id") or f.get("id") or "")
        crit = str(f.get("wcag_criterion") or f.get("criterion") or "")
        prio = str(f.get("priority") or "P4")
        url_san = sanitize_url(f.get("url") or "")
        sel = str(f.get("selector") or "")
        fix = str(
            f.get("remediation_code")
            or f.get("suggested_fix")
            or f.get("remediation")
            or f.get("recommendation")
            or f.get("fix", {}).get("specific")
            or f.get("detail", {}).get("recommendation")
            or "Manual fix required"
        ).strip()
        verif = str(
            f.get("fix", {}).get("done_when")
            or f.get("verification_status") or f.get("status") or "OPEN"
        )
        if f.get("rule_id") == "consistent-help" and (
            f.get("finding_status") or f.get("status")
        ) in {"NEEDS_REVIEW", "REVIEW"}:
            from ..remediation.templates import generate_rule_fix

            review = generate_rule_fix("consistent-help", sel, "")
            fix = review.recommended_change
            verif = " ".join(review.validation_criteria)
        elif f["multiple_targets"]:
            fix = "Representative fix only. Check each target in the report. " + fix
            verif = "Retest each recorded target separately. " + verif
        in_scope = bool(f.get("in_scope", True))
        j_val = str(f.get("journey") or ", ".join(f.get("journeys") or [])).strip()
        rows.append(
            {
                "id": stable_id,
                "criterion": crit,
                "priority": prio,
                "URL(sanitized)": url_san,
                "selector": sel,
                "fix": fix,
                "verification": verif,
                "in_scope": "true" if in_scope else "false",
                "journey": j_val or ("unscoped" if not in_scope else ""),
                "rule_id": str(f.get("rule_id") or ""),
                "finding_status": str(f.get("finding_status") or "OPEN"),
                "remediation_status": str(f.get("remediation_status") or "NOT_STARTED"),
                "verification_status": str(f.get("verification_status") or "NOT_VERIFIED"),
                "triage_verdict": str(f.get("triage_verdict") or ""),
            }
        )
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows({key: safe_csv_cell(value) for key, value in row.items()} for row in rows)
    return path


def _summary(findings: list[dict[str, Any]], inconclusive: list[dict[str, Any]]) -> dict[str, Any]:
    """Build severity, priority, and WCAG-principle summary metrics."""
    severity = Counter(item.get("severity") or "UNKNOWN" for item in findings)
    priority = Counter(item.get("priority") or "P4" for item in findings)
    principles = Counter(
        _PRINCIPLES.get(str(item.get("wcag_criterion", "")).split(".", 1)[0], "Other")
        for item in findings
    )
    total_occurrences = sum(int(item.get("occurrence_count") or 1) for item in findings)
    return {
        "finding_count": len(findings),
        "total_occurrences": total_occurrences,
        "inconclusive_count": len(inconclusive),
        "severity": sorted(severity.items()),
        "priority": sorted(priority.items()),
        "principles": sorted(principles.items()),
    }


def _validate_report_accounting(
    matrix: list[dict[str, Any]],
    criterion_metrics: Mapping[str, Any],
    automation_summary: Mapping[str, Any],
    outcome_counts: Mapping[str, int],
    *,
    wcag_level: str = "AA",
) -> None:
    """Fail report generation when criterion summaries diverge from the matrix."""
    criterion_ids = [str(item.get("criterion", "")) for item in matrix]
    expected_count = 86 if wcag_level == "AAA" else 55
    if (
        len(matrix) != expected_count
        or len(set(criterion_ids)) != expected_count
        or "" in criterion_ids
    ):
        raise ValueError(
            f"Criterion matrix must contain exactly {expected_count} unique WCAG criteria."
        )

    expected = Counter(str(item.get("audit_outcome", "NOT_TESTED")) for item in matrix)
    valid = {"PASS", "FAIL", "NEEDS_REVIEW", "NOT_APPLICABLE", "NOT_TESTED"}
    if set(expected) - valid:
        unknown = sorted(set(expected) - valid)
        raise ValueError(f"Criterion matrix contains unknown outcomes: {unknown}")
    if sum(expected.values()) != expected_count:
        raise ValueError(f"Criterion outcome totals do not reconcile to {expected_count} criteria.")

    metric_fields = {
        "PASS": "pass_count",
        "FAIL": "fail_count",
        "NEEDS_REVIEW": "review_count",
        "NOT_APPLICABLE": "not_applicable_count",
        "NOT_TESTED": "not_tested_count",
    }
    summary_fields = {
        "PASS": "outcome_pass",
        "FAIL": "outcome_fail",
        "NEEDS_REVIEW": "outcome_review",
        "NOT_APPLICABLE": "outcome_na",
        "NOT_TESTED": "outcome_not_tested",
    }
    for outcome in valid:
        if int(criterion_metrics.get(metric_fields[outcome], -1)) != expected[outcome]:
            raise ValueError(f"Criterion metric for {outcome} does not match the detailed matrix.")
        if int(automation_summary.get(summary_fields[outcome], -1)) != expected[outcome]:
            raise ValueError(
                f"Automation summary for {outcome} does not match the detailed matrix."
            )
        if int(outcome_counts.get(outcome, 0)) != expected[outcome]:
            raise ValueError(f"Outcome count for {outcome} does not match the detailed matrix.")

    executed = sum(item.get("execution_status") == "EXECUTED" for item in matrix)
    not_executed = sum(item.get("execution_status") == "NOT_EXECUTED" for item in matrix)
    if executed != int(automation_summary.get("executed_count", -1)):
        raise ValueError("Executed criterion total does not match the detailed matrix.")
    if not_executed != int(automation_summary.get("not_executed_count", -1)):
        raise ValueError("Not-executed criterion total does not match the detailed matrix.")
    if executed + not_executed != expected_count:
        raise ValueError(
            f"Executed and not-executed totals do not reconcile to {expected_count} criteria."
        )


def _validate_check_accounting(
    metrics: Mapping[str, Any], check_result_counts: Mapping[str, int]
) -> None:
    """Reconcile summarized check metrics with exact stored outcome counts."""
    expected = {
        "PASS": int(metrics.get("pass_count", 0)),
        "FAIL": int(metrics.get("fail_count", 0)),
        "NEEDS_REVIEW": int(metrics.get("needs_review_count", 0)),
        "NOT_APPLICABLE": int(metrics.get("not_applicable_count", 0)),
        "NOT_TESTED": int(metrics.get("not_tested_count", 0)),
        "ERROR": int(metrics.get("error_count", 0)),
        "SKIPPED": int(metrics.get("skipped_count", 0)),
        "AI_ERROR": int(metrics.get("ai_error_count", 0)),
    }
    for outcome, count in expected.items():
        if outcome == "NEEDS_REVIEW":
            stored = int(check_result_counts.get("NEEDS_REVIEW", 0)) + int(
                check_result_counts.get("INCONCLUSIVE", 0)
            )
        else:
            stored = int(check_result_counts.get(outcome, 0))
        if count != stored:
            raise ValueError(f"Stored check outcomes for {outcome} do not reconcile with metrics.")


def _write_json_atomically(
    path: Path, data: Any, *, default: Callable[[Any], Any] | None = None,
) -> None:
    """Stream a public JSON document, replacing the destination only after a full write."""
    # A sibling file keeps the rename on the same filesystem. Close it before
    # replacement for Windows, including when the final flush fails.
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False
        ) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, indent=2, default=default)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _report_context(
    conn: sqlite3.Connection,
    scan_id: int,
    findings: list[dict[str, Any]],
    inconclusive: list[dict[str, Any]],
    likely_false_positives: list[dict[str, Any]] | None = None,
    manual_reviews: list[dict[str, Any]] | None = None,
    timings: Mapping[str, Any] | None = None,
    scope_profile: Any = None,
    *,
    artifact_output_dir: str | Path | None = None,
    write_sidecars: bool = True,
) -> dict[str, Any]:
    """Assemble the report context, omitting artifact writes for read-only consumers."""
    scan = conn.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone()
    if scan is None:
        raise ValueError(f"Scan {scan_id} was not found.")
    from ..coverage.matrix import wcag_level_for_scan

    wcag_level = wcag_level_for_scan(conn, scan_id)
    from ..decision.manual_register import get_manual_observations

    manual_observations = get_manual_observations(conn, scan_id)
    from ..crawler.ledger import load_crawl_ledger

    crawl_ledger = load_crawl_ledger(conn, scan_id)
    from ..ai.advisories import load_advisories
    from ..crawler.execution import load_page_execution, summarize_page_execution, url_identity
    from ..evidence.screenshot_ledger import load_capture_accounting

    page_execution = load_page_execution(conn, scan_id)
    page_execution_summary = summarize_page_execution(page_execution, crawl_ledger["total"])
    page_execution_summary.update(
        {
            "discovery_states": crawl_ledger["counts"],
            "discovery_failed": sum(
                crawl_ledger["counts"].get(key, 0) for key in ("FAILED", "BLOCKED")
            ),
            "redirects": crawl_ledger["counts"].get("REDIRECTED", 0),
            "duplicates": crawl_ledger["counts"].get("DUPLICATE", 0),
            "excluded_or_skipped_during_discovery": crawl_ledger["counts"].get("SKIPPED", 0),
        }
    )
    comparison_execution = {}
    for page_id, record in page_execution.items():
        comparison_execution[record["requested_url_hash"]] = {
            "coverage": record["coverage"],
            "audit_mode": record.get("audit_mode"),
            "executed_rules": sorted(
                {
                    r[0]
                    for r in conn.execute(
                        "SELECT DISTINCT rule_id FROM check_results WHERE page_id=? "
                        "AND result IN "
                        "('PASS','FAIL','NEEDS_REVIEW','INCONCLUSIVE','NOT_APPLICABLE')",
                        (page_id,),
                    )
                }
            ),
            "failed_stages": sorted(record.get("failed_stages") or {}),
        }
    screenshot_accounting = load_capture_accounting(conn, scan_id)
    ai_advisories = load_advisories(conn, scan_id)
    resolved_findings = [f for f in findings if f.get("finding_status") == "RESOLVED"]
    findings = [f for f in findings if f.get("finding_status") != "RESOLVED"]
    page_set = PageSet.from_db(conn, scan_id)
    # Include failed, pending and skipped resources with explicit completeness.
    pages = [
        _row_dict(row)
        for row in conn.execute(
            "SELECT * FROM pages WHERE scan_id = ? ORDER BY id", (scan_id,)
        ).fetchall()
    ]
    for p in pages:
        p["page_url_key"] = url_identity(p["url"])
        p["execution"] = page_execution[int(p["id"])]
        p["audit_completeness"] = p["execution"]["coverage"]
        p["url"] = sanitize_url(p.get("url"))
        try:
            p["journeys"] = (
                json.loads(p["journeys"])
                if isinstance(p.get("journeys"), str)
                else p.get("journeys") or []
            )
        except ValueError:
            p["journeys"] = []

    # Core metrics and matrices
    from ..scope import Journey, ScopeProfile, derive_draft_scope

    if scope_profile is None and scan["config_json"]:
        try:
            cfg_data = json.loads(scan["config_json"])
            if cfg_data.get("scope"):
                scope_profile = ScopeProfile.from_dict(cfg_data["scope"])
            elif cfg_data.get("scope_file"):
                scope_profile = ScopeProfile.load(cfg_data["scope_file"])
        except Exception:
            pass

    if scope_profile is None:
        distinct_journeys = set()
        for f in findings:
            for j in f.get("journeys", []):
                if j and j != "unscoped":
                    distinct_journeys.add(j)
        for p in pages:
            p_j = p.get("journeys")
            if p_j:
                try:
                    p_j_list = json.loads(p_j) if isinstance(p_j, str) else p_j
                    for j in p_j_list:
                        if j and j != "unscoped":
                            distinct_journeys.add(j)
                except Exception:
                    pass
        if distinct_journeys:
            scope_profile = ScopeProfile(
                journeys=[Journey(name=j, priority="normal") for j in sorted(distinct_journeys)]
            )
        else:
            scope_profile = derive_draft_scope(pages=pages)

    findings = finalize_findings(findings, pages, scope_profile)
    metrics = DecisionEngine(conn).metrics(scan_id)
    # The scan owns the persisted coverage cache. Reports and dashboard reads must not
    # rewrite archived evidence or commit transactions belonging to their callers.
    matrix = build_matrix(conn, scan_id, page_set=page_set, persist=False)
    summary_data, criterion_metrics, automation_summary = build_executive_summary(
        findings, matrix, inconclusive
    )
    manual_review_queue = build_manual_review_queue(
        inconclusive, matrix, pages, scope_profile=scope_profile
    )
    for item in manual_review_queue:
        item["ai_distribution"] = ai_distribution(item.get("occurrences") or [])
        item["page_breakdown"] = dict(
            Counter(o.get("page_url") or "Unknown page" for o in item.get("occurrences") or [])
        )
        if len(item.get("occurrences") or []) > 1:
            item["ai_classification"] = item["ai_reason"] = None
        if "deterministic" in str(item.get("confidence_display")) or "uncalibrated" in str(
            item.get("confidence_display")
        ):
            item["confidence_display"] = None
    manual_queue_pending = sum(
        1 for item in manual_review_queue if item.get("status") != "RESOLVED"
    )
    manual_queue_resolved = sum(
        1 for item in manual_review_queue if item.get("status") == "RESOLVED"
    )
    manual_queue_counts = {"pending": manual_queue_pending, "resolved": manual_queue_resolved}

    # Compute comprehensive image pixel capture metrics across all image checks executed in scan
    img_rows = conn.execute(
        """
        SELECT cr.detail, cr.rule_id, p.url
        FROM check_results cr
        JOIN pages p ON p.id = cr.page_id
        WHERE p.scan_id = ?
          AND cr.rule_id IN ('alt-text-quality', 'images-of-text', 'image-alt')
        """,
        (scan_id,),
    ).fetchall()

    pixels_captured_count = 0
    no_pixels_count = 0
    seen_img_keys: set[tuple[str, str, str]] = set()
    for r in img_rows:
        try:
            detail = json.loads(r["detail"] or "{}")
        except Exception:
            detail = {}
        loc = (
            detail.get("stable_locator")
            or detail.get("selector")
            or detail.get("image_url")
            or detail.get("src")
            or ""
        )
        if not loc and "nodes" in detail:
            nodes = detail.get("nodes", [])
            if nodes and isinstance(nodes, list):
                loc = str(nodes[0].get("target", ""))
        k = (str(r["url"]), str(r["rule_id"]), str(loc))
        if k in seen_img_keys:
            continue
        seen_img_keys.add(k)
        pix = detail.get("pixels_captured")
        if pix is True:
            pixels_captured_count += 1
        elif pix is False:
            no_pixels_count += 1

    if not seen_img_keys:
        # Fallback to inconclusive + findings if no DB check_results rows were found
        for it in inconclusive + findings:
            if str(it.get("rule_id")) not in ("alt-text-quality", "images-of-text", "image-alt"):
                continue
            detail = it
            raw_detail = it.get("detail")
            raw_check_detail = it.get("check_detail")
            if isinstance(raw_detail, str) and raw_detail.startswith("{"):
                with contextlib.suppress(Exception):
                    detail = json.loads(raw_detail)
            elif isinstance(raw_check_detail, str) and raw_check_detail.startswith("{"):
                with contextlib.suppress(Exception):
                    detail = json.loads(raw_check_detail)
            loc = str(
                detail.get("stable_locator") or it.get("stable_locator") or it.get("selector") or ""
            )
            k = (str(it.get("page_url") or it.get("url") or ""), str(it.get("rule_id")), loc)
            if k in seen_img_keys:
                continue
            seen_img_keys.add(k)
            pix = (
                detail.get("pixels_captured")
                if isinstance(detail, dict)
                else it.get("pixels_captured")
            )
            if pix is True:
                pixels_captured_count += 1
            elif pix is False:
                no_pixels_count += 1

    image_pixel_summary = {
        "total": len(seen_img_keys),
        "pixels_captured": pixels_captured_count,
        "no_pixels_captured": no_pixels_count,
    }
    from ..evidence.inventory import image_inventory_summary

    inventory_summary = image_inventory_summary(conn, scan_id)
    if inventory_summary is not None:
        image_pixel_summary = inventory_summary
    else:
        image_pixel_summary["not_attempted"] = (
            len(seen_img_keys) - pixels_captured_count - no_pixels_count
        )
        image_pixel_summary["accounting_basis"] = "Legacy image-check records, not DOM items"
        image_pixel_summary["limitations"] = "This historical scan predates full image accounting."
    cov_counts = matrix_counts(matrix)

    capability_counts = Counter(item.get("capability", "MANUAL") for item in matrix)
    execution_counts = Counter(item.get("execution_status", "NOT_EXECUTED") for item in matrix)
    outcome_counts = Counter(item.get("audit_outcome", "NOT_TESTED") for item in matrix)
    manual_review_counts = Counter(item.get("manual_review_needed", "YES") for item in matrix)
    _validate_report_accounting(
        matrix, criterion_metrics, automation_summary, outcome_counts, wcag_level=wcag_level
    )

    check_result_counts: Counter[str] = Counter(
        {
            str(row["result"]): int(row["count"])
            for row in conn.execute(
                """
                SELECT result, COUNT(*) AS count FROM (
                    SELECT cr.result FROM check_results cr
                    JOIN pages p ON p.id = cr.page_id WHERE p.scan_id = ?
                    UNION ALL
                    SELECT result FROM scan_check_results WHERE scan_id = ?
                ) GROUP BY result
                """,
                (scan_id, scan_id),
            ).fetchall()
        }
    )
    for result in (
        "PASS",
        "FAIL",
        "NEEDS_REVIEW",
        "INCONCLUSIVE",
        "NOT_APPLICABLE",
        "NOT_TESTED",
        "ERROR",
        "SKIPPED",
        "AI_ERROR",
    ):
        check_result_counts.setdefault(result, 0)
    _validate_check_accounting(metrics, check_result_counts)

    if not page_execution_summary["candidate_count"]:
        page_execution_summary["candidate_count"] = page_set.discovered_count
    crawl_scope_label = (
        f"{page_execution_summary['attempted']} attempted; "
        f"{page_execution_summary['fully_audited']} full automated pipelines, "
        f"{page_execution_summary['partially_audited']} partial, "
        f"{page_execution_summary['failed']} failed; "
        f"{page_execution_summary['candidate_count']} URL candidates recorded"
    )
    if page_execution_summary["unknown"]:
        crawl_scope_label += (
            f"; completeness unknown for {page_execution_summary['unknown']} historical pages"
        )

    scan_dict = _row_dict(scan)
    raw_scan_urls = scan_dict.get("urls")
    if raw_scan_urls:
        try:
            parsed_u = json.loads(raw_scan_urls)
            if isinstance(parsed_u, list):
                scan_dict["urls"] = ", ".join(sanitize_url(u) for u in parsed_u)
            elif isinstance(parsed_u, str):
                scan_dict["urls"] = sanitize_url(parsed_u)
            else:
                scan_dict["urls"] = sanitize_url(str(raw_scan_urls))
        except Exception:
            scan_dict["urls"] = sanitize_url(str(raw_scan_urls))

    # URL inventory JSON (linked from the template)
    output_dir = (
        artifact_output_dir if artifact_output_dir is not None else scan_dict.get("output_dir")
    )
    url_inventory_path = None
    findings_appendix_path = None
    if output_dir and write_sidecars:
        inventory_file = Path(output_dir) / f"url_inventory_{scan_id}.json"
        try:
            inventory_file.parent.mkdir(parents=True, exist_ok=True)
            _write_json_atomically(
                inventory_file,
                _sanitize_secrets_in_obj(
                    crawl_ledger if crawl_ledger["total"] else [p.get("url") for p in pages]
                ),
            )
            url_inventory_path = str(inventory_file)
        except OSError:
            LOGGER.warning(
                "Could not publish the URL inventory for scan %s", scan_id, exc_info=True
            )

        appendix_file = Path(output_dir) / f"findings_appendix_{scan_id}.json"
        try:
            appendix_file.parent.mkdir(parents=True, exist_ok=True)
            appendix_data = []
            for f in findings:
                for occ in f.get("occurrences", []):
                    appendix_data.append(
                        {
                            **occ,
                            "root_cause_id": f.get("public_id"),
                            "rule_id": f.get("rule_id"),
                            "wcag_criterion": f.get("wcag_criterion"),
                            "severity": f.get("severity"),
                            "priority": f.get("priority"),
                            "title": f.get("title"),
                            "page_url": occ.get("page_url"),
                            "selector": occ.get("selector"),
                            "occurrence_public_id": occ.get("public_id"),
                            "evidence_id": occ.get("evidence_id"),
                        }
                    )
            _write_json_atomically(appendix_file, _sanitize_secrets_in_obj(appendix_data))
            findings_appendix_path = str(appendix_file)
        except OSError:
            LOGGER.warning(
                "Could not publish the findings appendix for scan %s", scan_id, exc_info=True
            )

    # AI calls and cache hits from ai_runs
    ai_calls_row = conn.execute(
        """
        SELECT
            COUNT(*),
            SUM(CASE WHEN cache_hit = 1 THEN 1 ELSE 0 END),
            SUM(CASE WHEN cache_hit = 0 THEN 1 ELSE 0 END),
            SUM(CASE WHEN malformed = 1 OR final_state = 'ERROR' THEN 1 ELSE 0 END)
        FROM ai_runs WHERE scan_id = ?
        """,
        (scan_id,),
    ).fetchone()

    total_ai_runs = int(ai_calls_row[0] or 0)
    db_cache_hits = int(ai_calls_row[1] or 0)
    db_ai_calls = int(ai_calls_row[2] or 0)
    db_ai_errors = int(ai_calls_row[3] or 0)

    if total_ai_runs > 0 and db_ai_calls == 0 and db_cache_hits == 0:
        db_ai_calls = total_ai_runs

    check_ai_errors_row = conn.execute(
        """
        SELECT COUNT(*)
        FROM check_results cr
        JOIN pages p ON p.id = cr.page_id
        WHERE p.scan_id = ? AND cr.result = 'AI_ERROR'
        """,
        (scan_id,),
    ).fetchone()
    check_ai_errors = int(check_ai_errors_row[0] or 0) if check_ai_errors_row else 0

    finding_ai_errors_row = conn.execute(
        """
        SELECT COUNT(*)
        FROM findings f
        JOIN check_results cr ON cr.id = f.check_result_id
        JOIN pages p ON p.id = cr.page_id
        WHERE p.scan_id = ? AND f.status = 'AI_ERROR'
        """,
        (scan_id,),
    ).fetchone()
    finding_ai_errors = int(finding_ai_errors_row[0] or 0) if finding_ai_errors_row else 0

    total_ai_errors = max(db_ai_errors, check_ai_errors, finding_ai_errors)

    # Only actual provider requests contribute to request latency. Budget/preflight
    # failures and cache records can have local overhead without performing inference.
    request_latencies: list[float] = []
    persisted_retried_requests = 0
    for request_row in conn.execute(
        "SELECT parsed_decision, cache_hit, retried, latency_seconds "
        "FROM ai_runs WHERE scan_id = ?",
        (scan_id,),
    ):
        if request_row["cache_hit"]:
            continue
        try:
            parsed_request = json.loads(request_row["parsed_decision"] or "{}")
        except (TypeError, ValueError):
            parsed_request = {}
        parsed_request = parsed_request if isinstance(parsed_request, dict) else {}
        request_audit = parsed_request.get("_audit", {})
        request_audit = request_audit if isinstance(request_audit, dict) else {}
        # Historical records have no request marker; match the persisted-call
        # reconciliation fallback while respecting explicit false markers.
        request_sent = bool(
            request_audit.get("request_sent", parsed_request.get("request_sent", True))
        )
        if not request_sent:
            continue
        persisted_retried_requests += int(bool(request_row["retried"]))
        if request_row["latency_seconds"] is not None:
            request_latencies.append(float(request_row["latency_seconds"]))
    ai_profile_row = {
        "model_latency_seconds": sum(request_latencies),
        "avg_latency_seconds": (
            sum(request_latencies) / len(request_latencies) if request_latencies else 0.0
        ),
        "min_latency_seconds": min(request_latencies, default=0.0),
        "max_latency_seconds": max(request_latencies, default=0.0),
        "retried_requests": persisted_retried_requests,
    }

    # Reconcile telemetry counters:
    # 1. cache_lookups: total prompts checked against cache
    # 2. cache_hits: requests served from cache
    # 3. cache_misses: distinct prompt queries that missed cache
    # 4. inference_attempts / requests_sent: HTTP requests sent to provider (including retries)
    # 5. successful_responses: valid model responses parsed
    # 6. retried_requests: retry attempts due to invalid schema/zero confidence
    cache_lookups = (
        int(timings.get("ai_cache_lookups"))
        if timings and timings.get("ai_cache_lookups") is not None
        else total_ai_runs
    )
    cache_hits = (
        int(timings.get("ai_cache_hits"))
        if timings and timings.get("ai_cache_hits") is not None
        else db_cache_hits
    )
    cache_misses = (
        int(timings.get("ai_cache_misses"))
        if timings and timings.get("ai_cache_misses") is not None
        else db_ai_calls
    )
    if cache_lookups == 0 and (cache_hits > 0 or cache_misses > 0):
        cache_lookups = cache_hits + cache_misses

    retried_requests = (
        int(timings.get("ai_retries", timings.get("ai_total_retries", 0)))
        if timings and ("ai_retries" in timings or "ai_total_retries" in timings)
        else int(ai_profile_row["retried_requests"] or 0)
    )

    inference_attempts = (
        int(timings.get("ai_requests_sent"))
        if timings and timings.get("ai_requests_sent") is not None
        else int(timings.get("ai_call_count"))
        if timings and timings.get("ai_call_count") is not None
        else (cache_misses + retried_requests)
    )

    successful_responses = (
        int(timings.get("ai_successful_responses"))
        if timings and timings.get("ai_successful_responses") is not None
        else max(0, cache_misses - total_ai_errors)
    )

    wall_clock_inference_seconds = (
        float(timings.get("ai_inference_seconds"))
        if timings and timings.get("ai_inference_seconds") is not None
        else float(timings.get("ai_stage_seconds"))
        if timings and timings.get("ai_stage_seconds") is not None
        else float(timings.get("ai_pass_seconds"))
        if timings and timings.get("ai_pass_seconds") is not None
        else None
    )

    from ..ai.call_wrapper import summarize_persisted_calls

    persisted_ai = summarize_persisted_calls(conn, scan_id)
    telemetry_timings = timings or {}
    if telemetry_timings.get("ai_cache_lookups") is None:
        cache_lookups = persisted_ai["cache_lookups"]
    if telemetry_timings.get("ai_cache_hits") is None:
        cache_hits = persisted_ai["cache_hits"]
    if telemetry_timings.get("ai_cache_misses") is None:
        cache_misses = persisted_ai["cache_misses"]
    if all(telemetry_timings.get(key) is None for key in ("ai_requests_sent", "ai_call_count")):
        inference_attempts = persisted_ai["inference_attempts"]
    if telemetry_timings.get("ai_successful_responses") is None:
        successful_responses = persisted_ai["successful_responses"]
    if all(telemetry_timings.get(key) is None for key in ("ai_retries", "ai_total_retries")):
        retried_requests = persisted_ai["total_retries"]
    total_ai_errors = max(
        total_ai_errors, persisted_ai["failed_attempts"] + persisted_ai["blocked_without_request"]
    )

    ai_runs_count = cache_misses

    models_list = persisted_ai["models_sent_to_provider"]
    try:
        scan_config = json.loads(scan["config_json"] or "{}")
    except (TypeError, ValueError):
        scan_config = {}
    ai_requested = scan_config.get("ai_analysis_enabled")
    ai_enabled = bool(ai_requested) or bool(models_list) or inference_attempts > 0 or cache_hits > 0
    models_display = (
        ", ".join(sorted(models_list))
        if models_list
        else ("Enabled; no successful inference recorded" if ai_enabled else "AI: disabled")
    )

    if ai_enabled and (cache_misses > 0 or inference_attempts > 0 or cache_hits > 0):
        query_str = f"{cache_misses} cache miss{'es' if cache_misses != 1 else ''}"
        if inference_attempts > cache_misses:
            query_str += (
                f" [{inference_attempts} inference attempts incl. {retried_requests} retries]"
            )
        elif inference_attempts > 0:
            query_str += (
                f" [{inference_attempts} inference attempt{'s' if inference_attempts != 1 else ''}]"
            )
        cache_part = f", {cache_hits} cached" if cache_hits > 0 else ""
        evaluation_engines = (
            f"axe-core 4.10.2 + Custom Heuristics + Local AI Analysis ({query_str}{cache_part})"
        )
    elif ai_enabled:
        evaluation_engines = (
            "axe-core 4.10.2 + Custom Heuristics; AI enabled, no inference recorded"
        )
    else:
        evaluation_engines = (
            "axe-core 4.10.2 + WCAG Semantic Heuristics (Deterministic Suite • AI: disabled)"
        )

    # AI triage dispositions are independent of verified source remediation.
    ai_triage_summary = None
    all_findings_rows = conn.execute(
        """
        SELECT f.*, (
            SELECT e.actor FROM finding_lifecycle_events e
            WHERE e.finding_id = f.id AND e.previous_state IS NOT NULL
              AND json_extract(e.previous_state, '$.finding_status')
                  != json_extract(e.current_state, '$.finding_status')
            ORDER BY e.id DESC LIMIT 1
        ) AS latest_transition_actor
        FROM findings f
        LEFT JOIN check_results cr ON cr.id = f.check_result_id
        LEFT JOIN pages p ON p.id = cr.page_id
        LEFT JOIN scan_check_results scr ON scr.id = f.scan_check_result_id
        WHERE p.scan_id = ? OR scr.scan_id = ?
        """,
        (scan_id, scan_id),
    ).fetchall()

    open_states = {"OPEN", "CONFIRMED", "NEEDS_REVIEW"}
    current_triage = []
    for row in all_findings_rows:
        # A verdict alone does not identify its producer. In particular, code
        # rules also write triage_verdict, and later human decisions take priority.
        producer = str(row["source"] or "").strip().lower()
        latest_actor = str(row["latest_transition_actor"] or "").strip().lower()
        if producer != "ai-triage" or latest_actor not in {"", "ai-triage"}:
            continue
        current_triage.append((get_finding_lifecycle(row)["finding_status"], row["triage_verdict"]))

    resolved_fp = sum(
        1
        for state, verdict in current_triage
        if state == "FALSE_POSITIVE" and verdict == "likely_false_positive"
    )
    confirmed = sum(
        1
        for state, verdict in current_triage
        if state in {"OPEN", "CONFIRMED"} and verdict == "confirmed"
    )
    escalated = sum(
        1
        for state, verdict in current_triage
        if state in {"OPEN", "NEEDS_REVIEW"} and verdict == "needs_human"
    )
    total_triaged = resolved_fp + confirmed + escalated

    if total_triaged > 0 or ai_runs_count > 0:
        open_after = sum(
            1
            for row in all_findings_rows
            if get_finding_lifecycle(row)["finding_status"] in open_states
        )
        # This is a counterfactual disposition count, not a historical scan
        # snapshot: add back only current false positives attributed to model triage.
        open_before = open_after + resolved_fp
        ai_triage_summary = {
            "total": total_triaged,
            "resolved_fp": resolved_fp,
            "confirmed": confirmed,
            "escalated": escalated,
            "open_before": open_before,
            "open_after": open_after,
            "count_basis": "Current canonical findings and recorded AI triage producer",
            "open_before_basis": (
                "Current open findings plus current AI false-positive dispositions"
            ),
            "resolution_scope": "triage_disposition_only",
            "source_repairs": 0,
        }

    # Compatibility metric: assessment disposition rate, never source repair.
    resolved_count = confirmed + resolved_fp
    if total_triaged > 0:
        resolution_rate = resolved_count / total_triaged
        resolution_rate_display = (
            f"{resolution_rate * 100:.1f}% ({resolved_count}/{total_triaged}) "
            "triage dispositions; not source repairs"
        )
    else:
        resolution_rate = None
        resolution_rate_display = "n/a (0 current AI-attributed triage dispositions)"

    suggestions_accepted = ai_advisories["state_counts"].get("ACCEPTED", 0)
    suggestions_rejected = ai_advisories["state_counts"].get("REJECTED", 0)

    review_items_resolved = suggestions_accepted + suggestions_rejected
    total_ai_lookups = cache_hits + cache_misses
    cache_hit_ratio = round(cache_hits / total_ai_lookups, 4) if total_ai_lookups > 0 else 0.0
    cache_hit_ratio_display = f"{cache_hit_ratio * 100:.1f}%"
    prompt_version = IMAGE_TRIAGE_PROMPT_VERSION

    ai_metrics = {
        "resolution_rate": resolution_rate,
        "resolution_rate_display": resolution_rate_display,
        "resolved_count": resolved_count,
        "total_heuristic": total_triaged,
        "confirmed": confirmed,
        "false_positive": resolved_fp,
        "escalated": escalated,
        "cache_lookups": cache_lookups,
        "cache_hits": cache_hits,
        "cache_misses": cache_misses,
        "cache_hit_ratio": cache_hit_ratio,
        "cache_hit_ratio_display": cache_hit_ratio_display,
        "review_items_resolved": review_items_resolved,
        "suggestions_accepted": suggestions_accepted,
        "suggestions_rejected": suggestions_rejected,
        "prompt_version": prompt_version,
        "image_pixels_captured": image_pixel_summary["pixels_captured"],
        "image_pixels_failed": image_pixel_summary["no_pixels_captured"],
        "image_pixel_summary": (
            f"{image_pixel_summary['pixels_captured']} captured / "
            f"{image_pixel_summary['no_pixels_captured']} failed"
        ),
        "inference_attempts": inference_attempts,
        "successful_responses": successful_responses,
        "retried_requests": retried_requests,
        "calls": cache_misses,
        "inference_calls": inference_attempts,
        "total_prompts": cache_lookups,
        "ai_errors": total_ai_errors,
        "failed_attempts": persisted_ai["failed_attempts"],
        "blocked_without_request": persisted_ai["blocked_without_request"],
        "suggestions_generated": (timings.get("ai_suggestions_generated") if timings else None),
        "suggestions_displayed": (timings.get("ai_suggestions_displayed") if timings else None),
        "timeout_count": persisted_ai["timeout_count"],
        "models_used": models_display,
        "summed_model_latency_seconds": round(
            float(ai_profile_row["model_latency_seconds"] or 0), 3
        ),
        "wall_clock_inference_seconds": (
            round(wall_clock_inference_seconds, 3)
            if wall_clock_inference_seconds is not None
            else None
        ),
    }
    ai_metrics["advisory_state_counts"] = ai_advisories["state_counts"]
    ai_metrics["advisory_review_decisions"] = ai_advisories["review_decisions"]
    ai_metrics["cache_invalidations"] = persisted_ai.get("cache_invalidations", 0)
    ai_metrics["token_usage"] = persisted_ai.get("token_usage")
    ai_metrics["blocked_reason_distribution"] = (
        persisted_ai.get("blocked_reason_distribution") or {}
    )

    # Total runtime
    runtime_seconds = None
    if timings and timings.get("total_seconds") is not None:
        runtime_seconds = float(timings["total_seconds"])
    elif scan and "runtime_seconds" in dict(scan) and scan["runtime_seconds"] is not None:
        runtime_seconds = float(scan["runtime_seconds"])
    else:
        try:
            r_row = conn.execute(
                "SELECT runtime_seconds FROM scans WHERE id = ?", (scan_id,)
            ).fetchone()
            if r_row and r_row[0] is not None:
                runtime_seconds = float(r_row[0])
        except Exception:
            runtime_seconds = None

    if runtime_seconds is not None:
        if runtime_seconds >= 60:
            m = int(runtime_seconds // 60)
            s = runtime_seconds % 60
            runtime_display = f"{m}m {s:.1f}s"
        else:
            runtime_display = f"{runtime_seconds:.2f}s"
    else:
        runtime_display = "n/a"

    embedded_profile = dict(timings or {})
    for report_stage in (
        "report_generation_seconds",
        "report_html_seconds",
        "report_pdf_seconds",
        "report_json_seconds",
    ):
        embedded_profile.pop(report_stage, None)
    scan_metrics = {
        "runtime_scope": "Audit before report export; final total is in performance_profile.json",
        "runtime_seconds": runtime_seconds,
        "runtime_display": runtime_display,
        "profile": embedded_profile,
    }

    scan_metrics["ai_request_profile"] = {
        "request_records": cache_lookups,
        "cache_lookups": cache_lookups,
        "cache_hits": cache_hits,
        "cache_misses": cache_misses,
        "cache_hit_ratio": cache_hit_ratio,
        "cache_hit_ratio_display": cache_hit_ratio_display,
        "prompt_version": prompt_version,
        "review_items_resolved": review_items_resolved,
        "suggestions_accepted": suggestions_accepted,
        "suggestions_rejected": suggestions_rejected,
        "inference_attempts": inference_attempts,
        "requests_sent": inference_attempts,
        "successful_responses": successful_responses,
        "retried_requests": retried_requests,
        "errors": total_ai_errors,
        "failed_attempts": persisted_ai["failed_attempts"],
        "blocked_without_request": persisted_ai["blocked_without_request"],
        "timeout_records": persisted_ai["timeout_count"],
        "model_latency_seconds": round(float(ai_profile_row["model_latency_seconds"] or 0), 3),
        "wall_clock_inference_seconds": (
            round(wall_clock_inference_seconds, 3)
            if wall_clock_inference_seconds is not None
            else None
        ),
        "model_latency_runtime_ratio": (
            round(float(ai_profile_row["model_latency_seconds"] or 0) / runtime_seconds, 4)
            if runtime_seconds
            else None
        ),
        "average_latency_seconds": round(float(ai_profile_row["avg_latency_seconds"] or 0), 3),
        "minimum_latency_seconds": round(float(ai_profile_row["min_latency_seconds"] or 0), 3),
        "maximum_latency_seconds": round(float(ai_profile_row["max_latency_seconds"] or 0), 3),
        "discrepancy_explanation": (
            f"{cache_lookups} cache lookups comprised {cache_hits} cache hits "
            f"and {cache_misses} cache misses. The {cache_misses} cache misses "
            f"executed {inference_attempts} model inference attempts "
            f"(including {retried_requests} retries). Summed model latency "
            f"({round(float(ai_profile_row['model_latency_seconds'] or 0), 1)}s) "
            "measures aggregated inference processing across attempts, "
            "distinct from total scan runtime."
        ),
    }

    scan_urls_list = [p.get("url", "") for p in pages]
    if scan_dict.get("urls"):
        scan_urls_list.append(str(scan_dict.get("urls")))
    reference_audit = _load_reference_audit(scan_urls_list)

    x_embedded = sum(1 for p in pages if p.get("render_quality") == "EMBEDDED_DOCUMENT_OPAQUE")
    y_total = len(pages)
    embedded_uninspectable_note = (
        f"{x_embedded} of {y_total} sampled pages were embedded documents "
        "that could not be inspected."
        if x_embedded > 0 and y_total > 0
        else None
    )

    open_findings = [
        f
        for f in findings
        if str(f.get("status") or "").upper() not in {"RESOLVED", "LIKELY_FALSE_POSITIVE"}
    ]
    summary_data = _summary(findings, inconclusive)
    summary_data["open_issues"] = len(open_findings)
    metrics["unique_findings_count"] = len(findings)
    metrics["open_findings_count"] = len(open_findings)
    metrics["total_occurrences"] = summary_data["total_occurrences"]

    cov_row = conn.execute("SELECT * FROM crawl_coverage WHERE scan_id = ?", (scan_id,)).fetchone()
    crawl_coverage = _row_dict(cov_row) if cov_row else None
    if crawl_coverage:
        with contextlib.suppress(Exception):
            crawl_coverage["discovered_count"] = page_set.discovered_count
            crawl_coverage["sampled_count"] = page_set.sampled_count
            crawl_coverage["skipped_template_count"] = page_set.inherited_count
            crawl_coverage["blocked_count"] = int(crawl_coverage.get("blocked_count") or 0)
            crawl_coverage["start_url_included"] = True
        if crawl_coverage.get("blocked_urls"):
            with contextlib.suppress(Exception):
                crawl_coverage["blocked_urls_data"] = json.loads(crawl_coverage["blocked_urls"])

    cluster_rows = conn.execute(
        "SELECT * FROM template_clusters WHERE scan_id = ? ORDER BY cluster_size DESC",
        (scan_id,),
    ).fetchall()
    template_clusters = []
    for r in cluster_rows:
        cd = _row_dict(r)
        if cd.get("urls"):
            with contextlib.suppress(Exception):
                u_raw = json.loads(cd["urls"])
                if isinstance(u_raw, list):
                    cd["urls_list"] = [sanitize_url(u) for u in u_raw]
                    cd["urls"] = json.dumps(cd["urls_list"])
        template_clusters.append(cd)

    doc_rows = conn.execute(
        """
        SELECT da.*, p.url AS page_url
        FROM document_audits da
        LEFT JOIN pages p ON p.id = da.page_id
        WHERE da.scan_id = ? ORDER BY da.id
        """,
        (scan_id,),
    ).fetchall()
    document_audits = []
    from ..checks.pdf_checker import load_pdf_stage_counts

    document_stage_counts = load_pdf_stage_counts(conn, scan_id)
    for r in doc_rows:
        # Stringifying SQLite 0 flags makes them truthy and changes PDF findings.
        dd = {
            key: _safe_text(value, key=key) if isinstance(value, str) else value
            for key, value in dict(r).items()
        }
        raw_res: dict[str, Any] = {}
        if dd.get("raw_details"):
            with contextlib.suppress(Exception):
                raw_res = json.loads(dd["raw_details"])
        raw_res = raw_res if isinstance(raw_res, dict) else {}
        summary = raw_res.get("summary", {})
        summary = summary if isinstance(summary, dict) else {}
        dd["download_status"] = summary.get("fetch_status", "LEGACY_UNRECORDED")
        dd["parse_status"] = summary.get("parse_status", "LEGACY_UNRECORDED")
        dd["accessibility_status"] = summary.get("accessibility_status", "UNKNOWN")
        dd["document_key"] = str(summary.get("resource_key") or dd.get("url") or dd["id"])
        dd["resolved_url"] = sanitize_url(summary.get("resolved_url") or dd.get("url"))
        dd["retrieval_status"] = summary.get("retrieval_status") or dd["download_status"]
        dd["parse_reason"] = summary.get("parse_reason") or ""
        dd["text_extraction_status"] = summary.get("text_extraction_status") or "UNRECORDED"
        dd["error"] = summary.get("error") or ""
        dd["transport_attempts"] = summary.get("transport_attempts") or []
        host = next((p for p in pages if p.get("url") == sanitize_url(dd.get("page_url"))), {})
        doc_journeys = list(host.get("journeys") or [])
        if scope_profile:
            for match in scope_profile.match_page_signals(
                str(dd.get("url") or ""),
                str(dd.get("title") or summary.get("title") or ""),
                [{"kind": "document_title", "value": str(dd.get("file_name") or "")}],
            ):
                if match["journey"] not in doc_journeys:
                    doc_journeys.append(match["journey"])
        dd["journeys"] = doc_journeys
        dd["in_scope"] = bool(doc_journeys) if scope_profile and scope_profile.journeys else True

        # Handle documents that could not be downloaded/fetched
        is_fetch_failed = (
            summary.get("fetch_status") == "FAILED"
            or (summary.get("status") == "NOT_TESTED" and not summary.get("fetch_status"))
            or int(dd.get("file_size_bytes") or 0) == 0
            or "could not fetch" in str(summary.get("error") or "").lower()
        )
        parse_failed = summary.get("parse_status") == "FAILED"
        stage_unknown = (
            summary.get("parse_status") != "COMPLETED"
            or summary.get("accessibility_status") != "COMPLETED"
        )
        if is_fetch_failed or parse_failed or stage_unknown:
            fetch_err = summary.get("error") or (
                "Parsing or accessibility execution proof was not recorded"
                if stage_unknown and not is_fetch_failed
                else "could not fetch document"
            )
            clean_doc_url = sanitize_url(dd.get("url") or summary.get("url"))
            raw_file_name = (
                dd.get("file_name")
                or summary.get("file_name")
                or clean_doc_url.rsplit("/", 1)[-1]
                or "document.pdf"
            )
            file_name = sanitize_url(raw_file_name)
            doc_title = dd.get("title") or summary.get("title")
            if not doc_title or doc_title.lower() == file_name.lower():
                doc_title = summary.get("display_title") or doc_title or file_name
            host_page = dd.get("page_url") or summary.get("host_page_url") or ""

            dd["document_url"] = clean_doc_url
            dd["file_name"] = file_name
            dd["title"] = doc_title
            dd["host_page"] = sanitize_url(host_page)
            dd["page_url"] = sanitize_url(host_page)
            dd["audit_outcome"] = "NOT_TESTED"
            dd["issues_list"] = [fetch_err]
            dd["content_type"] = (
                "Parsing failed"
                if parse_failed
                else "Execution unknown"
                if stage_unknown and not is_fetch_failed
                else "Not fetched"
            )
            dd["forms_display"] = "N/A"
            dd["bookmarks_display"] = "N/A"
            dd["is_tagged"] = False
            dd["lang"] = ""
            dd["detected_lang"] = ""
            if is_fetch_failed or summary.get("parse_status") != "COMPLETED":
                # Storage defaults or failed extraction cannot establish content type.
                dd["is_image_only"] = None
                dd["is_tagged"] = None
                dd["extraction_method"] = "Not tested"
                dd["tagging_source"] = "Not tested"
                dd["text_pages_display"] = "Unknown"
                dd["language_source"] = "Not tested"
            document_audits.append(dd)
            continue

        # 1. Sanitized File Name & URL
        clean_doc_url = sanitize_url(dd.get("url") or summary.get("url"))
        raw_file_name = (
            dd.get("file_name")
            or summary.get("file_name")
            or clean_doc_url.rsplit("/", 1)[-1]
            or "document.pdf"
        )
        file_name = sanitize_url(raw_file_name)
        dd["document_url"] = clean_doc_url
        dd["file_name"] = file_name

        # 2. Document Title
        doc_title = dd.get("title") or summary.get("title")
        if not doc_title or doc_title.lower() == file_name.lower():
            doc_title = summary.get("display_title") or doc_title or file_name
        dd["title"] = doc_title

        # 3. Host Page (always the page URL hosting this document)
        host_page = dd.get("page_url") or summary.get("host_page_url") or ""
        dd["host_page"] = sanitize_url(host_page)
        dd["page_url"] = sanitize_url(host_page)

        # 4. Tagged (boolean)
        is_tagged = bool(dd.get("is_tagged") or summary.get("is_tagged"))
        dd["is_tagged"] = is_tagged

        # 5. Language (/Lang in catalog)
        catalog_lang = dd.get("catalog_lang") or summary.get("catalog_lang") or ""
        dd["lang"] = catalog_lang

        # 6. Detected Language
        detected_lang = dd.get("detected_lang") or summary.get("detected_lang") or ""
        dd["detected_lang"] = detected_lang

        # 7. Content Type (Text vs Image-Only)
        is_image_only = bool(dd.get("is_image_only") or summary.get("is_image_only"))
        dd["is_image_only"] = is_image_only
        dd["content_type"] = "Image-only" if is_image_only else "Text"

        # 8. Bookmarks (pages > 20)
        page_count = int(dd.get("page_count") or summary.get("page_count") or 0)
        has_bookmarks = dd.get("has_bookmarks")
        if has_bookmarks is None:
            has_bookmarks = summary.get("has_bookmarks")
        if page_count <= 20:
            dd["bookmarks_display"] = "N/A (≤20 pgs)"
        elif has_bookmarks:
            dd["bookmarks_display"] = "Yes"
        else:
            dd["bookmarks_display"] = "Missing"

        # 9. Form Fields (count + missing /TU)
        form_field_count = summary.get("form_field_count", 0)
        missing_tu_count = summary.get("missing_tu_count", 0)
        forms_have_tooltips = bool(
            dd.get("forms_have_tooltips")
            if dd.get("forms_have_tooltips") is not None
            else summary.get("forms_have_tooltips", True)
        )
        if form_field_count == 0:
            dd["forms_display"] = "No forms"
        elif missing_tu_count == 0 and forms_have_tooltips:
            dd["forms_display"] = f"{form_field_count} fields (all /TU)"
        else:
            missing_cnt = missing_tu_count if missing_tu_count > 0 else 1
            dd["forms_display"] = f"{form_field_count} fields ({missing_cnt} missing /TU)"

        # 10. Status & Issues
        failing_checks: list[str] = []
        review_checks: list[str] = []

        if not is_tagged:
            failing_checks.append("Untagged PDF (SC 1.3.1)")
        has_title_meta = bool(dd.get("has_title") or summary.get("has_title"))
        display_doc_title = bool(dd.get("display_doc_title") or summary.get("display_doc_title"))
        if not has_title_meta or not display_doc_title:
            failing_checks.append("Missing /Title or DisplayDocTitle false (SC 2.4.2)")
        if not catalog_lang:
            failing_checks.append("Missing /Lang (SC 3.1.1)")
        else:
            lang_match = (
                dd.get("lang_match")
                if dd.get("lang_match") is not None
                else summary.get("lang_match")
            )
            if lang_match is False or lang_match == 0:
                failing_checks.append(
                    f"Language mismatch: specifies '{catalog_lang}', "
                    f"detected '{detected_lang}' (SC 3.1.1)"
                )
            elif not detected_lang:
                review_checks.append(f"Language unverified: specifies '{catalog_lang}' (SC 3.1.1)")
        if is_image_only:
            failing_checks.append("Image-only without text layer (SC 1.1.1)")
        if not forms_have_tooltips or missing_tu_count > 0:
            failing_checks.append("Form field missing /TU (SC 4.1.2)")
        if page_count > 20 and not has_bookmarks:
            failing_checks.append(f"Document has {page_count} pages but lacks bookmarks (SC 2.4.5)")
        if summary.get("error"):
            failing_checks.append(f"Document error: {summary['error']}")

        # Findings inside doc
        findings_in_doc = raw_res.get("findings", [])
        for f in findings_in_doc:
            crit = f.get("criterion", "")
            crit_label = f" (WCAG {crit})" if crit else ""
            rule_t = f.get("title", "")
            if f.get("result") == "FAIL":
                item_label = f"{rule_t}{crit_label}"
                if not any(
                    fc.startswith(rule_t) or (crit and f"SC {crit}" in fc) for fc in failing_checks
                ):
                    failing_checks.append(item_label)
            elif f.get("result") == "NEEDS_REVIEW":
                item_label = f"[Review] {rule_t}{crit_label}"
                if not any(
                    rc.startswith(rule_t) or (crit and f"SC {crit}" in rc) for rc in review_checks
                ):
                    review_checks.append(item_label)

        all_issues = failing_checks + review_checks
        dd["issues_list"] = all_issues

        # Strict outcome: never PASS if any fail
        if failing_checks:
            dd["audit_outcome"] = "FAIL"
        elif review_checks:
            dd["audit_outcome"] = "NEEDS_REVIEW"
        else:
            dd["audit_outcome"] = "PASS"

        document_audits.append(dd)

    opaque_or_blank_count = sum(
        1
        for p in pages
        if str(p.get("render_quality") or "").upper()
        in {"BLANK", "BLANK_CANVAS_ONLY", "EMBEDDED_DOCUMENT_OPAQUE", "OPAQUE"}
    )
    criteria_not_tested_list = [
        str(item.get("criterion")) for item in matrix if item.get("audit_outcome") == "NOT_TESTED"
    ]
    fetch_warnings = [
        (
            f"Document could not be fetched: "
            f"'{d.get('title') or d.get('file_name')}' ({d['issues_list'][0]})"
        )
        for d in document_audits
        if d.get("audit_outcome") == "NOT_TESTED" and d.get("issues_list")
    ]
    all_checks = [
        dict(row)
        for row in conn.execute(
            "SELECT cr.id,cr.criterion,cr.rule_id,cr.result,cr.detail,p.url,"
            "'page' AS execution_kind FROM check_results cr "
            "JOIN pages p ON p.id=cr.page_id WHERE p.scan_id=? "
            "UNION ALL "
            "SELECT scr.id,scr.criterion,scr.rule_id,scr.result,scr.detail,NULL AS url,'scan' "
            "FROM scan_check_results scr WHERE scr.scan_id=?",
            (scan_id, scan_id),
        )
    ]
    register_issues = (reference_audit or {}).get("issues", []) + manual_observations
    manual_reconciliation = reconcile_register(register_issues, all_checks, pages)
    for issue in (reference_audit or {}).get("issues", []):
        issue["baseline_status"] = issue.get("status")
        issue["users_affected"] = user_groups(
            issue.get("user_group") or issue.get("users_affected")
        )
    if reference_audit:
        reference_audit["reporting_notes"] = (
            "Automated retests below use actual same-page/criterion check records from this scan. "
            "NOT_TESTED means no usable automated retest was recorded; "
            "a human pass remains required. "
            "Baseline statuses and imported observations remain historical source statements. "
            "Criterion-level agreement does not establish element-level or site-wide repair."
        )
    for row in manual_reconciliation:
        if row["heuristic_gap"]:
            fetch_warnings.append(
                f"Heuristic gap: register issue {row['issue_number']} remains NOT FIXED "
                f"but same-page automated checks returned PASS ({row['url']})."
            )
    for warning in scan_config.get("tool_warnings") or []:
        fetch_warnings.append(
            str(warning.get("message") or warning) if isinstance(warning, dict) else str(warning)
        )
    confidence_and_limitations = {
        "pages_evaluated": page_set.sampled_count,
        "pages_discovered": page_set.discovered_count,
        "pages_skipped_template": page_set.inherited_count,
        "page_set_summary": crawl_scope_label,
        "opaque_or_blank_count": page_set.opaque_count,
        "criteria_not_tested_count": criterion_metrics.get("not_tested_count", 0),
        "criteria_not_tested_list": criteria_not_tested_list,
        "tool_warnings": fetch_warnings,
        "ai_block_reasons": (timings or {}).get("ai_block_reasons")
        or ai_metrics["blocked_reason_distribution"],
        "ai_enabled": ai_enabled,
        "ai_status_display": (
            f"AI: enabled ({ai_metrics.get('models_used') or 'Local Qwen'})"
            if ai_enabled
            else "AI: disabled"
        ),
    }

    # Journey scope partitioning (N4: journey-matched page counts use inspected pages only)
    in_scope_findings = [f for f in findings if f.get("in_scope", True)]
    out_of_scope_findings = [f for f in findings if not f.get("in_scope", True)]

    def _is_inspected(p: dict[str, Any]) -> bool:
        return (
            p.get("status") != "skipped_template_cluster"
            and p.get("audit_completeness") not in {"SKIPPED", "NOT_ATTEMPTED"}
        )

    def _is_skipped(p: dict[str, Any]) -> bool:
        return (
            p.get("status") == "skipped_template_cluster"
            or p.get("audit_completeness") == "SKIPPED"
        )

    sampled_for_map: dict[str, list[str]] = scan_config.get("template_sampled_for") or {}
    sampled_by_map: dict[str, str] = {}
    for sampled_u, skipped_list in sampled_for_map.items():
        for sk_u in skipped_list or []:
            sampled_by_map[sk_u] = sampled_u
    for p in pages:
        p_url = p.get("url") or ""
        if _is_skipped(p):
            p["sampled_by"] = sampled_by_map.get(p_url)
            p["inspection_state"] = "SKIPPED"
        elif p.get("audit_completeness") == "FAILED" or p.get("status") == "error":
            p["inspection_state"] = "FAILED"
        else:
            p["inspection_state"] = "INSPECTED"

    inspected_pages = [p for p in pages if _is_inspected(p)]
    skipped_pages = [p for p in pages if _is_skipped(p)]
    page_counts = {
        "discovered": max(page_set.discovered_count, len(pages)),
        "selected": len(pages),
        "inspected": len(inspected_pages),
        "skipped": len(skipped_pages),
    }

    in_scope_all_pages = [p for p in pages if p.get("in_scope") not in (0, False, "0")]
    in_scope_pages = [p for p in inspected_pages if p.get("in_scope") not in (0, False, "0")]
    out_of_scope_pages = [p for p in inspected_pages if p.get("in_scope") in (0, False, "0")]

    in_scope_docs = [d for d in document_audits if d.get("in_scope") not in (0, False, "0")]
    out_of_scope_docs = [d for d in document_audits if d.get("in_scope") in (0, False, "0")]

    journey_stats = []
    if scope_profile:
        for j in scope_profile.journeys:
            j_pages = [p for p in in_scope_all_pages if j.name in (p.get("journeys") or [])]
            j_docs = [d for d in in_scope_docs if j.name in (d.get("journeys") or [])]
            j_findings = [f for f in in_scope_findings if j.name in (f.get("journeys") or [])]
            coverage_gaps = [
                {
                    "type": "COVERAGE_GAP",
                    "url": p.get("url"),
                    "reason": p["execution"].get("state_reason") or p["audit_completeness"],
                }
                for p in j_pages
                if p["audit_completeness"]
                in {"FAILED", "PARTIAL", "UNKNOWN", "NOT_ATTEMPTED", "SKIPPED"}
            ] + [
                {
                    "type": "COVERAGE_GAP",
                    "url": d.get("document_url") or d.get("url"),
                    "reason": "; ".join(d.get("issues_list") or []),
                }
                for d in j_docs
                if d.get("audit_outcome") == "NOT_TESTED"
            ]
            journey_stats.append(
                {
                    "name": j.name,
                    "priority": j.priority,
                    "page_count": len(j_pages),
                    "doc_count": len({d["document_key"] for d in j_docs}),
                    "finding_count": len(j_findings),
                    "coverage_incomplete": bool(coverage_gaps) or not (j_pages or j_docs),
                    "coverage_gaps": coverage_gaps,
                    "url_patterns": j.url_patterns,
                    "documents": j.documents,
                }
            )

    scope_method_box = {
        "journeys": journey_stats,
        "pages_covered": [p.get("url") for p in in_scope_pages],
        "pages_covered_count": len(in_scope_pages),
        "docs_covered": [
            d.get("title") or d.get("file_name") or d.get("url") for d in in_scope_docs
        ],
        "docs_covered_count": len({d["document_key"] for d in in_scope_docs}),
        "docs_not_covered": [
            d.get("title") or d.get("file_name") or d.get("url") for d in out_of_scope_docs
        ],
        "docs_not_covered_count": len({d["document_key"] for d in out_of_scope_docs}),
        "pages_not_covered": [p.get("url") for p in out_of_scope_pages],
        "pages_not_covered_count": len(out_of_scope_pages),
        "notice": (
            "Out-of-scope areas were scanned but are not part of the audited scope; "
            "absence of findings there does not mean conformance."
        ),
    }

    in_scope_severity = Counter(item.get("severity") or "UNKNOWN" for item in in_scope_findings)
    in_scope_priority = Counter(item.get("priority") or "P4" for item in in_scope_findings)
    out_of_scope_severity = Counter(
        item.get("severity") or "UNKNOWN" for item in out_of_scope_findings
    )
    out_of_scope_priority = Counter(item.get("priority") or "P4" for item in out_of_scope_findings)

    scope_summary = {
        "total": len(findings),
        "pages_matched": len(in_scope_pages),
        "pages_inspected": page_counts["inspected"],
        "pages_skipped": page_counts["skipped"],
        "pages_total": len(pages),
        "in_scope": {
            "total": len(in_scope_findings),
            "p1": in_scope_priority.get("P1", 0),
            "p2": in_scope_priority.get("P2", 0),
            "p3": in_scope_priority.get("P3", 0),
            "p4": in_scope_priority.get("P4", 0),
            "critical": in_scope_severity.get("CRITICAL", 0),
            "high": in_scope_severity.get("HIGH", 0),
            "medium": in_scope_severity.get("MEDIUM", 0),
            "low": in_scope_severity.get("LOW", 0),
        },
        "out_of_scope": {
            "total": len(out_of_scope_findings),
            "p1": out_of_scope_priority.get("P1", 0),
            "p2": out_of_scope_priority.get("P2", 0),
            "p3": out_of_scope_priority.get("P3", 0),
            "p4": out_of_scope_priority.get("P4", 0),
            "critical": out_of_scope_severity.get("CRITICAL", 0),
            "high": out_of_scope_severity.get("HIGH", 0),
            "medium": out_of_scope_severity.get("MEDIUM", 0),
            "low": out_of_scope_severity.get("LOW", 0),
        },
    }
    executive_summary_counts = scope_summary

    prio_order = {"critical": 0, "high": 1, "normal": 2}
    sorted_journeys = sorted(
        scope_profile.journeys if scope_profile else [],
        key=lambda j: (prio_order.get(j.priority, 3), j.name),
    )
    section_a_journeys = []
    seen_fids = set()
    owners = {}
    for j in sorted_journeys:
        all_j_findings = [f for f in in_scope_findings if j.name in (f.get("journeys") or [])]
        j_findings = [f for f in all_j_findings if f.get("id") not in seen_fids]
        references = [
            {"root_cause_id": f["root_cause_id"], "journey": owners[f["id"]]}
            for f in all_j_findings
            if f.get("id") in seen_fids
        ]
        journey_coverage = next((s for s in journey_stats if s["name"] == j.name), {})
        section_a_journeys.append(
            {
                "name": j.name,
                "priority": j.priority,
                "findings": j_findings,
                "finding_count": len(j_findings),
                "references": references,
                "coverage_incomplete": journey_coverage.get("coverage_incomplete", False),
                "coverage_gaps": journey_coverage.get("coverage_gaps", []),
            }
        )
        for f in j_findings:
            seen_fids.add(f.get("id"))
            owners[f["id"]] = j.name

    untagged_in_scope = [f for f in in_scope_findings if f.get("id") not in seen_fids]
    if untagged_in_scope or not section_a_journeys:
        section_a_journeys.append(
            {
                "name": (
                    "General In-Scope Findings"
                    if section_a_journeys
                    else "Audited In-Scope Findings"
                ),
                "priority": "normal",
                "findings": untagged_in_scope if section_a_journeys else in_scope_findings,
                "finding_count": len(
                    untagged_in_scope if section_a_journeys else in_scope_findings
                ),
            }
        )

    from urllib.parse import urlparse

    from .catalogue import build_criterion_results, build_fix_plan, shorten_selector_for_display

    section_b_findings = list(out_of_scope_findings)
    suspected_urls = set(scan_config.get("suspected_test_content_urls") or [])
    _placeholder_href_re = re.compile(
        r"(?:article-123|lorem|href=[\"']https?://[^\"']*example\.com|"
        r"xss-test|mass-assign-test|security-tester|security-audit-test|verify-test)",
        re.IGNORECASE,
    )
    for finding in findings:
        raw_sel = str(finding.get("selector") or "")
        disp_sel = shorten_selector_for_display(
            raw_sel,
            dom_snippet=str(finding.get("dom_snippet") or finding.get("before_code") or ""),
            detail=finding.get("finding_detail") or finding.get("detail") or {},
            rule_id=str(finding.get("rule_id") or ""),
        )
        finding["display_selector"] = disp_sel
        if disp_sel and raw_sel and "data-a11y-" in raw_sel:
            for txt_key in ("severity_rationale", "description"):
                val = str(finding.get(txt_key) or "")
                if raw_sel in val:
                    finding[txt_key] = val.replace(raw_sel, disp_sel)
        for occ in finding.get("occurrences") or []:
            occ_sel = str(occ.get("selector") or "")
            occ["display_selector"] = shorten_selector_for_display(
                occ_sel,
                dom_snippet=str(occ.get("dom_snippet") or occ.get("html") or ""),
                rule_id=str(finding.get("rule_id") or ""),
            )
        f_host = (urlparse(str(finding.get("url") or "")).hostname or "").lower()
        snippet_text = " ".join(
            str(x or "")
            for x in (
                finding.get("dom_snippet"),
                finding.get("before_code"),
                finding.get("selector"),
                finding.get("url"),
            )
        )
        occ_texts = " ".join(
            f"{occ.get('page_url', '')} {occ.get('dom_snippet', '')} {occ.get('selector', '')}"
            for occ in (finding.get("occurrences") or [])
        )
        combined_text = f"{snippet_text} {occ_texts}"
        is_placeholder = bool(
            _placeholder_href_re.search(combined_text)
            and f_host not in {"example.com", "www.example.com", "127.0.0.1", "localhost"}
        )
        matched_suspected = suspected_urls.intersection(
            finding.get("affected_urls_list") or [finding.get("url")]
        )
        if matched_suspected or is_placeholder:
            finding["flags"] = list(
                dict.fromkeys((finding.get("flags") or []) + ["SUSPECTED_TEST_CONTENT"])
            )
    active_open_fail_root_causes = sum(
        f.get("outcome") == "FAIL" and "SUSPECTED_TEST_CONTENT" not in (f.get("flags") or [])
        for f in findings
    )
    content_count_views = []
    for exclude in (False, True):
        selected = [
            f
            for f in findings
            if not exclude or "SUSPECTED_TEST_CONTENT" not in (f.get("flags") or [])
        ]
        content_count_views.append(
            {
                "exclude_suspected": exclude,
                "root_causes": len(selected),
                "open_fail_root_causes": sum(f.get("outcome") == "FAIL" for f in selected),
                "priority": dict(Counter(f["priority"] for f in selected)),
                "severity": dict(Counter(f["severity"] for f in selected)),
            }
        )

    criterion_results = build_criterion_results(
        findings=findings,
        checks=all_checks,
        pages=pages,
        document_audits=document_audits,
        manual_review_queue=manual_review_queue,
        reconciliation_rows=manual_reconciliation,
        coverage_matrix=matrix,
        wcag_level=wcag_level,
    )
    rendered_rc_ids = {
        rc_id for cr in criterion_results for rc_id in (cr.get("root_cause_ids") or [])
    }
    excluded_test_findings = [
        f for f in findings if "SUSPECTED_TEST_CONTENT" in (f.get("flags") or [])
    ]
    other_findings = [
        f
        for f in findings
        if f.get("root_cause_id") not in rendered_rc_ids
        and "SUSPECTED_TEST_CONTENT" not in (f.get("flags") or [])
    ]
    verdict_counts_raw = Counter(cr["verdict"] for cr in criterion_results)
    verdict_grid_counts = {
        "NOT_MET": verdict_counts_raw.get("NOT_MET", 0),
        "NEEDS_VERIFICATION": verdict_counts_raw.get("NEEDS_VERIFICATION", 0),
        "NO_ISSUES_FOUND": verdict_counts_raw.get("NO_ISSUES_FOUND", 0),
        "MET_CONFIRMED": verdict_counts_raw.get("MET_CONFIRMED", 0),
        "NOT_APPLICABLE": verdict_counts_raw.get("NOT_APPLICABLE", 0),
        "NOT_TESTED": verdict_counts_raw.get("NOT_TESTED", 0),
        "incomplete_coverage": sum(1 for cr in criterion_results if cr.get("incomplete")),
    }
    non_quarantined_findings = [
        f for f in findings if "SUSPECTED_TEST_CONTENT" not in (f.get("flags") or [])
    ]
    active_summary, _, _ = build_executive_summary(
        non_quarantined_findings, matrix, inconclusive
    )
    active_in_scope = [f for f in non_quarantined_findings if f.get("in_scope", True)]
    active_out_scope = [f for f in non_quarantined_findings if not f.get("in_scope", True)]
    active_in_sev = Counter(item.get("severity") or "UNKNOWN" for item in active_in_scope)
    active_in_prio = Counter(item.get("priority") or "P4" for item in active_in_scope)
    active_out_sev = Counter(item.get("severity") or "UNKNOWN" for item in active_out_scope)
    active_out_prio = Counter(item.get("priority") or "P4" for item in active_out_scope)
    active_scope_summary = {
        "total": len(non_quarantined_findings),
        "pages_matched": scope_summary["pages_matched"],
        "pages_inspected": scope_summary["pages_inspected"],
        "pages_skipped": scope_summary["pages_skipped"],
        "pages_total": scope_summary["pages_total"],
        "in_scope": {
            "total": len(active_in_scope),
            "p1": active_in_prio.get("P1", 0),
            "p2": active_in_prio.get("P2", 0),
            "p3": active_in_prio.get("P3", 0),
            "p4": active_in_prio.get("P4", 0),
            "critical": active_in_sev.get("CRITICAL", 0),
            "high": active_in_sev.get("HIGH", 0),
            "medium": active_in_sev.get("MEDIUM", 0),
            "low": active_in_sev.get("LOW", 0),
        },
        "out_of_scope": {
            "total": len(active_out_scope),
            "p1": active_out_prio.get("P1", 0),
            "p2": active_out_prio.get("P2", 0),
            "p3": active_out_prio.get("P3", 0),
            "p4": active_out_prio.get("P4", 0),
            "critical": active_out_sev.get("CRITICAL", 0),
            "high": active_out_sev.get("HIGH", 0),
            "medium": active_out_sev.get("MEDIUM", 0),
            "low": active_out_sev.get("LOW", 0),
        },
    }
    pass_cnt = verdict_grid_counts["NO_ISSUES_FOUND"] + verdict_grid_counts["MET_CONFIRMED"]
    active_criterion_metrics = {
        **criterion_metrics,
        "fail_count": verdict_grid_counts["NOT_MET"],
        "review_count": verdict_grid_counts["NEEDS_VERIFICATION"],
        "pass_count": pass_cnt,
        "pass_headline": (
            f"{pass_cnt} criteria PASS on the pages where they ran "
            f"(median {page_counts['inspected']} pages; parsed documents counted separately)"
        ),
    }
    criterion_principles = [
        {
            "name": principle,
            "criteria": [cr for cr in criterion_results if cr["principle"] == principle],
        }
        for principle in ("Perceivable", "Operable", "Understandable", "Robust")
    ]
    fix_plan = build_fix_plan(findings)
    top_5_fixes = fix_plan[:5]
    not_tested_docs = sum(
        1 for d in document_audits if d.get("audit_outcome") == "NOT_TESTED"
    )
    plain_summary = (
        f"Automated testing of {page_counts['inspected']} of {page_counts['selected']} "
        f"selected page(s) found {verdict_grid_counts['NOT_MET']} rule(s) not met and "
        f"{verdict_grid_counts['NEEDS_VERIFICATION']} rule(s) needing human verification. "
        + (
            f"{page_counts['skipped']} page(s) were skipped by template sampling"
            if page_counts["skipped"]
            else "All selected pages were inspected"
        )
        + (
            f" and {not_tested_docs} document(s) could not be checked."
            if not_tested_docs
            else "."
        )
    )

    from ..server.branding import DEFAULT_BRANDING
    from .standards import (
        build_sebi_readiness_summary,
        load_standards_mapping,
        resolve_compliance_profile,
    )

    standards_map = load_standards_mapping()
    for row in matrix:
        st = standards_map.get(str(row.get("criterion") or "")) or {}
        row["is_17802_clause"] = st.get("is_17802_clause", "")
        row["gigw_3_0_guideline"] = st.get("gigw_3_0_guideline", "")
        row["en_301_549_clause"] = st.get("en_301_549_clause", "")
        row["sebi_circular_relevance"] = st.get("sebi_circular_relevance", "")

    comp_prof = resolve_compliance_profile(scan_config.get("compliance_profile"))
    sebi_summary = (
        build_sebi_readiness_summary(criterion_results, fix_plan)
        if comp_prof["show_sebi_summary"]
        else None
    )

    context = {
        "wcag_level": wcag_level,
        "criterion_count": len(criterion_results),
        "content_count_views": content_count_views,
        "report_schema_version": 3,
        "manual_reconciliation": manual_reconciliation,
        "page_summary": [
            {
                "url": p["url"],
                "status": p["execution"].get("page_state")
                or (
                    "OK"
                    if p["audit_completeness"] == "FULL"
                    else "FAILED"
                    if p["audit_completeness"] == "FAILED"
                    else p["audit_completeness"]
                ),
                "http_status": p["execution"].get("http_status"),
                "body_length": p["execution"].get("body_length"),
                "reason": p["execution"].get("state_reason"),
                "journeys": p["journeys"],
                "axe_violations": sum(
                    c["result"] == "FAIL" and bool(json.loads(c["detail"] or "{}").get("nodes"))
                    for c in all_checks
                    if c["url"] == p["url"]
                ),
                "heuristic_fails": sum(
                    c["result"] == "FAIL" and not json.loads(c["detail"] or "{}").get("nodes")
                    for c in all_checks
                    if c["url"] == p["url"]
                ),
                "review_items": sum(
                    c["result"] in {"NEEDS_REVIEW", "INCONCLUSIVE"}
                    for c in all_checks
                    if c["url"] == p["url"]
                ),
            }
            for p in pages
        ],
        "page_execution_summary": page_execution_summary,
        "page_execution": list(page_execution.values()),
        "screenshot_accounting": screenshot_accounting,
        "ai_advisories": ai_advisories,
        "comparison_provenance": scan_config.get("engine_provenance")
        or {
            "engine_fingerprint": None,
            "rule_fingerprint": None,
            "browser_fingerprint": None,
            "historical_provenance": "UNKNOWN",
        },
        "comparison_execution": comparison_execution,
        "scope_profile": scope_profile.to_dict() if scope_profile else None,
        "scope_method_box": scope_method_box,
        "scope_summary": scope_summary,
        "executive_summary_counts": executive_summary_counts,
        "page_counts": page_counts,
        "criterion_results": criterion_results,
        "criterion_principles": criterion_principles,
        "verdict_grid_counts": verdict_grid_counts,
        "fix_plan": fix_plan,
        "top_5_fixes": top_5_fixes,
        "active_open_fail_root_causes": active_open_fail_root_causes,
        "active_summary": active_summary,
        "active_scope_summary": active_scope_summary,
        "active_criterion_metrics": active_criterion_metrics,
        "plain_summary": plain_summary,
        "other_findings": other_findings,
        "excluded_test_findings": excluded_test_findings,
        "compliance_profile": comp_prof,
        "sebi_readiness_summary": sebi_summary,
        "auditor_verification": {"status": "AUTOMATED_PREAUDIT"},
        "branding": dict(DEFAULT_BRANDING),
        "auditor_false_positives": [],
        "in_scope_findings": in_scope_findings,
        "out_of_scope_findings": out_of_scope_findings,
        "section_a_journeys": section_a_journeys,
        "section_b_findings": section_b_findings,
        "scan": scan_dict,
        "pages": pages,
        "page_set": page_set.to_dict(),
        "ai_enabled": ai_enabled,
        "reference_audit": reference_audit,
        "embedded_documents_uninspectable_note": embedded_uninspectable_note,
        "crawl_scope_label": crawl_scope_label,
        "crawl_coverage": crawl_coverage,
        "template_clusters": template_clusters,
        "document_audits": document_audits,
        "document_stage_counts": document_stage_counts,
        "evaluation_engines": evaluation_engines,
        "ai_runs_count": ai_runs_count,
        "ai_triage_summary": ai_triage_summary,
        "ai_metrics": ai_metrics,
        "scan_metrics": scan_metrics,
        "criterion_metrics": criterion_metrics,
        "check_result_counts": dict(check_result_counts),
        "sampled_urls": [p.get("url") for p in pages],
        "findings": findings,
        "inconclusive": inconclusive,
        "summary": summary_data,
        "metrics": metrics,
        "coverage_matrix": matrix,
        "coverage_counts": cov_counts,
        "automation_summary": automation_summary,
        "manual_checklist": manual_review_queue,
        "manual_review_queue": manual_review_queue,
        "manual_queue_counts": manual_queue_counts,
        "image_pixel_summary": image_pixel_summary,
        "confidence_and_limitations": confidence_and_limitations,
        "opaque_or_blank_count": opaque_or_blank_count,
        "criteria_not_tested_list": criteria_not_tested_list,
        "generated_by": "a11y-audit automated pre-audit findings",
        "outcome_counts": dict(outcome_counts),
        "capability_counts": dict(capability_counts),
        "execution_counts": dict(execution_counts),
        "manual_review_counts": dict(manual_review_counts),
        "url_inventory_path": url_inventory_path,
        "findings_appendix_path": findings_appendix_path,
        "likely_false_positives": likely_false_positives or [],
        "manual_reviews": manual_reviews or [],
        "manual_observations": manual_observations,
        "crawl_ledger": crawl_ledger,
        "resolved_findings": resolved_findings,
        "lifecycle_counts": {
            dimension: dict(
                Counter(
                    get_finding_lifecycle(row)[dimension]
                    for row in conn.execute(
                        "SELECT f.* FROM findings f "
                        "LEFT JOIN check_results cr ON cr.id=f.check_result_id "
                        "LEFT JOIN pages p ON p.id=cr.page_id "
                        "LEFT JOIN scan_check_results scr ON scr.id=f.scan_check_result_id "
                        "WHERE p.scan_id=? OR scr.scan_id=?",
                        (scan_id, scan_id),
                    )
                )
            )
            for dimension in ("finding_status", "remediation_status", "verification_status")
        },
        "accounting": {
            "criterion_count": len(matrix),
            "criterion_outcomes": dict(outcome_counts),
            "executed_criteria": automation_summary["executed_count"],
            "not_executed_criteria": automation_summary["not_executed_count"],
            "element_check_outcomes": dict(check_result_counts),
            "element_check_total": sum(check_result_counts.values()),
            "unique_root_cause_issues": len(findings),
            "open_issues": len(open_findings),
            "occurrences": summary_data["total_occurrences"],
            "inconclusive_items": len(inconclusive),
            "manual_review_tasks": len(manual_reviews or []),
            "review_tasks": len(inconclusive) + len(manual_reviews or []),
        },
    }
    displayed_advisories = []
    seen_advisories = set()
    grouped_advisories: list[dict[str, Any]] = []
    grouped_advisory_map: dict[tuple[Any, ...], dict[str, Any]] = {}
    for item in manual_review_queue + findings:
        for occurrence in item.get("occurrences") or []:
            verdict = occurrence.get("ai_classification")
            if not verdict or occurrence.get("ai_status") in {"BLOCKED", "ERROR", "NOT_ATTEMPTED"}:
                continue
            key = (
                "image_purpose",
                occurrence.get("check_id") or occurrence.get("check_result_id"),
                occurrence.get("page_url"),
                occurrence.get("selector"),
            )
            if key in seen_advisories:
                continue
            seen_advisories.add(key)
            clean_sel = shorten_selector_for_display(
                str(occurrence.get("selector") or ""),
                dom_snippet=str(occurrence.get("html") or occurrence.get("dom_snippet") or ""),
            )
            adv_row = {
                "kind": "image_purpose",
                "verdict": verdict,
                "reason": occurrence.get("ai_reason"),
                "url": occurrence.get("page_url"),
                "selector": clean_sel or occurrence.get("selector"),
            }
            displayed_advisories.append(adv_row)

            img_sig = (
                occurrence.get("phash")
                or occurrence.get("image_sha256")
                or adv_row["selector"]
            )
            g_key = ("image_purpose", img_sig, verdict, occurrence.get("ai_reason") or "")
            g_entry = grouped_advisory_map.get(g_key)
            if g_entry is None:
                g_entry = {
                    **adv_row,
                    "occurrence_count": 1,
                    "page_urls": [adv_row["url"]] if adv_row["url"] else [],
                    "page_count": 1 if adv_row["url"] else 0,
                }
                grouped_advisory_map[g_key] = g_entry
                grouped_advisories.append(g_entry)
            else:
                g_entry["occurrence_count"] += 1
                if adv_row["url"] and adv_row["url"] not in g_entry["page_urls"]:
                    g_entry["page_urls"].append(adv_row["url"])
                    g_entry["page_count"] = len(g_entry["page_urls"])
    for advisory in ai_advisories.get("suggestions") or []:
        if advisory.get("kind") != "triage":
            continue
        suggestion = advisory.get("suggestion") or {}
        key = ("triage", advisory.get("finding_id"), json.dumps(suggestion, sort_keys=True))
        if key in seen_advisories:
            continue
        seen_advisories.add(key)
        triage_row = {
            "kind": "triage",
            "advisory_id": advisory.get("advisory_id"),
            "finding_reference": advisory.get("finding_id"),
            "verdict": suggestion.get("verdict") or "NEEDS_REVIEW",
            "reason": suggestion.get("reason") or suggestion.get("rationale"),
            "state": advisory.get("state"),
        }
        displayed_advisories.append(triage_row)
        grouped_advisories.append({**triage_row, "occurrence_count": 1, "page_count": 1})
    context["displayed_ai_advisories"] = displayed_advisories
    context["grouped_ai_advisories"] = grouped_advisories
    context["report_metrics"] = canonical_metrics(context)
    ai_metrics["legacy_generation_counters"] = {
        "ai_suggestions_generated": ai_metrics.get("suggestions_generated"),
        "ai_suggestions_displayed": ai_metrics.get("suggestions_displayed"),
    }
    ai_metrics["suggestions_generated"] = ai_metrics["suggestions_displayed"] = context[
        "report_metrics"
    ]["suggestions"]
    validate_metrics(context)
    return context


def render_report_html(
    conn: sqlite3.Connection,
    scan_id: int,
    timings: Mapping[str, Any] | None = None,
    *,
    report_detail: str = "readable",
) -> str:
    """Render HTML in memory. Only the technical template uses companion files."""
    f_data = _finding_data(conn, scan_id)
    findings = f_data[0]
    inconclusive = f_data[1]
    likely_fps = f_data[2] if len(f_data) > 2 else []
    manual_revs = f_data[3] if len(f_data) > 3 else []
    context = _report_context(
        conn,
        scan_id,
        findings,
        inconclusive,
        likely_false_positives=likely_fps,
        manual_reviews=manual_revs,
        timings=timings,
        write_sidecars=report_detail == "technical",
    )
    return _render_report_context(context, report_detail=report_detail)


def _render_report_context(
    context: Mapping[str, Any], *, report_detail: str = "readable"
) -> str:
    """Render the shared canonical report model to HTML."""
    if report_detail not in {"readable", "technical"}:
        raise ValueError("Report detail must be readable or technical.")
    name = "report_readable.html" if report_detail == "readable" else "report.html"
    environment = _template_environment()
    template = environment.get_template(name)
    from .readable import readable_report_sections

    # Review decisions may have changed the canonical findings since context creation.
    # Derive this presentation here; never export a duplicate/stale finding inventory.
    presentation = dict(context)
    presentation["readable_report"] = readable_report_sections(
        list(context.get("criterion_results") or []), list(context.get("findings") or [])
    )
    if report_detail == "readable":
        presentation = project_readable_presentation(presentation, environment, name)
    rendered = template.render(**_sanitize_secrets_in_obj(presentation))
    prose = _PresentationText()
    prose.feed(rendered)
    if _BANNED_WORDS.search(" ".join(prose.parts)):
        raise ValueError("Report contains prohibited compliance wording.")

    rendered = normalize_wcag_references(rendered)
    # Keep measured three-decimal ratios intact. Rounding 4.499:1 to 4.50:1
    # would visually turn a recorded failure into the apparent passing threshold.
    rendered = re.sub(
        r"(?<![\d.])(\d+(?:\.\d{1,2})?):1(?![\d:])",
        lambda m: f"{float(m[1]):.2f}:1", rendered,
    )
    lint_presentation(rendered)
    actual_cards = Counter(re.findall(r'<article[^>]*aria-labelledby="finding-([^\"]+)"', rendered))
    expected_cards = Counter(f["root_cause_id"] for f in context.get("findings", []))
    if actual_cards != expected_cards:
        raise ValueError("Rendered report must contain each root-cause card exactly once")
    return rendered


def validate_pdf_post_render(
    pdf_path: str | Path, *, html_content: str | None = None,
) -> None:
    """Post-render quality check on the final exported PDF text.

    Fails the build if any of these prohibited patterns appear:
    - aria-label="<rule-id>"
    - "accessible-fix"
    - "<!--"
    - "Once the HTML"
    - triple backticks (```)
    - "WCAG 2.1" (we target 2.2)
    - "Concise description"
    """
    import pypdf

    path = Path(pdf_path)
    if not path.exists():
        raise FileNotFoundError(f"PDF report not found for post-render validation: {path}")

    reader = pypdf.PdfReader(str(path))
    pdf_text = "".join(page.extract_text() or "" for page in reader.pages)

    forbidden_substrings = [
        'aria-label="<rule-id>"',
        'aria-label="link-name"',
        'aria-label="select-name"',
        "accessible-fix",
        "<!--",
        "Once the HTML",
        "```",
        "Concise description",
    ]
    for sub in forbidden_substrings:
        count = pdf_text.count(sub)
        if count > 0:
            raise ValueError(
                f"Post-render PDF check failed: prohibited pattern '{sub}' "
                f"appeared {count} time(s) in final PDF text ({path})."
            )

    # Standard versions are prose; recorded source may legitimately name one.
    version_text = pdf_text
    if html_content is not None:
        prose = _PresentationText()
        prose.feed(html_content)
        version_text = " ".join(prose.parts)
    if re.search(r"\bWCAG\s+2\.1\b(?!\.\d)", version_text):
        raise ValueError("Post-render PDF check failed: obsolete WCAG 2.1 version.")

    rule_id_label = re.search(
        r'aria-label=["\'](<rule-id>|[a-z0-9_-]+-(?:name|quality|alone|visible|contrast|size))["\']',
        pdf_text,
        re.IGNORECASE,
    )
    if rule_id_label:
        matched_str = rule_id_label.group(0)
        raise ValueError(
            f"Post-render PDF check failed: prohibited placeholder aria-label '{matched_str}' "
            f"found in final PDF text ({path})."
        )


def export_pdf(html_content: str, output_path: str | Path) -> Path:
    """Export report HTML to a PDF using the installed Playwright Chromium."""
    from playwright.sync_api import sync_playwright

    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(java_script_enabled=False, service_workers="block")
            page.route("**/*", lambda route: route.abort())
            page.set_default_timeout(120000)
            page.set_content(html_content, wait_until="load", timeout=120000)
            page.pdf(
                path=str(path),
                format="A4",
                print_background=True,
                tagged=True,
                outline=True,
                display_header_footer=True,
                header_template="<span></span>",
                footer_template=(
                    '<div style="font:8px Arial;color:#526574;width:100%;'
                    'text-align:center">Page <span class="pageNumber"></span>'
                    ' of <span class="totalPages"></span></div>'
                ),
                margin={"top": "16mm", "right": "14mm", "bottom": "16mm", "left": "14mm"},
            )
        finally:
            browser.close()

    # Run post-render quality check on final generated PDF text
    validate_pdf_post_render(path, html_content=html_content)

    return path


def export_docx(html_content: str, output_path: str | Path) -> Path:
    """Export a simple DOCX version when python-docx is installed."""
    try:
        from docx import Document
    except ImportError as exc:
        raise RuntimeError("DOCX export requires the optional python-docx package.") from exc
    document = Document()

    class _TextExtractor(HTMLParser):
        """Extract report prose without adding a DOCX parsing dependency."""

        def __init__(self) -> None:
            super().__init__()
            self.current: str | None = None
            self.parts: list[tuple[str, str]] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            if tag in {"h1", "h2", "h3", "p", "li"}:
                self.current = tag

        def handle_data(self, data: str) -> None:
            if self.current:
                if self.parts and self.parts[-1][0] == self.current:
                    self.parts[-1] = (self.current, f"{self.parts[-1][1]}{data}")
                else:
                    self.parts.append((self.current, data))

        def handle_endtag(self, tag: str) -> None:
            if tag == self.current:
                self.current = None

    extractor = _TextExtractor()
    extractor.feed(html_content)
    for tag, text in extractor.parts:
        text = " ".join(text.split())
        if tag in {"h1", "h2", "h3"}:
            document.add_heading(text, level=int(tag[1]))
        elif text:
            document.add_paragraph(text)
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(path)
    return path


def build_report(
    conn: sqlite3.Connection,
    scan_id: int,
    output_pdf: str | Path,
    *,
    output_docx: str | Path | None = None,
    timings: Mapping[str, Any] | None = None,
    timing_sink: Any = None,
    scope_profile: Any = None,
    finalizing_scan: bool = False,
) -> str:
    """Export saved evidence, preserving scan state unless called by the finishing scan."""
    f_data = _finding_data(conn, scan_id)
    context = _report_context(
        conn,
        scan_id,
        f_data[0],
        f_data[1],
        likely_false_positives=f_data[2] if len(f_data) > 2 else [],
        manual_reviews=f_data[3] if len(f_data) > 3 else [],
        timings=timings,
        scope_profile=scope_profile,
        artifact_output_dir=Path(output_pdf).parent,
    )
    # Only run_scan knows whether all scan stages have run. A standalone re-export
    # may be recovering evidence after interruption and cannot infer completion.
    if finalizing_scan and context["scan"].get("status") in {"running", "pending"}:
        context["scan"] = {**context["scan"], "status": "completed"}
    from .readable import readable_report_sections

    # The printable report and companion JSON retain every recorded location's
    # own evidence and proposed action, including explicit capture gaps.
    context["target_action_guides"] = readable_report_sections(
        list(context.get("criterion_results") or []), list(context.get("findings") or [])
    )["action_guides"]
    html_started = perf_counter()
    rendered = _render_report_context(context)
    if timing_sink is not None:
        timing_sink.report_html_seconds = perf_counter() - html_started
    pdf_started = perf_counter()
    export_pdf(rendered, output_pdf)
    if timing_sink is not None:
        timing_sink.report_pdf_seconds = perf_counter() - pdf_started

    # Export canonical JSON and HTML alongside PDF
    json_path = Path(output_pdf).with_suffix(".json")
    html_path = Path(output_pdf).with_suffix(".html")
    jira_csv_path = Path(output_pdf).parent / "jira_export.csv"
    try:
        json_started = perf_counter()
        clean_context = _sanitize_secrets_in_obj(project_report_json(context))
        validate_metrics(clean_context)
        _write_json_atomically(json_path, clean_context, default=str)
        html_path.write_text(rendered, encoding="utf-8")
        export_jira_csv(clean_context.get("findings", []), jira_csv_path)
        jira_sidecar = Path(output_pdf).with_suffix(".jira.csv")
        export_jira_csv(clean_context.get("findings", []), jira_sidecar)
        if timing_sink is not None:
            timing_sink.report_json_seconds = perf_counter() - json_started
    except Exception:
        LOGGER.exception("Failed exporting required secondary report formats")
        raise

    if output_docx is not None:
        export_docx(rendered, output_docx)
    return rendered
