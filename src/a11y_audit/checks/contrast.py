"""Conservative contrast measurements qualified by rendered visibility and axe."""

import io
import json
from typing import Any

from PIL import Image

from ..remediation.colors import (
    contrast_ratio,
    hit_test_samples_complete,
    parse_color,
    relative_luminance,
)
from ._common import persist_result
from .rules import CONTEXTUAL_CONTRAST
from .visual import VISUAL_HELPERS_JS

CONTEXT_SCRIPT = "(targetSelector = null) => {\n" + VISUAL_HELPERS_JS + r"""
  const candidates = [];
  let elements;
  try { elements = document.querySelectorAll(targetSelector ||
    'h1,h2,h3,h4,h5,h6,p,a,button,li,span,div'); } catch (_) { return []; }
  if (targetSelector && elements.length !== 1) return [];
  // Every ancestor walk ended at the body (or root), inspecting all media
  // again for each text node. Take one geometry snapshot in document order.
  const overlays = [];
  for (const media of document.querySelectorAll('video,img,canvas,picture')) {
    if (!['absolute','fixed'].includes(getComputedStyle(media).position) &&
        !['absolute','fixed'].includes(getComputedStyle(media.parentElement).position)) continue;
    if (!isVisuallyHidden(media)) overlays.push({media, box: media.getBoundingClientRect()});
  }
  overlays.reverse(); // The last overlapping media in document order wins.
  for (const el of elements) {
    const text = [...el.childNodes].filter(n => n.nodeType === Node.TEXT_NODE)
      .map(n => n.textContent || '').join(' ').trim();
    if (!text || isVisuallyHidden(el) || el.matches(':disabled') ||
        el.closest('button:disabled,fieldset:disabled')) continue;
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
    for (const {media, box: m} of overlays) {
      if (m.right <= rect.left || m.left >= rect.right || m.bottom <= rect.top ||
          m.top >= rect.bottom || media.contains(el) || el.contains(media)) continue;
      if (document.body?.contains(el) && !document.body.contains(media)) continue;
      kind = 'IMAGE'; image = media.currentSrc || media.src || media.localName;
      break;
    }
    const hit = sampleTargetClientRects(el);
    const target = stableTargetSelector(el);
    candidates.push({selector: target.selector, selector_match_count: target.match_count,
      html: cleanObservedHTML(el), text: text.slice(0,120), fg_color: style.color,
      bg_color: background, background_kind: kind, backgroundImage: image,
      measurement_limitation: limitation || hit.limitation, hit_test: hit,
      font_size: style.fontSize, font_weight: style.fontWeight,
      required_ratio: large ? 3 : 4.5, text_classification: large ? 'large text' : 'normal text',
      visible: true, state: 'default'});
  }
  return candidates;
}"""


def _background_measurement(rgb: Image.Image, fg: tuple[int, int, int]) -> dict[str, Any]:
    """Measure all unmasked pixels using exact, bounded RGB histograms."""
    count = 0
    low, high = 1.0, 0.0
    worst, best = 21.0, 1.0
    foreground = relative_luminance(fg)
    # At most 65,536 distinct colours per tile, even on a photographic background.
    # Pillow counts repeated colours in native code without any quantization.
    for top in range(0, rgb.height, 256):
        for left in range(0, rgb.width, 256):
            box = (left, top, min(left + 256, rgb.width), min(top + 256, rgb.height))
            tile = rgb.crop(box)
            colors = tile.getcolors(maxcolors=tile.width * tile.height)
            if colors is None:
                raise ValueError("Unable to count exact screenshot colours")
            for frequency, pixel in colors:
                if all(abs(pixel[i] - fg[i]) <= 64 for i in range(3)):
                    continue
                count += frequency
                lum = relative_luminance(pixel)
                ratio = (max(lum, foreground) + 0.05) / (min(lum, foreground) + 0.05)
                low, high = min(low, lum), max(high, lum)
                worst, best = min(worst, ratio), max(best, ratio)
    if not count:
        return {"status": "unavailable", "reason": "Glyph/background pixels cannot be separated"}
    return {"status": "sampled", "min": low, "max": high, "sample_count": count,
            "worst_case_ratio": worst, "best_case_ratio": best,
            "glyph_mask": "CSS foreground distance >64",
            "limitation": "Approximate glyph mask and one frame; review required"}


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
            retain_inline=False,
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
            result = _background_measurement(image.convert("RGB"), fg)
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
                and hit_test_samples_complete(hit) and not hit["blocked"]
                and not hit["outside_viewport"]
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
        if (not hit_test_samples_complete(hit) or hit.get("blocked")
                or hit.get("outside_viewport")):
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
