"""Conservative contrast measurements qualified by rendered visibility and axe."""

import io
import json
from typing import Any

from PIL import Image

from ..remediation.colors import contrast_ratio, parse_color, relative_luminance
from ._common import persist_result
from .rules import CONTEXTUAL_CONTRAST
from .visual import VISUAL_HELPERS_JS

CONTEXT_SCRIPT = "(targetSelector = null) => {\n" + VISUAL_HELPERS_JS + r"""
  const candidates = [];
  let elements;
  try { elements = document.querySelectorAll(targetSelector ||
    'h1,h2,h3,h4,h5,h6,p,a,button,li,span,div'); } catch (_) { return []; }
  if (targetSelector && elements.length !== 1) return [];
  for (const el of elements) {
    if (isVisuallyHidden(el) || el.matches(':disabled') ||
        el.closest('button:disabled,fieldset:disabled')) continue;
    const text = [...el.childNodes].filter(n => n.nodeType === Node.TEXT_NODE)
      .map(n => n.textContent || '').join(' ').trim();
    if (!text) continue;
    const style = getComputedStyle(el), rect = el.getBoundingClientRect();
    const large = parseFloat(style.fontSize) >= 24 ||
      (parseFloat(style.fontSize) >= 56/3 && parseInt(style.fontWeight) >= 700);
    let kind = 'UNKNOWN', background = null, limitation = '', image = '';
    for (let node = el; node; node = node.parentElement) {
      const s = getComputedStyle(node);
      if (parseFloat(s.opacity) < 1 || s.filter !== 'none' || s.mixBlendMode !== 'normal')
        limitation = 'Opacity, filtering or blending requires rendered pixel measurement.';
      if (s.backdropFilter && s.backdropFilter !== 'none') {
        kind = 'IMAGE'; limitation = 'Backdrop filtering requires rendered pixel measurement.';
      }
    }
    for (let node = el; node; node = node.parentElement) {
      const s = getComputedStyle(node);
      if (s.backgroundImage !== 'none') {
        image = s.backgroundImage;
        kind = /gradient\(/i.test(image) ? 'GRADIENT' : 'IMAGE'; break;
      }
      if (s.backgroundColor !== 'transparent' && s.backgroundColor !== 'rgba(0, 0, 0, 0)') {
        background = s.backgroundColor;
        if (kind !== 'IMAGE') kind = 'SOLID';
        break;
      }
    }
    // Positioned media behind text cannot be represented by an ancestor CSS colour.
    for (let ancestor = el.parentElement; ancestor; ancestor = ancestor.parentElement) {
      for (const media of ancestor.querySelectorAll('video,img,canvas,picture')) {
        if (media.contains(el) || el.contains(media) || isVisuallyHidden(media)) continue;
        const m = media.getBoundingClientRect(), s = getComputedStyle(media);
        if (m.right > rect.left && m.left < rect.right && m.bottom > rect.top &&
            m.top < rect.bottom && (['absolute','fixed'].includes(s.position) ||
            ['absolute','fixed'].includes(getComputedStyle(media.parentElement).position))) {
          kind = 'IMAGE'; image = media.currentSrc || media.src || media.localName;
        }
      }
      if (ancestor === document.body) break;
    }
    const hit = {sampled: 0, blocked: 0, outside_viewport: 0};
    for (const x of [.2,.5,.8]) for (const y of [.2,.5,.8]) {
      const px = rect.left + rect.width*x, py = rect.top + rect.height*y;
      hit.sampled++;
      if (px < 0 || py < 0 || px >= innerWidth || py >= innerHeight) {
        hit.outside_viewport++; continue;
      }
      const top = document.elementFromPoint(px,py);
      if (!top || !(top === el || el.contains(top))) hit.blocked++;
    }
    const target = stableTargetSelector(el);
    candidates.push({selector: target.selector, selector_match_count: target.match_count,
      html: cleanObservedHTML(el), text: text.slice(0,120), fg_color: style.color,
      bg_color: background, background_kind: kind, backgroundImage: image,
      measurement_limitation: limitation, hit_test: hit,
      font_size: style.fontSize, font_weight: style.fontWeight,
      required_ratio: large ? 3 : 4.5, text_classification: large ? 'large text' : 'normal text',
      visible: true, state: 'default'});
  }
  return candidates;
}"""


