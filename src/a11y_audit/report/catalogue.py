"""Static WCAG 2.2 AA, rule, and remediation catalogues plus Part B verdict/card builders."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from ..url_utils import sanitize_url

_REPO_ROOT = Path(__file__).resolve().parents[3]
_CATALOGUE_DIR = _REPO_ROOT / "catalogue"

_EFFORT_ORDER = {"S": 0, "M": 1, "L": 2}
_PRIORITY_ORDER = {"P1": 0, "P2": 1, "P3": 2, "P4": 3}

_VERDICT_MEANINGS = {
    "NOT_MET": (
        "Automated testing found at least one failure. "
        "The rule is not met until the issues below are fixed."
    ),
    "NEEDS_VERIFICATION": (
        "The tool found content this rule applies to but cannot decide on its own. "
        "An auditor must check the items listed."
    ),
    "NO_ISSUES_FOUND": (
        "Automated checks passed on {pages_checked} inspected page(s). "
        "Automated checks cover part of this rule; see What a human must still check."
    ),
    "MET_CONFIRMED": "An auditor confirmed this criterion is met.",
    "NOT_APPLICABLE": "No content of this type was found on the inspected pages.",
    "NOT_TESTED": "This rule was not evaluated.",
}

_VERDICT_LABELS = {
    "NOT_MET": "NOT MET",
    "NEEDS_VERIFICATION": "NEEDS VERIFICATION",
    "NO_ISSUES_FOUND": "NO ISSUES FOUND (automated)",
    "MET_CONFIRMED": "MET (auditor confirmed)",
    "NOT_APPLICABLE": "NOT APPLICABLE",
    "NOT_TESTED": "NOT TESTED",
}

_VERDICT_BADGE_CLASS = {
    "NOT_MET": "verdict-not-met",
    "NEEDS_VERIFICATION": "verdict-review",
    "NO_ISSUES_FOUND": "verdict-no-issues",
    "MET_CONFIRMED": "verdict-met",
    "NOT_APPLICABLE": "verdict-na",
    "NOT_TESTED": "verdict-not-tested",
}

_HASHED_CLASS_RE = re.compile(r"\.(svelte-|css-|sc-|jsx-|a11y-)[A-Za-z0-9_-]+")


@lru_cache(maxsize=2)
def load_criteria_catalogue(wcag_level: str = "AA") -> list[dict[str, Any]]:
    """Load 55 A/AA criteria, adding all 31 AAA criteria when requested."""
    if wcag_level not in {"AA", "AAA"}:
        raise ValueError("wcag_level must be AA or AAA.")
    path = _CATALOGUE_DIR / "wcag22_aa.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    criteria = list(data.get("criteria") or [])
    if wcag_level == "AAA":
        aaa_path = _CATALOGUE_DIR / "wcag22_aaa.yaml"
        aaa_data = yaml.safe_load(aaa_path.read_text(encoding="utf-8")) or {}
        criteria.extend(aaa_data.get("criteria") or [])
        criteria.sort(key=lambda item: tuple(int(n) for n in str(item["id"]).split(".")))
    return criteria


@lru_cache(maxsize=1)
def load_rules_catalogue() -> dict[str, dict[str, Any]]:
    """Load automated rule definitions keyed by rule id from catalogue/rules.yaml."""
    path = _CATALOGUE_DIR / "rules.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {str(r["id"]): dict(r) for r in (data.get("rules") or []) if r.get("id")}


@lru_cache(maxsize=1)
def load_remediation_catalogue() -> dict[str, dict[str, Any]]:
    """Load remediation templates keyed by template key from catalogue/remediation.yaml."""
    path = _CATALOGUE_DIR / "remediation.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {str(k): dict(v) for k, v in (data.get("templates") or {}).items()}


_HEX6_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_DATA_A11Y_ATTR_RE = re.compile(r"\[data-a11y-[a-z0-9_-]+=['\"][^'\"]*['\"]\]")


def _derive_selector_from_snippet(dom_snippet: str) -> str:
    """Derive a readable semantic CSS selector (tag.class or tag#id) from an HTML snippet."""
    snippet = (dom_snippet or "").strip()
    if not snippet:
        return ""
    tag_m = re.match(r"<([a-zA-Z0-9_-]+)\b([^>]*)", snippet)
    if not tag_m:
        return ""
    tag = tag_m.group(1).lower()
    attrs = tag_m.group(2)
    id_m = re.search(r'\bid=["\']([^"\']+)["\']', attrs)
    if id_m and id_m.group(1).strip():
        return f"{tag}#{id_m.group(1).strip()}"
    cls_m = re.search(r'\bclass=["\']([^"\']+)["\']', attrs)
    if cls_m:
        classes = [c.strip() for c in cls_m.group(1).split() if c.strip()]
        semantic_cls = [
            c for c in classes if not re.match(r"^(?:svelte|css|sc)-[a-z0-9]+$", c, re.I)
        ]
        chosen = semantic_cls[0] if semantic_cls else (classes[0] if classes else "")
        if chosen:
            return f"{tag}.{chosen}"
    name_m = re.search(r'\bname=["\']([^"\']+)["\']', attrs)
    if name_m and name_m.group(1).strip():
        return f'{tag}[name="{name_m.group(1).strip()}"]'
    return tag


def _pdf_component_label(finding: dict[str, Any], detail: dict[str, Any], snippet: str) -> str:
    """Extract readable PDF filename(s) for pdf-* rules rather than internal/HTML selectors."""
    files: list[str] = []
    for key in ("affected_files", "files"):
        val = detail.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, dict) and item.get("file_name"):
                    files.append(str(item["file_name"]))
                elif isinstance(item, str) and item.strip():
                    files.append(item.strip())
    for key in ("file_name", "document_url"):
        v = str(detail.get(key) or finding.get(key) or "").strip()
        if v:
            fname = v.rsplit("/", 1)[-1].split("?")[0]
            if fname and fname not in files:
                files.append(fname)
    title_str = str(finding.get("title") or detail.get("title") or "")
    for m in re.findall(r"([A-Za-z0-9_.-]+\.pdf)\b", f"{title_str} {snippet}", re.I):
        if m not in files:
            files.append(m)
    count_m = re.search(r"(\d+)\s+of\s+\d+", f"{title_str} {snippet}", re.I)
    if files:
        unique_files = list(dict.fromkeys(files))
        if count_m and int(count_m.group(1)) > len(unique_files):
            return f"{count_m.group(1)} PDF documents ({', '.join(unique_files[:2])}, ...)"
        if len(unique_files) == 1:
            return unique_files[0]
        return f"{len(unique_files)} PDF documents ({', '.join(unique_files[:2])})"
    if count_m:
        return f"{count_m.group(1)} PDF documents"
    return "audited PDF document"