def _pixel_range(page: Any, selector: str, foreground: str, *,
                 conn: Any = None, page_id: int | None = None) -> dict[str, Any]:
    """Sample target pixels and account for each real measurement capture or skip."""
    from datetime import UTC, datetime

    from ..evidence.capture import guard_target_capture, require_target_capture
    from ..evidence.screenshot_ledger import capture_association_error, record_capture

    started = datetime.now(UTC).isoformat()
    attempted = False
    recorded = False
    capture_id = None

    def association_error() -> str | None:
        return capture_association_error(conn, page_id, page) if (
            conn is not None and page_id is not None) else None

    def record(status: str, reason: str, data: bytes | None = None) -> int | None:
        if conn is None or page_id is None:
            return None
        return record_capture(
            conn, page_id, page=page, purpose="contrast_measurement", status=status,
            attempted=attempted, selector=selector, reason=reason, data=data,
            started_at=started,
            state={"measurement": "background_luminance", "scope": "target_bounds",
                   "foreground": foreground},
        )

    try:
        if error := association_error():
            raise ValueError(error)
        fg = parse_color(foreground)
        if fg is None:
            raise ValueError("Foreground cannot be masked reliably")
        locator = page.locator(selector)
        with guard_target_capture(locator):
            require_target_capture(locator)
            attempted = True
            data = locator.screenshot(timeout=1500, caret="initial")
            require_target_capture(locator)
        if error := association_error():
            raise ValueError(error)
        with Image.open(io.BytesIO(data)) as image:
            rgb = image.convert("RGB")
            pixels = list(zip(*(iter(rgb.tobytes()),) * 3, strict=True))
        background = [p for p in pixels if max(abs(p[i] - fg[i]) for i in range(3)) > 64]
        if background:
            luminances = [relative_luminance(pixel) for pixel in background]
            ratios = [contrast_ratio(fg, pixel) for pixel in background]
            result = {"status": "sampled", "min": min(luminances), "max": max(luminances),
                      "sample_count": len(background), "worst_case_ratio": min(ratios),
                      "best_case_ratio": max(ratios), "glyph_mask": "CSS foreground distance >64",
                      "limitation": "Approximate glyph mask and one frame; review required"}
        else:
            result = {"status": "unavailable",
                      "reason": "Glyph/background pixels cannot be separated"}
        if error := association_error():
            raise ValueError(error)
        capture_id = record("CAPTURED", "", data)
        recorded = True
        if error := association_error():
            result = {"status": "unavailable", "reason": error}
        if capture_id is not None:
            result["capture_attempt_id"] = capture_id
        return result
    except Exception as exc:
        reason = association_error() or f"{type(exc).__name__}: {exc}"
        if not recorded:
            status = ("TIMED_OUT" if attempted and "timeout" in type(exc).__name__.lower()
                      else "FAILED" if attempted else "SKIPPED")
            capture_id = record(status, reason)
        result = {"status": "unavailable", "reason": reason}
        if capture_id is not None:
            result["capture_attempt_id"] = capture_id
        return result


def _axe_verdicts(conn: Any, page_id: int | None, page: Any,
                  selectors: list[str]) -> dict[str, str]:
    """Resolve first same-target axe verdicts in one strict DOM identity batch."""
    if conn is None or page_id is None or not selectors:
        return {}
    rows = conn.execute("SELECT result,detail FROM check_results WHERE page_id=? "
                        "AND rule_id='color-contrast' ORDER BY id", (page_id,)).fetchall()
    observations = []
    for row in rows:
        detail = json.loads(row["detail"] or "{}")
        for node in detail.get("nodes", []):
            target = node.get("target")
            if isinstance(target, list) and len(target) == 1 and isinstance(target[0], str):
                observations.append({"selector": target[0], "result": row["result"]})
    if not observations:
        return {}
    try:
        result = page.evaluate("""({candidates,observations}) => {
          const resolved = new Map();
          const resolve = selector => {
            if (resolved.has(selector)) return resolved.get(selector);
            let target = null;
            try {
              const nodes = document.querySelectorAll(selector);
              if (nodes.length === 1) target = nodes[0];
            } catch (_) {}
            resolved.set(selector,target);
            return target;
          };
          const firstVerdict = new Map();
          for (const observation of observations) {
            const target = resolve(observation.selector);
            if (target && !firstVerdict.has(target)) firstVerdict.set(target,observation.result);
          }
          const verdicts = {};
          for (const selector of candidates) {
            const target = resolve(selector);
            if (target && firstVerdict.has(target)) verdicts[selector] = firstVerdict.get(target);
          }
          return verdicts;
        }""", {"candidates": selectors, "observations": observations})
        return result if isinstance(result, dict) else {}
    except Exception:
        return {}


def qualify_contrast_target(page: Any, selector: str) -> dict[str, Any]:
    """Return measured source-selector, solid-background and hit-test eligibility."""
    for candidate in page.evaluate(CONTEXT_SCRIPT, selector):
        hit = candidate["hit_test"]
        return {**candidate, "remediation_selector": candidate["selector"],
                "fix_eligible": candidate["background_kind"] == "SOLID"
                and hit["sampled"] == 9 and not hit["blocked"] and not hit["outside_viewport"]
                and not candidate["measurement_limitation"]
                and parse_color(candidate["fg_color"]) is not None
                and parse_color(candidate["bg_color"]) is not None}
    return {"fix_eligible": False, "visible": False, "selector_match_count": 0}


def check_contextual_contrast(page: Any, conn: Any = None,
                              page_id: int | None = None) -> list[dict[str, Any]]:
    """Retain axe verdicts; review uncertain backgrounds and measure known solid pairs."""
    results = []
    candidates = page.evaluate(CONTEXT_SCRIPT)
    verdicts = _axe_verdicts(conn, page_id, page, [c["selector"] for c in candidates])
    for candidate in candidates:
        selector = candidate["selector"]
        verdict = verdicts.get(selector)
        if verdict in {"PASS", "FAIL", "NOT_APPLICABLE"}:
            continue
        hit = candidate.get("hit_test", {})
        kind = candidate.get("background_kind", "UNKNOWN")
        fg, bg = candidate.get("fg_color"), candidate.get("bg_color")
        limited = candidate.get("measurement_limitation", "")
        if hit.get("blocked") or hit.get("outside_viewport"):
            limited = "Sampled target points are obstructed or outside the viewport."
        if kind != "SOLID":
            limited = limited or "Image/gradient or unknown effective background."
        if parse_color(fg) is None or parse_color(bg) is None:
            limited = limited or "Translucent or unsupported foreground/background."
        ratio = contrast_ratio(fg, bg) if not limited else None
        if ratio is not None and ratio >= candidate["required_ratio"] and verdict != "NEEDS_REVIEW":
            continue
        # Axe owns conclusive contrast failures. A CSS-only contextual observation
        # supplements incomplete/missing axe evidence and cannot establish FAIL.
        state = "NEEDS_REVIEW"
        pixels = (_pixel_range(page, selector, fg, conn=conn, page_id=page_id)
                  if kind in {"IMAGE", "GRADIENT"} else None)
        candidate.update(contrast_ratio=ratio, measurement_limitation=limited)
        detail = {**candidate, "title": "Contrast requires contextual review" if limited else
                  "Measured text contrast is below threshold", "candidate": candidate,
                  "dom_snippet": candidate.get("html"), "description": limited or
                  "Measured text contrast is below threshold.", "axe_outcome": verdict,
                  "sampled_luminance_range": pixels,
                  "fix_eligible": False,
                  "expected_condition": f"Contrast ratio >= {candidate['required_ratio']}:1",
                  "observed_condition": f"Foreground {fg} over {bg}; background {kind}"}
        results.append(persist_result(conn, page_id, rule_id=CONTEXTUAL_CONTRAST, result=state,
                                      selector=selector, criterion="1.4.3", detail=detail))
    if results:
        return results
    return [persist_result(conn, page_id, rule_id=CONTEXTUAL_CONTRAST,
                           result="PASS" if candidates else "NOT_APPLICABLE", criterion="1.4.3",
                           detail={"title": "Contextual contrast", "description":
                                   "No additional contextual concern in the inspected DOM state.",
                                   "visible_candidates": len(candidates)})]