def shorten_selector_for_display(
    selector: str,
    dom_snippet: str = "",
    detail: dict[str, Any] | None = None,
    rule_id: str = "",
) -> str:
    """Shorten brittle full DOM paths, strip data-a11y-* attrs, and fall back to HTML semantics."""
    if rule_id.startswith("pdf-") or (selector or "").strip().startswith("pdf:"):
        return _pdf_component_label({"rule_id": rule_id}, detail or {}, dom_snippet)

    sel = (selector or "").strip()
    sel = _DATA_A11Y_ATTR_RE.sub("", sel).strip()
    # Clean dangling combinators if any part became empty
    sel = re.sub(r"^(?:\s*>\s*)+|(?:\s*>\s*)+$", "", sel).strip()
    if sel and not re.fullmatch(r"[a-zA-Z0-9_-]+", sel):
        if sel.startswith("#"):
            return sel
        parts = [p.strip() for p in sel.split(" > ") if p.strip()]
        if len(parts) <= 3:
            return sel
        anchor_idx = 0
        for idx in range(len(parts) - 1, -1, -1):
            part = parts[idx]
            if "#" in part:
                anchor_idx = idx
                break
            cleaned = _HASHED_CLASS_RE.sub("", part)
            if "." in cleaned and not cleaned.endswith("."):
                anchor_idx = idx
                break
        if anchor_idx > 0:
            tail = " > ".join(
                (_HASHED_CLASS_RE.sub("", p) if "." in _HASHED_CLASS_RE.sub("", p) else p)
                for p in parts[anchor_idx:]
            )
            return tail
        return " > ".join(parts[-3:])

    derived = _derive_selector_from_snippet(dom_snippet)
    return derived or sel or "target element"


def criterion_verdict(
    outcomes: list[str],
    coverage: dict[str, Any],
    auditor_decisions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Derive the §B2 criterion verdict mechanically from stored outcomes and coverage.

    Precedence: NOT_MET > NEEDS_VERIFICATION > NO_ISSUES_FOUND > NOT_APPLICABLE > NOT_TESTED.
    An auditor decision overrides automated verdicts.
    """
    normalized = [str(o or "").upper() for o in outcomes if o]
    pages_skipped = int(coverage.get("pages_skipped") or 0)
    pages_failed = int(coverage.get("pages_failed") or 0)
    docs_failed = int(coverage.get("docs_failed") or 0)
    pages_checked = int(coverage.get("pages_checked") or 0)
    incomplete = bool(
        coverage.get("incomplete") or pages_skipped > 0 or pages_failed > 0 or docs_failed > 0
    )

    reasons: list[str] = list(coverage.get("reasons") or [])
    if pages_skipped > 0 and not any("skipped" in r.lower() for r in reasons):
        reasons.append(f"{pages_skipped} page(s) skipped")
    if pages_failed > 0 and not any("failed" in r.lower() for r in reasons):
        reasons.append(f"{pages_failed} page(s) failed to load")
    if docs_failed > 0 and not any("document" in r.lower() for r in reasons):
        reasons.append(f"{docs_failed} document(s) unavailable")

    if auditor_decisions and auditor_decisions.get("verdict"):
        verdict = str(auditor_decisions["verdict"])
    elif "FAIL" in normalized:
        verdict = "NOT_MET"
    elif "NEEDS_REVIEW" in normalized:
        verdict = "NEEDS_VERIFICATION"
    elif "PASS" in normalized:
        verdict = "NO_ISSUES_FOUND"
    elif normalized and all(o == "NOT_APPLICABLE" for o in normalized):
        verdict = "NOT_APPLICABLE"
    else:
        verdict = "NOT_TESTED"

    meaning = _VERDICT_MEANINGS.get(verdict, "").format(pages_checked=pages_checked)
    if verdict == "NOT_TESTED" and reasons:
        meaning = f"This rule was not evaluated ({'; '.join(reasons)})."

    return {
        "verdict": verdict,
        "label": _VERDICT_LABELS.get(verdict, verdict),
        "badge_class": _VERDICT_BADGE_CLASS.get(verdict, "verdict-not-tested"),
        "meaning": meaning,
        "incomplete": incomplete,
        "incomplete_summary": "; ".join(reasons) if incomplete and reasons else "",
        "reasons": reasons,
    }


class _SafeFormatDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _safe_format(template: str, mapping: _SafeFormatDict) -> str:
    """Format a remediation template string without crashing on literal CSS braces."""
    try:
        return template.format_map(mapping)
    except (ValueError, KeyError):
        out = template
        for k, v in mapping.items():
            out = out.replace("{" + str(k) + "}", str(v))
        return out


def _duplicate_link_guidance(detail: dict[str, Any], link_name: str) -> str:
    """Use the detector's distinct destination list, never a repeated root href."""
    raw = detail.get("destinations")
    if not isinstance(raw, list):
        raw = [detail.get("href_a"), detail.get("href_b")]
    destinations: list[str] = []
    for url in raw:
        if not isinstance(url, str) or not url.strip():
            continue
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            continue
        public = sanitize_url(url)
        if public and public not in destinations:
            destinations.append(public)
    action = (
        "Give each link descriptive text or visually hidden context that identifies "
        "its intended destination."
    )
    if len(destinations) < 2:
        return "Check the original links and confirm their distinct destinations. " + action
    label = f'Links named "{link_name}"' if link_name else "These links"
    return f"{label} lead to " + " and ".join(destinations[:2]) + ". " + action


def resolve_finding_fix(finding: dict[str, Any]) -> dict[str, Any]:
    """Build structured fix object from catalogue/remediation.yaml (B6 & N12)."""
    rules = load_rules_catalogue()
    templates = load_remediation_catalogue()
    rule_id = str(finding.get("rule_id") or "")
    rule_meta = rules.get(rule_id) or {}
    template_key = rule_meta.get("fix_template")

    # Infer template from rule_id or criterion when not explicitly mapped
    if rule_id == "pdf-structure-headings":
        template_key = "pdf_structure_headings"
    elif rule_id == "pdf-title":
        template_key = "pdf_title"
    elif not template_key:
        crit = str(finding.get("wcag_criterion") or "")
        if "contrast" in rule_id and "contextual" in rule_id:
            template_key = "contrast_over_image"
        elif "contrast" in rule_id:
            template_key = "contrast_solid"
        elif "link-in-text" in rule_id or "color-alone" in rule_id:
            template_key = "inline_link_cue"
        elif "duplicate-link" in rule_id:
            template_key = "link_distinct_names"
        elif "link-name" in rule_id:
            template_key = "link_name"
        elif "select-name" in rule_id or "form-field" in rule_id:
            template_key = "form_label"
        elif "error" in rule_id:
            template_key = "error_text"
        elif "pause" in rule_id or "animation" in rule_id:
            template_key = "pause_control"
        elif "caption" in rule_id:
            template_key = "captions_track"
        elif "media-prerecorded" in rule_id:
            template_key = "video_text_alternative"
        elif "list" in rule_id:
            template_key = "list_markup"
        elif "h1" in rule_id or "heading" in rule_id:
            template_key = "single_h1"
        elif "aria" in rule_id:
            template_key = "aria_on_trigger"
        elif "target-size" in rule_id or crit == "2.5.8":
            template_key = "target_size"
        elif "focus-not-obscured" in rule_id or crit == "2.4.11":
            template_key = "scroll_padding"
        elif "focus-visible" in rule_id or crit == "2.4.7":
            template_key = "focus_style"
        elif "bypass" in rule_id or "skip-link" in rule_id or crit == "2.4.1":
            template_key = "skip_link"
        elif "title" in rule_id or crit == "2.4.2":
            template_key = "page_title"
        elif "lang" in rule_id or crit in ("3.1.1", "3.1.2"):
            template_key = "lang_attr"

    tpl = templates.get(str(template_key or ""))
    detail: dict[str, Any] = {}
    if isinstance(finding.get("detail"), dict):
        detail.update(finding["detail"])
    if isinstance(finding.get("finding_detail"), dict):
        for k, v in finding["finding_detail"].items():
            if detail.get(k) is None and v is not None:
                detail[k] = v
    snippet = str(finding.get("dom_snippet") or finding.get("before_code") or "")
    if rule_id.startswith("pdf-"):
        component = _pdf_component_label(finding, detail, snippet)
        display_sel = component
    else:
        display_sel = shorten_selector_for_display(
            str(finding.get("selector") or ""),
            dom_snippet=snippet,
            detail=detail,
            rule_id=rule_id,
        )
        explicit_comp = str(
            finding.get("component_label") or finding.get("component") or ""
        ).strip()
        if explicit_comp and not _DATA_A11Y_ATTR_RE.search(explicit_comp):
            component = explicit_comp
        else:
            component = display_sel

    if rule_id in {"image-alt", "alt-text-quality"}:
        from ..remediation.templates import generate_rule_fix

        advice = generate_rule_fix(rule_id, str(finding.get("selector") or ""), snippet, detail)
        return {
            "template": "image_alternative", "title": "Check the image alternative",
            "general": advice.implementation_instructions, "specific": advice.recommended_change,
            "before": snippet, "after": advice.after_code, "effort": "S",
            "done_when": " ".join(advice.validation_criteria), "component": component,
        }

    from ..remediation.aaa import aaa_remediation

    aaa = aaa_remediation(rule_id, display_sel, detail)
    if aaa:
        return {
            "template": "aaa_recorded_evidence",
            "title": str(finding.get("title") or (
                "Increase WCAG AAA enhanced text contrast"
                if rule_id == "color-contrast-enhanced" else rule_id
            )),
            "general": aaa["instructions"], "specific": aaa["specific"],
            "before": snippet, "after": aaa.get("after") or "", "effort": "S",
            "done_when": aaa["done_when"], "component": component,
        }
    if rule_id == "link-button-clarity":
        return {
            "template": "recorded_link_purpose", "title": "Describe the link's actual purpose",
            "general": (
                "Inspect the actual destination and the component's source. Keep the visible "
                "wording in its accessible name, and preserve the observed href and behavior."
            ),
            "specific": (
                f"Replace generic wording at '{display_sel}' with a descriptive destination "
                "or action, using the actual page or document title. Do not invent a name "
                "from an ambiguous URL."
            ),
            "before": snippet, "after": "", "effort": "S",
            "done_when": (
                "Confirm the link's purpose is understandable from its name or permitted "
                "programmatic context, test keyboard activation and screen-reader output, "
                "and repeat link-button-clarity."
            ),
            "component": component,
        }

    src_m = re.search(r'\bsrc=["\']([^"\']+)["\']', snippet, re.I)
    observed_src = detail.get("src") or (src_m.group(1) if src_m else "") or "/media/video.mp4"
    text_m = re.sub(r"<[^>]+>", " ", snippet).strip()
    observed_link_name = (
        detail.get("link_text") or text_m[:60] or detail.get("accessible_name") or ""
    )
    desc_text = str(finding.get("description") or finding.get("observed_condition") or "")
    from ..remediation.colors import (
        contrast_color_proposal,
        contrast_requirement,
        format_contrast_ratio,
    )

    req_ratio_num = (
        3.0 if rule_id == "non-text-contrast"
        else contrast_requirement(rule_id, detail)
    )
    req_ratio = f"{req_ratio_num:.2f}"

    raw_fg = str(detail.get("fg_color") or "").strip()
    old_color = raw_fg if _HEX6_RE.fullmatch(raw_fg) else "current foreground color"
    color_proposal = contrast_color_proposal(rule_id, str(finding.get("selector") or ""), detail)
    new_color = color_proposal["proposed_foreground"] if color_proposal else ""

    raw_ratio = detail.get("ratio") or detail.get("contrast_ratio")
    if raw_ratio is None:
        m_rat = re.search(r"ratio(?:\s+of)?\s+([0-9]+(?:\.[0-9]+)?):1", desc_text, re.I)
        if m_rat:
            raw_ratio = m_rat.group(1)
    old_ratio_display = (
        format_contrast_ratio(float(raw_ratio)) if isinstance(raw_ratio, (int, float))
        else (f"{raw_ratio}:1" if raw_ratio and ":" not in str(raw_ratio)
              else (str(raw_ratio) if raw_ratio else "below threshold"))
    )

    fmt = _SafeFormatDict(
        selector=display_sel,
        stable_selector=display_sel,
        component=component,
        video=display_sel,
        element=display_sel,
        property=detail.get("property") or "color",
        old=old_color,
        new=new_color,
        old_ratio=old_ratio_display,
        new_ratio=f"{req_ratio}:1",
        required_ratio=req_ratio,
        token=detail.get("token") or "design token",
        bg_max=detail.get("bg_max") or "background",
        threshold=req_ratio,
        name=observed_link_name,
        person=detail.get("person") or "team member",
        id=detail.get("field_id") or "field",
        suggested_label=detail.get("suggested_label") or "Field label",
        required_suffix=" (required)" if detail.get("required") else "",
        message=detail.get("error_message") or "Please enter a valid value.",
        n=detail.get("count") or finding.get("occurrence_count") or 2,
        submenu_id=detail.get("submenu_id") or "submenu",
        src=observed_src,
        lang=detail.get("lang") or "en",
    )

    if rule_id in {"keyboard-reachable", "link-name", "select-name", "consistent-help"} or (
        rule_id == "form-field-multiple-labels"
        and detail.get("root_cause_mechanism") == "missing_control_name"
    ):
        from ..remediation.templates import generate_rule_fix

        repair = generate_rule_fix(
            rule_id, str(finding.get("selector") or ""), snippet, detail,
            page_url=str(finding.get("url") or ""),
        )
        return {
            "template": template_key or rule_id,
            "title": (tpl or {}).get("title") or finding.get("title") or rule_id,
            "general": (tpl or {}).get("general") or "",
            "specific": repair.recommended_change,
            "before": snippet, "after": repair.after_code, "effort": "S",
            "done_when": " ".join(repair.validation_criteria), "component": component,
        }
    if tpl:
        specific = _safe_format(str(tpl.get("specific") or ""), fmt)
        if template_key == "link_distinct_names":
            specific = _duplicate_link_guidance(detail, observed_link_name)
            before, after = snippet, ""
        elif rule_id.startswith("pdf-"):
            before = _safe_format(str(tpl.get("before") or ""), fmt)
            after = _safe_format(str(tpl.get("after") or ""), fmt)
        elif template_key == "contrast_solid":
            before = finding.get("before_code") or snippet
            if color_proposal:
                specific = (
                    f"At {color_proposal['selector']}, change the foreground from "
                    f"{color_proposal['current_foreground']} to {new_color} against the recorded "
                    f"{color_proposal['current_background']} background. "
                    "Calculated contrast becomes "
                    f"{format_contrast_ratio(color_proposal['achieved_ratio'])}; "
                    "the requirement is "
                    f"{color_proposal['required_ratio']:g}:1. This is an unverified proposal; "
                    "recheck the actual source and every interactive state after applying it."
                )
                after = f"{color_proposal['selector']} {{ color: {new_color}; }}"
            else:
                recorded_colors = (
                    f"Recorded foreground: {raw_fg}. " if _HEX6_RE.fullmatch(raw_fg) else ""
                )
                specific = (
                    recorded_colors
                    + f"At {display_sel}, measure the actual foreground and background in the "
                    f"affected state and meet the applicable {req_ratio_num:g}:1 threshold. "
                    "An exact replacement colour cannot be calculated from the qualified evidence "
                    "recorded for this target. Capture a unique visible target and its actual "
                    "solid colour pair, or review the image, gradient, transparency "
                    "and states manually."
                )
                after = ""
        elif template_key == "contrast_over_image":
            before = finding.get("before_code") or snippet
            after = ""
            specific = (
                f"At {display_sel}, measure text against the least favorable part of the "
                f"actual image or gradient and meet the applicable {req_ratio_num:g}:1 threshold "
                "in every affected state. Choose a solid surface or a tested scrim using those "
                "measurements. No exact overlay colour or opacity can be calculated from the "
                "qualified evidence recorded here."
            )
        else:
            before = finding.get("before_code") or _safe_format(str(tpl.get("before") or ""), fmt)
            after = finding.get("after_code") or _safe_format(str(tpl.get("after") or ""), fmt)
        effort = str(tpl.get("effort") or "S")
        done_when = _safe_format(
            str(tpl.get("done_when") or rule_meta.get("done_when") or ""), fmt
        )
        general = str(tpl.get("general") or "")
        title = str(tpl.get("title") or "")
        if rule_id == "non-text-contrast":
            general = (
                "Required visual information identifying controls, component states and graphical "
                "objects needs at least 3:1 against adjacent colours, "
                "subject to criterion exceptions."
            )
            title = "Improve non-text contrast against adjacent colours"
    else:
        # Fallback: never emit generic "Update '...' to satisfy requirements for ..."
        existing_fix = str(finding.get("remediation") or "").strip()
        if (
            "to satisfy requirements for" in existing_fix
            or existing_fix.startswith("Manual fix required: Update '")
        ):
            existing_fix = ""
        specific = (
            existing_fix
            or "Check each target against the criterion before choosing its repair."
        )
        before = finding.get("before_code") or ""
        after = finding.get("after_code") or ""
        effort = "M" if int(finding.get("affected_pages") or 1) > 2 else "S"
        done_when = str(
            rule_meta.get("done_when")
            or f"Re-scan confirms {rule_id or 'criterion'} passes."
        )
        general = ""
        title = str(finding.get("title") or "Fix accessibility barrier")

    return {
        "template": template_key,
        "title": title,
        "general": general,
        "specific": specific,
        "before": before,
        "after": after,
        "effort": effort,
        "done_when": done_when,
        "component": component,
    }


def _assign_primary_and_related_criteria(
    finding: dict[str, Any],
    valid_criteria: set[str],
) -> tuple[str, list[str]]:
    """Return (primary_criterion, related_criteria) so no finding is ever unmapped."""
    raw_list: list[str] = []
    if isinstance(finding.get("sc"), list):
        raw_list.extend(str(x).strip() for x in finding["sc"] if str(x).strip())
    raw_str = str(finding.get("wcag_criterion") or "")
    for sc in re.findall(r"\d+\.\d+\.\d+", raw_str):
        if sc not in raw_list:
            raw_list.append(sc)
    raw_list = [sc for sc in raw_list if sc in valid_criteria]
    if not raw_list:
        return "", []
    rule_id = str(finding.get("rule_id") or "").lower()
    primary = str(finding.get("primary_criterion") or "")
    if primary not in valid_criteria:
        if rule_id in {"form-field-no-name", "form-field-instructions"} and "3.3.2" in raw_list:
            primary = "3.3.2"
        elif rule_id == "select-name" and "4.1.2" in raw_list:
            primary = "4.1.2"
        else:
            primary = raw_list[0]
    related = [sc for sc in raw_list if sc != primary]
    finding["primary_criterion"] = primary
    finding["related_criteria"] = related
    return primary, related


def build_criterion_results(
    *,
    findings: list[dict[str, Any]],
    checks: list[dict[str, Any]],
    pages: list[dict[str, Any]],
    document_audits: list[dict[str, Any]],
    manual_review_queue: list[dict[str, Any]],
    reconciliation_rows: list[dict[str, Any]],
    coverage_matrix: list[dict[str, Any]] | None = None,
    exclude_suspected_test_content: bool = True,
    wcag_level: str = "AA",
) -> list[dict[str, Any]]:
    """Build every criterion in the selected target without inventing untested outcomes."""
    criteria = load_criteria_catalogue(wcag_level)
    valid_criteria = {str(entry["id"]) for entry in criteria}
    rules_cat = load_rules_catalogue()
    matrix_by_sc = {
        str(row.get("criterion") or ""): row
        for row in (coverage_matrix or [])
        if row.get("criterion")
    }

    inspected_pages = [
        p for p in pages
        if p.get("status") != "skipped_template_cluster"
        and p.get("audit_completeness") not in {"SKIPPED", "NOT_ATTEMPTED"}
        and p.get("audit_completeness") != "FAILED"
        and p.get("status") != "error"
    ]
    skipped_pages = [
        p for p in pages
        if p.get("status") == "skipped_template_cluster"
        or p.get("audit_completeness") == "SKIPPED"
    ]
    failed_pages = [
        p for p in pages
        if p.get("audit_completeness") == "FAILED" or p.get("status") == "error"
    ]
    docs_failed = sum(1 for d in document_audits if d.get("audit_outcome") == "NOT_TESTED")
    docs_checked = len(document_audits) - docs_failed

    quarantined_check_ids: set[Any] = set()
    quarantined_by_sc: Counter[str] = Counter()
    _pentest_check_re = re.compile(
        r"(?:article-123|lorem|xss-test|mass-assign-test|"
        r"security-tester|security-audit-test|verify-test)",
        re.IGNORECASE,
    )

    findings_by_sc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in findings:
        primary, _related = _assign_primary_and_related_criteria(f, valid_criteria)
        if exclude_suspected_test_content and "SUSPECTED_TEST_CONTENT" in (f.get("flags") or []):
            if f.get("check_result_id") is not None:
                quarantined_check_ids.add(f["check_result_id"])
            for occ in f.get("occurrences") or []:
                if occ.get("check_result_id") is not None:
                    quarantined_check_ids.add(occ["check_result_id"])
            if primary:
                quarantined_by_sc[primary] += 1
            continue
        if primary:
            findings_by_sc[primary].append(f)

    checks_by_sc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in checks:
        sc = str(c.get("criterion") or "")
        if not sc:
            continue
        cid = c.get("id") if c.get("id") is not None else c.get("check_result_id")
        if exclude_suspected_test_content and cid is not None and cid in quarantined_check_ids:
            continue
        if exclude_suspected_test_content and str(c.get("result") or "").upper() == "FAIL":
            c_url = str(c.get("url") or "")
            if not any(h in c_url for h in ("127.0.0.1", "localhost", "example.com")):
                c_det = str(c.get("detail") or "")
                if _pentest_check_re.search(c_det):
                    continue
        checks_by_sc[sc].append(c)

    review_by_sc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in manual_review_queue:
        sc = str(item.get("criterion") or "")
        if sc:
            review_by_sc[sc].append(item)

    reg_by_sc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in reconciliation_rows:
        for sc in row.get("sc") or []:
            reg_by_sc[str(sc)].append(row)

    results: list[dict[str, Any]] = []
    for entry in criteria:
        sc = str(entry["id"])
        sc_checks = checks_by_sc.get(sc, [])
        sc_findings = findings_by_sc.get(sc, [])
        q_count = quarantined_by_sc.get(sc, 0)
        # If every failure under this SC was quarantined into SUSPECTED_TEST_CONTENT,
        # downgrade orphaned FAIL check_results for this SC to PASS for verdict calculation.
        if q_count > 0 and not any(f.get("outcome") == "FAIL" for f in sc_findings):
            sc_checks = [
                ({**c, "result": "PASS"} if str(c.get("result") or "").upper() == "FAIL" else c)
                for c in sc_checks
            ]
        sc_reviews = review_by_sc.get(sc, [])
        sc_reg = reg_by_sc.get(sc, [])

        # Per-rule aggregation
        rule_stats: dict[str, dict[str, Any]] = {}
        for c in sc_checks:
            rid = str(c.get("rule_id") or "")
            if not rid:
                continue
            rs = rule_stats.setdefault(rid, {
                "rule_id": rid,
                "checks_desc": (rules_cat.get(rid) or {}).get("checks") or "",
                "checked": 0,
                "passed": 0,
                "failed": 0,
                "review": 0,
                "na": 0,
            })
            res = str(c.get("result") or "").upper()
            rs["checked"] += 1
            if res == "PASS":
                rs["passed"] += 1
            elif res == "FAIL":
                rs["failed"] += 1
            elif res == "NEEDS_REVIEW":
                rs["review"] += 1
            elif res == "NOT_APPLICABLE":
                rs["na"] += 1

        # Per-page outcome mini-table
        page_outcomes: list[dict[str, Any]] = []
        pages_flagged = 0
        for p in pages:
            p_url = p.get("url") or ""
            if p in skipped_pages:
                page_outcomes.append({"url": p_url, "outcome": "SKIPPED", "symbol": "–"})
                continue
            if p in failed_pages:
                page_outcomes.append({"url": p_url, "outcome": "FAILED_LOAD", "symbol": "!"})
                continue
            p_checks = [c for c in sc_checks if c.get("url") == p_url]
            p_results = {str(c.get("result") or "").upper() for c in p_checks}
            if "FAIL" in p_results:
                page_outcomes.append({"url": p_url, "outcome": "FAIL", "symbol": "✗"})
                pages_flagged += 1
            elif "NEEDS_REVIEW" in p_results:
                page_outcomes.append({"url": p_url, "outcome": "REVIEW", "symbol": "?"})
                pages_flagged += 1
            elif "PASS" in p_results:
                page_outcomes.append({"url": p_url, "outcome": "PASS", "symbol": "✓"})
            elif "NOT_APPLICABLE" in p_results:
                page_outcomes.append({"url": p_url, "outcome": "NA", "symbol": "–"})

        outcomes = [str(c.get("result") or "") for c in sc_checks]
        # Also include findings' outcomes (e.g. if a finding exists without raw check row)
        for f in sc_findings:
            if f.get("outcome"):
                outcomes.append(str(f["outcome"]))
        # Reconcile with coverage_matrix (single source of truth across header, grid, and matrix)
        matrix_row = matrix_by_sc.get(sc)
        if not outcomes:
            if q_count > 0:
                outcomes.append("NEEDS_REVIEW" if sc_reviews else "PASS")
            elif matrix_row:
                m_outcome = str(matrix_row.get("audit_outcome") or "")
                if m_outcome in {"PASS", "FAIL", "NEEDS_REVIEW", "NOT_APPLICABLE"}:
                    outcomes.append(m_outcome)

        coverage = {
            "pages_checked": len(inspected_pages),
            "pages_flagged": pages_flagged,
            "pages_skipped": len(skipped_pages),
            "pages_failed": len(failed_pages),
            "docs_checked": docs_checked,
            "docs_failed": docs_failed,
            "incomplete": bool(skipped_pages or failed_pages or docs_failed),
            "reasons": [],
        }
        verdict_info = criterion_verdict(outcomes, coverage)

        # Attach resolved fix objects to findings
        for f in sc_findings:
            if "fix" not in f:
                f["fix"] = resolve_finding_fix(f)

        elements_checked = sum(r["checked"] for r in rule_stats.values())
        elements_failed = sum(r["failed"] for r in rule_stats.values())
        elements_review = sum(r["review"] for r in rule_stats.values())

        results.append({
            "sc": sc,
            "anchor_id": f"sc-{sc.replace('.', '-')}",
            "title": entry["title"],
            "level": entry["level"],
            "principle": entry["principle"],
            "guideline": entry["guideline"],
            "requires": entry["requires"],
            "applies_to": entry.get("applies_to") or [],
            "not_applicable_when": entry.get("not_applicable_when") or "",
            "users_affected": entry.get("users_affected") or [],
            "impact": entry.get("impact") or "",
            "automation_limits": entry.get("automation_limits") or "",
            "manual_checks": entry.get("manual_checks") or [],
            "fix_pattern": entry.get("fix_pattern") or "",
            "understanding_url": entry.get("understanding_url") or "",
            "verdict": verdict_info["verdict"],
            "verdict_label": verdict_info["label"],
            "verdict_badge_class": verdict_info["badge_class"],
            "verdict_meaning": verdict_info["meaning"],
            "quarantined_note": (
                f"{q_count} suspected test-content finding(s) quarantined in Appendix."
                if q_count > 0
                else ""
            ),
            "incomplete": verdict_info["incomplete"],
            "incomplete_summary": verdict_info["incomplete_summary"],
            "coverage": coverage,
            "rules": list(rule_stats.values()),
            "elements_checked": elements_checked,
            "elements_failed": elements_failed,
            "elements_review": elements_review,
            "failed_executions": [
                {"kind": c["execution_kind"], "id": str(c["id"]),
                 "rule_id": str(c.get("rule_id") or "")}
                for c in sc_checks
                if str(c.get("result") or "").upper() == "FAIL"
                and c.get("execution_kind") in {"page", "scan"}
                and c.get("id") is not None
            ],
            "page_outcomes": page_outcomes,
            "findings": sc_findings,
            "root_cause_ids": [
                f.get("root_cause_id") for f in sc_findings if f.get("root_cause_id")
            ],
            "review_items": sc_reviews[:5],
            "review_items_total": len(sc_reviews),
            "register_issues": sc_reg,
            "auditor_decision": None,
            "is_expanded_default": verdict_info["verdict"]
            in {"NOT_MET", "NEEDS_VERIFICATION", "NOT_TESTED"},
        })
    return results


def _normalized_element_dedup_key(f: dict[str, Any], where: str) -> tuple[str, str]:
    """Build (url, normalized_dom_element) key for cross-engine fix-plan deduplication."""
    rule_id = str(f.get("rule_id") or "")
    url = str(f.get("url") or "").split("#", 1)[0].rstrip("/").lower()
    if rule_id.startswith("pdf-"):
        return (f"pdf:{rule_id}", where.lower())
    snippet = str(f.get("dom_snippet") or f.get("before_code") or "")
    derived = _derive_selector_from_snippet(snippet)
    # Strip :nth-child / data-a11y-* when comparing DOM identity if HTML signature exists
    elem_key = derived or where
    if snippet:
        name_m = re.search(r'\bname=["\']([^"\']+)["\']', snippet)
        href_m = re.search(r'\bhref=["\']([^"\']+)["\']', snippet)
        extra = ""
        if name_m:
            extra += f"[name={name_m.group(1)}]"
        if href_m:
            extra += f"[href={href_m.group(1)}]"
        elem_key = f"{elem_key}{extra}"
    return (url, elem_key.lower())


def build_fix_plan(
    findings: list[dict[str, Any]],
    *,
    exclude_suspected_test_content: bool = True,
) -> list[dict[str, Any]]:
    """Build §B7 flat, ordered developer fix plan with cross-engine element deduplication."""
    open_fail = [
        f
        for f in findings
        if f.get("outcome") == "FAIL"
        and (
            not exclude_suspected_test_content
            or "SUSPECTED_TEST_CONTENT" not in (f.get("flags") or [])
        )
    ]
    rows: list[dict[str, Any]] = []
    merged_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for f in open_fail:
        fix = f.get("fix") or resolve_finding_fix(f)
        pages_count = int(f.get("affected_pages") or len(f.get("affected_urls_list") or []) or 1)
        prio = str(f.get("priority") or "P4")
        effort = str(fix.get("effort") or "S")
        sc = str(f.get("wcag_criterion") or "")
        where = (
            str(fix.get("component") or "").strip()
            or shorten_selector_for_display(
                str(f.get("selector") or ""),
                dom_snippet=str(f.get("dom_snippet") or f.get("before_code") or ""),
                detail=f.get("finding_detail") or f.get("detail") or {},
                rule_id=str(f.get("rule_id") or ""),
            )
            or "target element"
        )
        dedup_key = _normalized_element_dedup_key(f, where)
        existing = merged_by_key.get(dedup_key)
        if existing is not None:
            existing_scs = [s.strip() for s in existing["criteria"].split(",") if s.strip()]
            if sc and sc not in existing_scs:
                existing_scs.append(sc)
                existing_scs.sort()
                existing["criteria"] = ", ".join(existing_scs)
            rc_id = str(f.get("root_cause_id") or "")
            if rc_id and rc_id not in existing["root_cause_id"]:
                existing["root_cause_id"] = f"{existing['root_cause_id']}, {rc_id}"
            existing["pages"] = max(existing["pages"], pages_count)
            if _PRIORITY_ORDER.get(prio, 9) < _PRIORITY_ORDER.get(existing["priority"], 9):
                existing["priority"] = prio
                existing["sc_anchor"] = (
                    f"sc-{sc.replace('.', '-')}" if sc else existing["sc_anchor"]
                )
                existing["title"] = fix.get("title") or existing["title"]
                existing["done_when"] = fix.get("done_when") or existing["done_when"]
            existing["_sort_key"] = (
                _PRIORITY_ORDER.get(existing["priority"], 9),
                -existing["pages"],
                _EFFORT_ORDER.get(existing["effort"], 9),
                existing["criteria"],
            )
            continue

        row = {
            "root_cause_id": f.get("root_cause_id") or "",
            "title": fix.get("title") or f.get("title") or "",
            "specific": fix.get("specific") or "",
            "criteria": sc,
            "sc_anchor": f"sc-{sc.replace('.', '-')}" if sc else "",
            "where": where,
            "pages": pages_count,
            "priority": prio,
            "effort": effort,
            "done_when": fix.get("done_when") or "",
            "_sort_key": (
                _PRIORITY_ORDER.get(prio, 9),
                -pages_count,
                _EFFORT_ORDER.get(effort, 9),
                sc,
            ),
        }
        merged_by_key[dedup_key] = row
        rows.append(row)
    rows.sort(key=lambda r: r["_sort_key"])
    for idx, row in enumerate(rows, 1):
        row["rank"] = idx
        row.pop("_sort_key", None)
    return rows
