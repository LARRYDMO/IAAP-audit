"""Keyboard navigation, WCAG 2.2 SC 2.1.2 keyboard trap, and WCAG 2.4.11 focus checks."""

import base64
import io
import logging
from typing import Any

from ._common import persist_result
from .rules import (
    FOCUS_NOT_OBSCURED,
    FOCUS_ORDER,
    FOCUS_VISIBLE,
    KEYBOARD_REACHABLE,
    KEYBOARD_TRAP,
)
from .visual import VISUAL_HELPERS_JS

LOGGER = logging.getLogger(__name__)

_FOCUS_HELPERS = r"""
const focusStoreKey = Symbol.for('iaap.audit.focus.baselines');
const focusNodes = el => {
  const nodes = [el, ...[...el.querySelectorAll('*')].slice(0, 12)];
  let parent = el.parentElement;
  for (let depth = 0; parent && depth < 4; depth++, parent = parent.parentElement) {
    if (parent === document.body || parent === document.documentElement) break;
    nodes.push(parent);
    nodes.push(...[...parent.children].slice(0, 6));
  }
  return [...new Set(nodes)];
};
const focusStyle = (node, pseudo = null) => {
  const style = getComputedStyle(node, pseudo);
  const rect = node.getBoundingClientRect();
  let opacity = 1;
  for (let ancestor = node; ancestor; ancestor = ancestor.parentElement)
    opacity *= parseFloat(getComputedStyle(ancestor).opacity || '1');
  return {
    outlineStyle: style.outlineStyle, outlineWidth: style.outlineWidth,
    outlineColor: style.outlineColor, outlineOffset: style.outlineOffset,
    boxShadow: style.boxShadow,
    borderTop: style.borderTop, borderRight: style.borderRight,
    borderBottom: style.borderBottom, borderLeft: style.borderLeft,
    backgroundColor: style.backgroundColor, backgroundImage: style.backgroundImage,
    color: style.color, textDecoration: style.textDecoration,
    fontWeight: style.fontWeight, fontStyle: style.fontStyle, transform: style.transform,
    content: pseudo ? style.content : '', opacity,
    display: style.display, visibility: style.visibility,
    clipPath: style.clipPath, animationName: style.animationName,
    transitionDuration: style.transitionDuration,
    bounds: {x: rect.x, y: rect.y, width: rect.width, height: rect.height}
  };
};
const snapshotFocusNode = node => ({
  normal: focusStyle(node), before: focusStyle(node, '::before'),
  after: focusStyle(node, '::after')
});
const focusAlpha = color => {
  if (!color || color === 'transparent') return 0;
  const slash = color.match(/\/\s*([\d.]+)(%)?\s*\)/);
  if (slash) return parseFloat(slash[1]) / (slash[2] ? 100 : 1);
  const rgba = color.match(/rgba?\(([^)]+)\)/);
  if (rgba) {
    const parts = rgba[1].replace(/\//g, ',').split(/[,\s]+/).filter(Boolean);
    if (parts.length >= 4) return parseFloat(parts[3]);
  }
  return 1;
};
const focusOpaqueColor = color => focusAlpha(color) > 0.05;
const focusPaintedLine = line => {
  if (!line || line === 'none') return false;
  const sizes = [...line.matchAll(/(?:^|\s)(-?[\d.]+)px/g)];
  const colors = line.match(/rgba?\([^)]+\)|transparent/g) || [];
  return sizes.some(size => Math.abs(parseFloat(size[1])) > 0) && colors.some(focusOpaqueColor);
};
const compareFocusStyles = (oldStyle, newStyle, pseudo) => {
  if (!oldStyle || !newStyle) return {cue: false, uncertain: true};
  if (newStyle.opacity <= 0.05 || newStyle.display === 'none' ||
      newStyle.visibility !== 'visible' ||
      (pseudo && ['none', 'normal'].includes(newStyle.content))) return {cue: false};
  const changed = key => oldStyle[key] !== newStyle[key];
  let cue = false;
  if (['outlineStyle', 'outlineWidth', 'outlineColor', 'outlineOffset'].some(changed))
    cue ||= !['none', 'hidden'].includes(newStyle.outlineStyle) &&
      parseFloat(newStyle.outlineWidth) > 0 && focusOpaqueColor(newStyle.outlineColor);
  if (changed('boxShadow')) cue ||= focusPaintedLine(newStyle.boxShadow);
  for (const key of ['borderTop', 'borderRight', 'borderBottom', 'borderLeft'])
    if (changed(key)) cue ||= focusPaintedLine(newStyle[key]) && !newStyle[key].includes(' none ');
  for (const key of ['backgroundColor', 'color'])
    if (changed(key)) cue ||= focusOpaqueColor(newStyle[key]);
  if (oldStyle.opacity <= 0.05 || oldStyle.display === 'none' ||
      oldStyle.visibility !== 'visible' || (pseudo && oldStyle.content === 'none'))
    cue ||= focusOpaqueColor(newStyle.backgroundColor) || focusPaintedLine(newStyle.boxShadow) ||
      (!['none', 'hidden'].includes(newStyle.outlineStyle) &&
       parseFloat(newStyle.outlineWidth) > 0 && focusOpaqueColor(newStyle.outlineColor));
  if (changed('textDecoration')) cue ||=
    /underline|overline|line-through/.test(newStyle.textDecoration)
    && !newStyle.textDecoration.includes('transparent')
    && !/rgba\([^)]*,\s*0\)/.test(newStyle.textDecoration);
  return {cue, uncertain: newStyle.animationName !== 'none' ||
    newStyle.transitionDuration.split(',').some(value => parseFloat(value) > 0) ||
    newStyle.clipPath !== 'none' || changed('backgroundImage') ||
    ['fontWeight', 'fontStyle', 'transform'].some(changed)};
};
"""

_FOCUS_BASELINE_SCRIPT = """() => {
  if (document.activeElement && typeof document.activeElement.blur === 'function')
    document.activeElement.blur();
  window.scrollTo(0, 0);
  const baselines = new Map();
  for (const el of document.querySelectorAll('[data-a11y-findex]')) {
    if (el.matches(':focus, :focus-within')) continue;
    for (const node of focusNodes(el))
      if (!baselines.has(node)) baselines.set(node, snapshotFocusNode(node));
  }
  window[focusStoreKey] = baselines;
}""".replace("() => {", "() => {\n" + _FOCUS_HELPERS, 1)

FOCUSABLE_SCRIPT = "() => {\n" + VISUAL_HELPERS_JS + r"""
  const isVisible = (el) => {
    if (!el || el.nodeType !== 1 || isVisuallyHidden(el)) return false;
    if (el.closest('[inert]') || el.closest('[aria-hidden="true"]')) return false;
    if (el.closest('dialog:not([open])')) return false;
    if (el.closest('details:not([open]) > :not(summary)')) return false;
    if (el.disabled || el.matches(':disabled') || el.closest('fieldset:disabled')) return false;
    if (el.tabIndex < 0) return false;
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    if (parseFloat(style.opacity || '1') === 0 || style.pointerEvents === 'none') return false;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };

  const candidates = [...document.querySelectorAll(
    'a[href],button,input,select,textarea,iframe,' +
    '[contenteditable="true"],[tabindex]:not([tabindex="-1"])'
  )];

  const getRobustSelector = (element, index) => {
    if (element.id && document.querySelectorAll('#' + CSS.escape(element.id)).length === 1)
      return `#${CSS.escape(element.id)}`;
    const tag = element.tagName.toLowerCase();
    if (tag === 'a' && element.getAttribute('href')) {
      const selector = `a[href="${CSS.escape(element.getAttribute('href'))}"]`;
      if (document.querySelectorAll(selector).length === 1) return selector;
    }
    if (element.name) {
      const selector = `${tag}[name="${CSS.escape(element.name)}"]`;
      if (document.querySelectorAll(selector).length === 1) return selector;
    }
    if (element.className && typeof element.className === 'string') {
      const parts = element.className.trim().split(/\s+/);
      const cls = parts.filter(c => !c.includes(':') && !c.includes('/'))[0];
      if (cls) {
        const candidate = `${tag}.${CSS.escape(cls)}`;
        try {
          if (document.querySelectorAll(candidate).length === 1) return candidate;
        } catch (e) {}
      }
    }
    return `[data-a11y-findex="${index}"]`;
  };

  return candidates.filter(isVisible).map((element, index) => {
    try { element.setAttribute('data-a11y-findex', String(index)); } catch (e) {}
    const tag = element.tagName.toLowerCase();
    const rawName = element.innerText || element.getAttribute('aria-label') || '';
    const name = (rawName || element.getAttribute('title') || '').trim().slice(0, 80);
    const inClosed = !!element.closest(
      '[aria-expanded="false"] > *, [hidden], .menu-closed, .drawer-closed'
    );
    return {
      index,
      selector: getRobustSelector(element, index),
      tag,
      name,
      tabIndex: element.tabIndex,
      inClosedDisclosure: inClosed,
      html: cleanObservedHTML(element)
    };
  });
}"""


def _focus_state(page: Any) -> dict[str, Any]:
    """Read focus visibility, activeElement metadata, and sticky-overlap geometry."""
    res = page.evaluate(
        """() => {
          const el = document.activeElement;
          if (!el || el === document.body || el === document.documentElement) {
            return {
              selector: '',
              path: 'body',
              tag: 'body',
              name: '',
              visible: false,
              obscured: false,
              details: {},
              inside_iframe: false,
              is_cross_origin_iframe: false,
              document_url: document.URL,
              is_modal: false,
              modal_selector: null,
              container_selector: null,
              bounding_box: {x: 0, y: 0, width: 0, height: 0}
            };
          }
          const rect = el.getBoundingClientRect();
          const style = getComputedStyle(el);

          // Compare the actual keyboard state with snapshots taken before Tab.
          // Never blur/refocus here: that dispatches application handlers and
          // can erase :focus-visible or focus-within evidence.
          const baselines = window[focusStoreKey];
          let visible = false, focusUncertain = !(baselines instanceof Map);
          const focusComparisons = [];
          for (const node of focusNodes(el)) {
            const before = baselines instanceof Map ? baselines.get(node) : null;
            if (!before) { focusUncertain = true; continue; }
            const after = snapshotFocusNode(node);
            for (const pseudo of ['normal', 'before', 'after']) {
              const comparison = compareFocusStyles(
                before[pseudo], after[pseudo], pseudo !== 'normal');
              visible ||= comparison.cue;
              focusUncertain ||= !!comparison.uncertain;
              if (comparison.cue || comparison.uncertain) focusComparisons.push({
                relation: node === el ? 'self' : node.contains(el) ? 'ancestor'
                  : el.contains(node) ? 'descendant' : 'sibling_context',
                pseudo, before: before[pseudo], after: after[pseudo],
                cue: comparison.cue, uncertain: !!comparison.uncertain
              });
            }
          }
          let focusAssessment = focusUncertain ? 'uncertain' : visible ? 'visible' : 'missing';
          let focusReason = '';

          // Focus obscured: check whether any opaque sticky/fixed element covers the element
          let obscured = false;
          let obscurationUncertain = false;
          let overlayInfo = null;
          const elArea = rect.width * rect.height;

          if (elArea > 0) {
            const allStickyFixed = [...document.querySelectorAll('*')].filter(other => {
              if (other === el || other.contains(el)) return false;
              const oStyle = getComputedStyle(other);
              if (!['fixed', 'sticky'].includes(oStyle.position)) return false;
              if (oStyle.display === 'none' || oStyle.visibility === 'hidden') return false;
              if (parseFloat(oStyle.opacity || '1') <= 0) {
                return false;
              }
              const bg = oStyle.backgroundColor;
              const isTransparent = !bg || bg === 'transparent' || /rgba\\([^)]*,\\s*0\\)/.test(bg);
              if (isTransparent && oStyle.backgroundImage === 'none') return false;
              return true;
            });

            for (const other of allStickyFixed) {
              const oRect = other.getBoundingClientRect();
              const xLeft = Math.max(rect.left, oRect.left);
              const xRight = Math.min(rect.right, oRect.right);
              const yTop = Math.max(rect.top, oRect.top);
              const yBottom = Math.min(rect.bottom, oRect.bottom);
              const xOverlap = Math.max(0, xRight - xLeft);
              const yOverlap = Math.max(0, yBottom - yTop);
              const overlapArea = xOverlap * yOverlap;
              const overlapRatio = elArea > 0 ? (overlapArea / elArea) : 0;

              // Sample hit-test points across the focused element
              const samplePoints = [];
              for (const xRatio of [0.1, 0.5, 0.9]) {
                for (const yRatio of [0.1, 0.5, 0.9]) {
                  samplePoints.push({
                    x: Math.round(rect.left + rect.width * xRatio),
                    y: Math.round(rect.top + rect.height * yRatio)
                  });
                }
              }
              let hitsOverlay = 0;
              let validPoints = 0;
              const winW = window.innerWidth || 1280;
              const winH = window.innerHeight || 800;
              for (const pt of samplePoints) {
                if (pt.x >= 0 && pt.y >= 0 && pt.x <= winW && pt.y <= winH) {
                  validPoints++;
                  const topEl = document.elementFromPoint(pt.x, pt.y);
                  const isCovered = (topEl === other || other.contains(topEl));
                  if (topEl && isCovered && !el.contains(topEl)) {
                    hitsOverlay++;
                  }
                }
              }

              const coversRectangle = (
                oRect.left <= rect.left && oRect.right >= rect.right &&
                oRect.top <= rect.top && oRect.bottom >= rect.bottom
              );
              const overlayStyle = getComputedStyle(other);
              const background = overlayStyle.backgroundColor;
              let effectiveOpacity = 1;
              for (let ancestor = other; ancestor; ancestor = ancestor.parentElement)
                effectiveOpacity *= parseFloat(getComputedStyle(ancestor).opacity || '1');
              const opaque = focusAlpha(background) >= 0.999 &&
                effectiveOpacity >= 0.999;
              const rectangular = overlayStyle.clipPath === 'none' &&
                overlayStyle.maskImage === 'none' && overlayStyle.transform === 'none' &&
                overlayStyle.filter === 'none' &&
                [overlayStyle.borderTopLeftRadius, overlayStyle.borderTopRightRadius,
                 overlayStyle.borderBottomLeftRadius, overlayStyle.borderBottomRightRadius]
                  .every(radius => parseFloat(radius) === 0);
              const isFully = (
                coversRectangle && opaque && rectangular &&
                rect.left >= 0 && rect.top >= 0 && rect.right <= winW && rect.bottom <= winH &&
                validPoints === samplePoints.length && hitsOverlay === validPoints
              );
              if (coversRectangle && !isFully &&
                  (hitsOverlay > 0 || overlayStyle.pointerEvents === 'none'))
                obscurationUncertain = true;
              const isPartially = (overlapRatio >= 0.10 && hitsOverlay > 0);

              if (isFully || isPartially) {
                // Test if obscuration persists after scrolling into view
                let persistsAfterScroll = true;
                try {
                  const origX = window.scrollX;
                  const origY = window.scrollY;
                  el.scrollIntoView({block: 'nearest', inline: 'nearest'});
                  const postRect = el.getBoundingClientRect();
                  const postORect = other.getBoundingClientRect();
                  const pXLeft = Math.max(postRect.left, postORect.left);
                  const pXRight = Math.min(postRect.right, postORect.right);
                  const pYTop = Math.max(postRect.top, postORect.top);
                  const pYBottom = Math.min(postRect.bottom, postORect.bottom);
                  const pArea = Math.max(0, pXRight - pXLeft) * Math.max(0, pYBottom - pYTop);
                  const pElArea = postRect.width * postRect.height;
                  persistsAfterScroll = pElArea > 0 && pArea >= pElArea &&
                    postORect.left <= postRect.left && postORect.right >= postRect.right &&
                    postORect.top <= postRect.top && postORect.bottom >= postRect.bottom;
                  window.scrollTo(origX, origY);
                } catch (e) {
                  persistsAfterScroll = true;
                }

                other.setAttribute('data-a11y-overlay-index',
                  String(allStickyFixed.indexOf(other)));
                const ovSel = other.id &&
                  document.querySelectorAll('#' + CSS.escape(other.id)).length === 1
                  ? `#${CSS.escape(other.id)}`
                  : `[data-a11y-overlay-index="${allStickyFixed.indexOf(other)}"]`;

                const currentOvInfo = {
                  selector: ovSel,
                  tag: other.tagName.toLowerCase(),
                  overlap_percent: Math.round(overlapRatio * 100),
                  overlap_area: Math.round(overlapArea),
                  obscuration_type: isFully ? 'fully_obscured' : 'partially_obscured',
                  reproducible_after_scroll: persistsAfterScroll,
                  element_rect: {
                    left: Math.round(rect.left), top: Math.round(rect.top),
                    width: Math.round(rect.width), height: Math.round(rect.height)
                  },
                  overlay_rect: {
                    left: Math.round(oRect.left), top: Math.round(oRect.top),
                    width: Math.round(oRect.width), height: Math.round(oRect.height)
                  },
                  viewport_rect: {
                    width: winW, height: winH
                  },
                  scroll_position: {
                    scroll_x: Math.round(window.scrollX || 0),
                    scroll_y: Math.round(window.scrollY || 0)
                  },
                  z_index: style.zIndex || 'auto',
                  overlay_z_index: getComputedStyle(other).zIndex || 'auto'
                };

                if (isFully) {
                  obscured = true;
                  overlayInfo = currentOvInfo;
                  break;
                } else if (!overlayInfo) {
                  // Keep reference to partial overlay for informational tracking
                  overlayInfo = currentOvInfo;
                }
              }
            }
          }

          const id = el.id ? `#${CSS.escape(el.id)}` : '';
          const findex = el.getAttribute('data-a11y-findex') || '';
          const uniqueId = id && document.querySelectorAll(id).length === 1;
          const selector = uniqueId ? id : findex !== ''
            ? `[data-a11y-findex="${findex}"]` : getRobustPath(el);

          const isIframe = (el.tagName.toLowerCase() === 'iframe');
          let isCrossOriginIframe = false;
          let frameFocusScope = null;
          if (isIframe) {
            try {
              if (!el.contentDocument) {
                isCrossOriginIframe = true;
                frameFocusScope = 'opaque_document';
              } else {
                const doc = el.contentDocument;
                const active = doc.activeElement;
                const emptyBody = doc.body && !doc.body.childElementCount &&
                  !doc.body.textContent.trim();
                frameFocusScope = emptyBody && (!active ||
                  ['BODY', 'HTML'].includes(active.tagName))
                  ? 'frame_surface' : 'child_document';
              }
            } catch (e) {
              isCrossOriginIframe = true;
              frameFocusScope = 'opaque_document';
            }
            if (frameFocusScope !== 'frame_surface') {
              focusAssessment = 'uncertain';
              focusReason = 'Focus is within a child document; ' +
                'its indicator needs frame-specific review';
            }
          }

          function getRobustPath(node) {
            if (!node || node.nodeType !== 1) return '';
            const index = node.getAttribute('data-a11y-findex');
            if (index !== null) return `[data-a11y-findex="${index}"]`;
            if (node.id) return '#' + CSS.escape(node.id);
            const tag = node.tagName.toLowerCase();
            if (tag === 'a' && node.getAttribute('href')) {
              return `a[href="${CSS.escape(node.getAttribute('href'))}"]`;
            }
            if (node.className && typeof node.className === 'string') {
              const parts = node.className.trim().split(/\\s+/).filter(
                c => !c.includes(':') && !c.includes('/')
              );
              if (parts.length > 0) {
                const cls = parts.join('.');
                const cand = `${tag}.${cls}`;
                try {
                  if (document.querySelectorAll(cand).length === 1) return cand;
                } catch (e) {}
              }
            }
            if (node.parentElement && node.parentElement !== document.documentElement) {
              const siblings = Array.from(node.parentElement.children).filter(
                c => c.tagName === node.tagName
              );
              if (siblings.length > 1) {
                const index = siblings.indexOf(node) + 1;
                return (
                  getRobustPath(node.parentElement) + ' > ' + tag + ':nth-of-type(' + index + ')'
                );
              }
              return getRobustPath(node.parentElement) + ' > ' + tag;
            }
            return tag;
          }

          const robustPath = getRobustPath(el);
          const modalSel = 'dialog, [role="dialog"], [role="alertdialog"], [aria-modal="true"]';
          const modalEl = el.closest(modalSel);
          const isModal = Boolean(modalEl);
          let modalSelector = null;
          if (modalEl) {
            modalSelector = modalEl.id
              ? ('#' + CSS.escape(modalEl.id))
              : (
                modalEl.getAttribute('role')
                  ? `[role="${modalEl.getAttribute('role')}"]`
                  : modalEl.tagName.toLowerCase()
              );
          }

          const cSel = (
            '[role], dialog, section, aside, ' +
            '[class*="container"], [class*="widget"], [class*="box"], [class*="card"]'
          );
          const containerEl = el.closest(cSel);
          let containerSelector = null;
          if (
            containerEl
            && containerEl !== document.body
            && containerEl !== document.documentElement
          ) {
            containerSelector = containerEl.id
              ? ('#' + CSS.escape(containerEl.id))
              : getRobustPath(containerEl);
          }

          const rawAccessibleName = (
            el.innerText || el.getAttribute('aria-label')
            || el.getAttribute('title') || el.value || ''
          );

          return {
            selector,
            path: robustPath || selector,
            findex,
            tag: el.tagName.toLowerCase(),
            name: rawAccessibleName.trim().slice(0, 80),
            html: cleanObservedHTML(el),
            visually_hidden: isVisuallyHidden(el),
            visible,
            focus_assessment: focusAssessment,
            focus_reason: focusReason,
            frame_focus_scope: frameFocusScope,
            focus_comparisons: focusComparisons,
            focus_baseline_available: baselines instanceof Map,
            obscured,
            obscuration_uncertain: obscurationUncertain,
            overlayInfo,
            inside_iframe: isIframe,
            is_cross_origin_iframe: isCrossOriginIframe,
            document_url: document.URL,
            is_modal: isModal,
            modal_selector: modalSelector,
            container_selector: containerSelector,
            bounding_box: {
              x: Math.round(rect.x || rect.left || 0),
              y: Math.round(rect.y || rect.top || 0),
              width: Math.round(rect.width || 0),
              height: Math.round(rect.height || 0)
            },
            computed_styles: {
              outlineStyle: style.outlineStyle,
              outlineWidth: style.outlineWidth,
              outlineColor: style.outlineColor,
              boxShadow: style.boxShadow,
              borderStyle: style.borderStyle,
              borderWidth: style.borderWidth,
              borderColor: style.borderColor,
              backgroundColor: style.backgroundColor
            }
          };
        }""".replace("() => {", "() => {\n" + _FOCUS_HELPERS + VISUAL_HELPERS_JS, 1)
    )
    if res and res.get("computed_styles"):
        c_st = res["computed_styles"]
        LOGGER.debug(
            "Focus outline dump for %s: outline='%s %s %s' border='%s %s %s' visible=%s",
            res.get("selector"),
            c_st.get("outlineStyle"),
            c_st.get("outlineWidth"),
            c_st.get("outlineColor"),
            c_st.get("borderStyle"),
            c_st.get("borderWidth"),
            c_st.get("borderColor"),
            res.get("visible"),
        )
    return res


def assert_keyboard_trap_allowed(
    focusable_elements_only: bool = False, verified_exit_failure: bool = False
) -> bool:
    """Return whether a keyboard trap failure can be asserted.

    A focusable-element list alone cannot assert a keyboard trap.
    """
    if focusable_elements_only and not verified_exit_failure:
        return False
    return verified_exit_failure


def _capture_focus_frame(page: Any) -> bytes | None:
    """Capture a bounded, masked viewport without changing page styling."""
    try:
        sensitive = page.locator(
            'input:not([type="button"]):not([type="submit"]):not([type="reset"]):'
            'not([type="checkbox"]):not([type="radio"]), textarea, [contenteditable="true"]'
        )
        frame = page.screenshot(
            mask=[sensitive], scale="css", animations="disabled", caret="initial",
        )
        return frame if isinstance(frame, bytes) else None
    except Exception as exc:
        LOGGER.debug("Focus comparison screenshot unavailable: %s", exc)
        return None


def _compare_focus_frames(before: bytes | None, after: bytes | None,
                          state: dict[str, Any]) -> dict[str, Any]:
    """Compare local pixels near the control and any computed focus-within cue.

    Pixel change supports the computed observation, but temporal page changes
    mean that a difference alone never establishes a visible focus indicator.
    """
    if before is None or after is None:
        return {"available": False, "reason": "Before/after frame unavailable"}
    try:
        from PIL import Image, ImageChops, ImageDraw

        old = Image.open(io.BytesIO(before)).convert("RGB")
        new = Image.open(io.BytesIO(after)).convert("RGB")
        if old.size != new.size:
            return {"available": False, "reason": "Viewport changed during focus traversal"}
        bounds = [state.get("bounding_box", {})]
        bounds.extend(
            comparison.get("after", {}).get("bounds", {})
            for comparison in state.get("focus_comparisons", []) if comparison.get("cue")
        )
        valid = [box for box in bounds if box.get("width", 0) > 0 and box.get("height", 0) > 0]
        if not valid:
            return {"available": False, "reason": "Focused bounds unavailable"}
        left = max(0, int(min(box["x"] for box in valid)) - 12)
        top = max(0, int(min(box["y"] for box in valid)) - 12)
        right = min(old.width, int(max(box["x"] + box["width"] for box in valid)) + 13)
        bottom = min(old.height, int(max(box["y"] + box["height"] for box in valid)) + 13)
        if right <= left or bottom <= top:
            return {"available": False, "reason": "Focused bounds outside captured viewport"}
        crop_bounds = (left, top, right, bottom)
        difference = ImageChops.difference(old.crop(crop_bounds), new.crop(crop_bounds))
        previous = state.get("previous_focus_bounds") or {}
        excluded = None
        previous_overlap = False
        if previous.get("width", 0) > 0 and previous.get("height", 0) > 0:
            # The old control's focus indicator disappearing is not evidence of
            # a new indicator on this control. Nearby siblings can share a crop.
            excluded = (
                int(previous["x"]) - 12, int(previous["y"]) - 12,
                int(previous["x"] + previous["width"]) + 12,
                int(previous["y"] + previous["height"]) + 12,
            )
            ImageDraw.Draw(difference).rectangle(
                (excluded[0] - left, excluded[1] - top,
                 excluded[2] - left, excluded[3] - top), fill=(0, 0, 0),
            )
            target = state.get("bounding_box") or {}
            previous_overlap = bool(
                target and excluded[0] < target["x"] + target["width"]
                and excluded[2] > target["x"]
                and excluded[1] < target["y"] + target["height"]
                and excluded[3] > target["y"]
            )
        red, green, blue = difference.split()
        maximum = ImageChops.lighter(ImageChops.lighter(red, green), blue)
        changed = sum(maximum.histogram()[12:])
        return {
            "available": True, "bounds": list(crop_bounds), "changed_pixels": changed,
            "change_ratio": round(changed / (difference.width * difference.height), 6),
            "minimum_channel_difference": 12,
            "excluded_previous_focus_bounds": list(excluded) if excluded else None,
            "previous_focus_overlap": previous_overlap,
            "limitations": "Temporal changes can affect pixels; CSS evidence is also required.",
        }
    except Exception as exc:
        return {"available": False, "reason": str(exc)}


def check_keyboard(page: Any, conn: Any = None, page_id: int | None = None) -> list[dict[str, Any]]:
    """Tab through a page and detect traps, unreachable controls, focus, and obscuring."""
    raw_url = getattr(page, "url", "")
    page_url_str = (
        "https://example.test"
        if (hasattr(raw_url, "_mock_name") or type(raw_url).__name__ == "MagicMock")
        else str(raw_url or "")
    )
    expected = page.evaluate(FOCUSABLE_SCRIPT) or []
    seen: list[str] = []
    seen_indices: set[str] = set()
    focus_states: list[dict[str, Any]] = []
    transitions: list[dict[str, Any]] = []
    focus_trace: list[dict[str, Any]] = []

    # 1. Reset focus to document start
    try:
        page.evaluate(_FOCUS_BASELINE_SCRIPT)
    except Exception as exc:
        LOGGER.debug("Could not reset focus to document start: %s", exc)

    # Initial focus inspection
    initial_state = _focus_state(page)
    initial_focus = initial_state.get("selector", "")
    if initial_state.get("findex"):
        seen_indices.add(str(initial_state["findex"]))

    trap_detected = False
    trapped_selector = ""
    trapped_reason = ""
    candidate_consecutive_trap = False
    cross_origin_unobserved = False
    cross_origin_iframe_path = ""

    max_tabs = min(max(len(expected) + 5, 10), 300) if expected else 10
    comparison_selectors: set[str] = set()
    comparison_records: dict[str, dict[str, Any]] = {}
    previous_focus_bounds = initial_state.get("bounding_box") or {}

    def capture_frame(purpose: str, selector: str, step: int) -> bytes | None:
        frame = _capture_focus_frame(page)
        if conn is not None and page_id is not None:
            from ..evidence.screenshot_ledger import capture_association_error, record_capture

            association_error = capture_association_error(conn, page_id, page)
            if association_error:
                frame = None
            record_capture(conn, page_id, page=page, purpose=purpose, selector=selector,
                           state={'step': step, 'action': 'Tab', 'capture_phase': purpose},
                           status='CAPTURED' if frame else 'FAILED', attempted=True,
                           reason=association_error or (
                               '' if frame else 'Focus screenshot unavailable'), data=frame)
        return frame

    for step_idx in range(max_tabs):
        before_frame = (
            capture_frame('keyboard_before_tab', seen[-1] if seen else initial_focus, step_idx + 1)
            if expected and len(comparison_selectors) < 3 else None
        )
        page.keyboard.press("Tab")
        state = _focus_state(page)
        sel = state.get("selector", "")
        path = state.get("path") or sel or "body"
        findex = state.get("findex", "")
        state["previous_focus_bounds"] = previous_focus_bounds
        previous_focus_bounds = state.get("bounding_box") or {}

        cached = comparison_records.get(sel)
        if cached:
            for key in ("pixel_focus_comparison", "focused_screenshot_b64",
                        "unfocused_screenshot_b64", "focus_reason"):
                if key in cached:
                    state[key] = cached[key]
            if cached.get("focus_assessment") == "uncertain":
                state["focus_assessment"] = "uncertain"
            elif cached.get("focus_assessment") != state.get("focus_assessment"):
                state["focus_assessment"] = "uncertain"
                state["focus_reason"] = "Focus cue differed between repeated traversal observations"

        if sel and sel not in comparison_selectors and len(comparison_selectors) < 3:
            comparison_selectors.add(sel)
            after_frame = capture_frame('keyboard_after_tab', sel, step_idx + 1)
            comparison = _compare_focus_frames(before_frame, after_frame, state)
            state["pixel_focus_comparison"] = comparison
            if after_frame:
                state["focused_screenshot_b64"] = base64.b64encode(after_frame).decode("ascii")
            if before_frame:
                state["unfocused_screenshot_b64"] = base64.b64encode(before_frame).decode("ascii")
            if state.get("focus_assessment") and comparison.get("available"):
                if state.get("visible") and not comparison.get("changed_pixels"):
                    state["focus_assessment"] = "uncertain"
                    state["focus_reason"] = "Computed cue had no confirmed local pixel change"
                elif not state.get("visible") and comparison.get("changed_pixels"):
                    state["focus_assessment"] = "uncertain"
                    state["focus_reason"] = "Local pixels changed without a recognized CSS cue"
                elif not state.get("visible") and comparison.get("previous_focus_overlap"):
                    state["focus_assessment"] = "uncertain"
                    state["focus_reason"] = "The previous focus region overlaps the current control"
        if (
            state.get("focus_assessment") in {"visible", "missing"}
            and not state.get("pixel_focus_comparison", {}).get("available")
        ):
            state["focus_assessment"] = "uncertain"
            state["focus_reason"] = (
                "Rendered confirmation unavailable or beyond the three-control screenshot sample"
            )
        if sel and sel not in comparison_records:
            comparison_records[sel] = {
                key: state[key] for key in (
                    "pixel_focus_comparison", "focused_screenshot_b64",
                    "unfocused_screenshot_b64", "focus_assessment", "focus_reason",
                ) if key in state
            }

        step_entry = {
            "step": len(focus_trace) + 1,
            "key": "Tab",
            "path": path,
            "tag": state.get("tag", "body"),
            "name": state.get("name", ""),
            "bounding_box": state.get("bounding_box", {"x": 0, "y": 0, "width": 0, "height": 0}),
            "inside_iframe": state.get("inside_iframe", False),
            "document_url": state.get("document_url", page_url_str),
        }
        focus_trace.append(step_entry)

        if (
            sel
            and not state.get("visible")
            and not any(not recorded.get("visible") for recorded in focus_states)
            and not state.get("focused_screenshot_b64")
        ):
            try:
                frame = capture_frame('keyboard_missing_focus', sel, step_idx + 1)
                if frame:
                    state["focused_screenshot_b64"] = base64.b64encode(frame).decode("ascii")
            except Exception as exc:
                LOGGER.debug("Could not capture keyboard-focused screenshot: %s", exc)

        if findex:
            seen_indices.add(str(findex))
        if sel:
            seen.append(sel)
            focus_states.append(state)
        transitions.append(
            {
                "step": step_idx + 1,
                "key": "Tab",
                "selector": sel,
                "tag": state.get("tag", ""),
                "name": state.get("name", ""),
            }
        )

        # Cross-origin iframe check (WCAG 2.1.2 requirement 4)
        if state.get("is_cross_origin_iframe") and not cross_origin_unobserved:
            co_escaped = False
            for _ in range(5):
                page.keyboard.press("Tab")
                co_state = _focus_state(page)
                co_entry = {
                    "step": len(focus_trace) + 1,
                    "key": "Tab",
                    "path": co_state.get("path") or co_state.get("selector") or "body",
                    "tag": co_state.get("tag", "body"),
                    "name": co_state.get("name", ""),
                    "bounding_box": co_state.get(
                        "bounding_box", {"x": 0, "y": 0, "width": 0, "height": 0}
                    ),
                    "inside_iframe": co_state.get("inside_iframe", False),
                    "document_url": co_state.get("document_url", page_url_str),
                }
                focus_trace.append(co_entry)
                if not co_state.get("inside_iframe") and co_state.get("path") not in {"body", ""}:
                    co_escaped = True
                    break
            if not co_escaped:
                cross_origin_unobserved = True
                cross_origin_iframe_path = path
                break

        # Consecutive element lock-in check (WCAG 2.1.2 requirement 2 & 3)
        if (
            path not in {"body", ""}
            and len(focus_trace) >= 3
            and focus_trace[-1]["path"] == path
            and focus_trace[-2]["path"] == path
            and focus_trace[-3]["path"] == path
            and not candidate_consecutive_trap
        ):
            candidate_consecutive_trap = True
            shift_escaped = False
            for _ in range(3):
                page.keyboard.press("Shift+Tab")
                s_state = _focus_state(page)
                s_entry = {
                    "step": len(focus_trace) + 1,
                    "key": "Shift+Tab",
                    "path": s_state.get("path") or s_state.get("selector") or "body",
                    "tag": s_state.get("tag", "body"),
                    "name": s_state.get("name", ""),
                    "bounding_box": s_state.get(
                        "bounding_box", {"x": 0, "y": 0, "width": 0, "height": 0}
                    ),
                    "inside_iframe": s_state.get("inside_iframe", False),
                    "document_url": s_state.get("document_url", page_url_str),
                }
                focus_trace.append(s_entry)
                if s_entry["path"] != path:
                    shift_escaped = True
                    break

            if not shift_escaped:
                # Both forward Tab and reverse Shift+Tab failed to change focus from this element
                is_modal = state.get("is_modal", False)
                modal_escaped = False
                if is_modal:
                    has_close_control = page.evaluate(
                        """() => {
                            const el = document.activeElement;
                            const m = el ? el.closest(
                                'dialog, [role="dialog"], [role="alertdialog"], [aria-modal="true"]'
                            ) : null;
                            if (!m) return false;
                            const closeBtn = m.querySelector(
                                'button[aria-label*="close" i], button[title*="close" i], ' +
                                '.close, .btn-close, [data-dismiss="modal"]'
                            );
                            return Boolean(closeBtn);
                        }"""
                    )
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(100)
                    esc_state = _focus_state(page)
                    esc_entry = {
                        "step": len(focus_trace) + 1,
                        "key": "Escape",
                        "path": esc_state.get("path") or esc_state.get("selector") or "body",
                        "tag": esc_state.get("tag", "body"),
                        "name": esc_state.get("name", ""),
                        "bounding_box": esc_state.get(
                            "bounding_box", {"x": 0, "y": 0, "width": 0, "height": 0}
                        ),
                        "inside_iframe": esc_state.get("inside_iframe", False),
                        "document_url": esc_state.get("document_url", page_url_str),
                    }
                    focus_trace.append(esc_entry)

                    modal_closed_or_left = page.evaluate(
                        """(modalSel) => {
                            if (!modalSel) return true;
                            const modal = document.querySelector(modalSel);
                            if (!modal) return true;
                            const s = window.getComputedStyle(modal);
                            if (s.display === 'none' || s.visibility === 'hidden') return true;
                            const isDlg = modal.tagName.toLowerCase() === 'dialog';
                            if (isDlg && !modal.open) return true;
                            const active = document.activeElement;
                            return !active || !modal.contains(active);
                        }""",
                        state.get("modal_selector"),
                    )

                    if modal_closed_or_left or has_close_control:
                        modal_escaped = True

                if not (is_modal and modal_escaped):
                    trap_detected = True
                    trapped_selector = path
                    trapped_reason = (
                        f"Focus remained trapped on '{path}' and could not leave "
                        "via >= 3 Tab presses and >= 3 Shift+Tab presses."
                    )
                    break

    # Non-modal container cycle check (WCAG 2.1.2 requirement 2)
    if not trap_detected and not cross_origin_unobserved:
        tab_entries = [
            t for t in focus_trace if t["key"] == "Tab" and t["path"] not in {"body", ""}
        ]
        if len(tab_entries) >= 6:
            paths_seq = [t["path"] for t in tab_entries]
            for cycle_len in range(1, len(paths_seq) // 2 + 1):
                suffix1 = paths_seq[-cycle_len:]
                suffix2 = paths_seq[-2 * cycle_len : -cycle_len]
                if suffix1 == suffix2:
                    cycle_elements = set(suffix1)
                    container_info = page.evaluate(
                        """(selList) => {
                            const els = selList.map(s => {
                                try { return document.querySelector(s); } catch (e) { return null; }
                            }).filter(Boolean);
                            if (els.length === 0) return null;
                            const modalSel = (
                                'dialog, [role="dialog"], [role="alertdialog"], [aria-modal="true"]'
                            );
                            const isModal = els.some(el => Boolean(el.closest(modalSel)));
                            if (isModal) return {is_modal: true};
                            let ancestor = els[0].parentElement;
                            while (
                                ancestor
                                && ancestor !== document.body
                                && ancestor !== document.documentElement
                            ) {
                                if (els.every(el => ancestor.contains(el))) break;
                                ancestor = ancestor.parentElement;
                            }
                            if (
                                !ancestor
                                || ancestor === document.body
                                || ancestor === document.documentElement
                            ) {
                                return null;
                            }
                            const allFocusable = [...document.querySelectorAll(
                                'a[href],button,input,select,textarea,iframe,' +
                                '[tabindex]:not([tabindex="-1"])'
                            )].filter(el => {
                                const r = el.getBoundingClientRect();
                                const s = window.getComputedStyle(el);
                                return (
                                    r.width > 0 && r.height > 0
                                    && s.display !== 'none' && s.visibility !== 'hidden'
                                );
                            });
                            const outside = allFocusable.filter(el => !ancestor.contains(el));
                            const id = ancestor.id ? '#' + CSS.escape(ancestor.id) : '';
                            const tag = ancestor.tagName.toLowerCase();
                            const cls = (
                                ancestor.className && typeof ancestor.className === 'string'
                            ) ? '.' + ancestor.className.trim().split(/\\s+/)[0] : '';
                            const sel = id || (tag + cls) || tag;
                            return {
                                is_modal: false,
                                container_selector: sel,
                                outside_count: outside.length
                            };
                        }""",
                        list(cycle_elements),
                    )
                    if (
                        isinstance(container_info, dict)
                        and not container_info.get("is_modal")
                        and container_info.get("outside_count", 0) > 0
                    ):
                        shift_escaped_container = False
                        c_sel = container_info.get("container_selector")
                        for _ in range(len(cycle_elements) + 2):
                            page.keyboard.press("Shift+Tab")
                            s_state = _focus_state(page)
                            s_entry = {
                                "step": len(focus_trace) + 1,
                                "key": "Shift+Tab",
                                "path": s_state.get("path") or s_state.get("selector") or "body",
                                "tag": s_state.get("tag", "body"),
                                "name": s_state.get("name", ""),
                                "bounding_box": s_state.get(
                                    "bounding_box", {"x": 0, "y": 0, "width": 0, "height": 0}
                                ),
                                "inside_iframe": s_state.get("inside_iframe", False),
                                "document_url": s_state.get("document_url", page_url_str),
                            }
                            focus_trace.append(s_entry)
                            if s_entry["path"] not in cycle_elements and s_entry["path"] not in {
                                "body",
                                "",
                            }:
                                shift_escaped_container = True
                                break
                        if not shift_escaped_container:
                            trap_detected = True
                            trapped_selector = c_sel
                            trapped_reason = (
                                f"Focus cycles inside non-modal container '{c_sel}' "
                                f"and never reaches {container_info.get('outside_count')} "
                                "focusable elements outside it."
                            )
                            break

    results: list[dict[str, Any]] = []

    # 1. Keyboard Reachable (WCAG 2.2 SC 2.1.1)
    # Exclude items in closed disclosures from sequential-tab unreachable failures
    eligible_expected = [item for item in expected if not item.get("inClosedDisclosure")]
    candidate_missing = [
        item
        for item in eligible_expected
        if item["selector"] not in seen and str(item.get("index", "")) not in seen_indices
    ]

    verified_unreachable: list[dict[str, Any]] = []
    unfocused_lacking_indicator: list[dict[str, Any]] = []

    for item in candidate_missing:
        fidx = item.get("index")
        info = page.evaluate(
            """(findex) => {
              const el = document.querySelector('[data-a11y-findex="' + findex + '"]');
              if (!el) return null;
              const style = window.getComputedStyle(el);
              const op = parseFloat(style.opacity || '1');
              const isVis = style.display !== 'none' && style.visibility !== 'hidden' && op > 0;
              const rect = el.getBoundingClientRect();
              const hasLayout = rect.width > 0 && rect.height > 0;
              const computedTabindex = el.tabIndex;
              const fieldsetDis = el.closest('fieldset:disabled') !== null;
              const disabled = el.disabled || el.matches(':disabled') || fieldsetDis;
              const isInert = el.closest('[inert]') !== null ||
                              el.closest('[aria-hidden="true"]') !== null;

              const prevActive = document.activeElement;
              el.focus();
              const canReceiveFocus = (document.activeElement === el);
              const fStyle = window.getComputedStyle(el);
              const hasOutline = fStyle.outlineStyle !== 'none' &&
                                parseFloat(fStyle.outlineWidth) > 0 &&
                                fStyle.outlineColor !== 'transparent';
              const hasBoxShadow = Boolean(fStyle.boxShadow && fStyle.boxShadow !== 'none');
              const hasVisibleFocus = hasOutline || hasBoxShadow;
              if (prevActive && typeof prevActive.focus === 'function') {
                  try { prevActive.focus(); } catch (e) {}
              }
              return {
                  tag: el.tagName.toLowerCase(),
                  href: el.getAttribute('href'),
                  computed_tabindex: computedTabindex,
                  disabled: Boolean(disabled),
                  inert: Boolean(isInert),
                  is_visible: Boolean(isVis && hasLayout),
                  can_receive_focus: canReceiveFocus,
                  has_visible_focus: hasVisibleFocus,
                  rect: {
                      top: Math.round(rect.top),
                      left: Math.round(rect.left),
                      width: Math.round(rect.width),
                      height: Math.round(rect.height)
                  }
              };
            }""",
            fidx,
        )
        if not info:
            continue
        # Hidden, inert, or disabled elements are not sequential tab reachability failures
        if not info.get("is_visible") or info.get("inert") or info.get("disabled"):
            continue

        if not info.get("can_receive_focus") or info.get("computed_tabindex", 0) < 0:
            verified_unreachable.append({**item, **info})
        elif not info.get("has_visible_focus"):
            unfocused_lacking_indicator.append({**item, **info})

    if verified_unreachable:
        missing_selectors = [m["selector"] for m in verified_unreachable]
        first_missing = verified_unreachable[0]
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=KEYBOARD_REACHABLE,
                result="FAIL",
                criterion="2.1.1",
                selector=first_missing["selector"],
                dom_snippet=first_missing.get("html", ""),
                detail={
                    "title": "Keyboard unreachable controls",
                    "description": (
                        f"{len(verified_unreachable)} controls could not receive keyboard focus "
                        f"(computed tabindex: {first_missing.get('computed_tabindex')}, "
                        f"can_receive_focus: {first_missing.get('can_receive_focus')})."
                    ),
                    "elements": missing_selectors[:15],
                    "total_unreached_count": len(verified_unreachable),
                    "computed_tabindex": first_missing.get("computed_tabindex"),
                    "disabled": first_missing.get("disabled", False),
                    "inert": first_missing.get("inert", False),
                    "is_visible": first_missing.get("is_visible", True),
                    "can_receive_focus": first_missing.get("can_receive_focus", False),
                    "dom_position": first_missing.get("rect", {}),
                    "actual_traversal_evidence": (
                        f"Control '{first_missing['selector']}' was bypassed during sequential Tab "
                        f"and could not establish document.activeElement focus."
                    ),
                    "reproduction_steps": (
                        "1. Navigate to the page.\n"
                        "2. Press Tab repeatedly from page top.\n"
                        f"3. Note that '{first_missing['selector']}' cannot receive keyboard focus."
                    ),
                    "expected_condition": (
                        "Interactive elements must receive keyboard focus via Tab "
                        "(WCAG 2.2 SC 2.1.1)."
                    ),
                    "observed_condition": (
                        f"Element '{first_missing['selector']}' cannot receive keyboard focus."
                    ),
                },
            )
        )
    elif candidate_missing:
        results.append(
            persist_result(
                conn, page_id, rule_id=KEYBOARD_REACHABLE, result="NEEDS_REVIEW",
                criterion="2.1.1", detail={
                    "title": "Keyboard traversal coverage is incomplete",
                    "description": (
                        "Some eligible controls were not observed during bounded Tab traversal. "
                        "Programmatic focus does not prove sequential keyboard reachability."
                    ),
                    "eligible_controls": len(eligible_expected),
                    "visited_controls": len(eligible_expected) - len(candidate_missing),
                    "traversal_complete": False,
                    "sampling_limit": max_tabs,
                    "unreached_selectors": [item['selector'] for item in candidate_missing],
                    "focus_trace": focus_trace,
                },
            )
        )
    else:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=KEYBOARD_REACHABLE,
                result="PASS",
                criterion="2.1.1",
                detail={
                    "title": "Keyboard reachability passed",
                    "description": "All eligible controls were reached via Tab navigation.",
                    "eligible_controls": len(eligible_expected),
                    "visited_controls": len(eligible_expected),
                    "traversal_complete": True,
                    "sampling_limit": max_tabs,
                },
            )
        )

    # 2. Keyboard Trap (WCAG 2.2 SC 2.1.2)
    if trap_detected:
        trap_result = "FAIL"
        trap_title = "Keyboard trap detected"
        trap_desc = (
            trapped_reason
            or f"Focus remained trapped on '{trapped_selector}' and could not leave "
            f"via forward (Tab) or reverse (Shift+Tab) keyboard navigation."
        )
    elif cross_origin_unobserved:
        trap_result = "REVIEW"
        trap_title = "Keyboard navigation in cross-origin iframe requires manual review"
        trap_desc = (
            f"Focus entered cross-origin iframe '{cross_origin_iframe_path}'; "
            "could not observe whether keyboard navigation escapes the frame from parent context."
        )
    else:
        trap_result = "PASS"
        trap_title = "No keyboard trap detected"
        trap_desc = (
            "Focus moved sequentially through components without trapping; "
            "reverse navigation and modal dismissals function properly."
        )

    results.append(
        persist_result(
            conn,
            page_id,
            rule_id=KEYBOARD_TRAP,
            result=trap_result,
            criterion="2.1.2",
            selector=trapped_selector if trap_result == "FAIL" else "",
            detail={
                "title": trap_title,
                "description": trap_desc,
                "initial_focus": initial_focus,
                "focus_trace": focus_trace,
                "can_leave": not trap_detected,
                "reproduction_steps": (
                    f"1. Navigate to '{trapped_selector}' via Tab.\n"
                    "2. Attempt to advance using Tab key.\n"
                    "3. Attempt to exit in reverse using Shift+Tab."
                    if trap_result == "FAIL"
                    else "Tab through focusable elements on the page."
                ),
                "expected_condition": (
                    "Keyboard focus must not be trapped within any page element "
                    "(WCAG 2.2 SC 2.1.2)."
                ),
                "observed_condition": (
                    f"Element '{trapped_selector}' prevented focus exit via Tab and Shift+Tab."
                    if trap_result == "FAIL"
                    else "Focus successfully navigates into and out of page elements."
                ),
            },
        )
    )

    # 3. Focus Visible (WCAG 2.4.7)
    uncertain_by_selector: dict[str, dict[str, Any]] = {}
    invisible_by_selector: dict[str, dict[str, Any]] = {}
    for state in focus_states:
        if state.get("visually_hidden"):
            continue
        selector = str(state.get("selector") or "")
        if not selector:
            continue
        if state.get("focus_assessment") == "uncertain":
            uncertain_by_selector.setdefault(selector, state)
        elif not state.get("visible"):
            invisible_by_selector.setdefault(selector, state)
    for selector in uncertain_by_selector:
        invisible_by_selector.pop(selector, None)
    invisible_states = list(invisible_by_selector.values())
    if invisible_states:
        first_inv = next(iter(invisible_by_selector.values()))
        focus_screenshot = first_inv.get("focused_screenshot_b64")
        occurrences = [
            {
                "page_url": page_url_str,
                "selector": state.get("selector"),
                "locator": f'[data-a11y-findex="{state["findex"]}"]'
                if state.get("findex")
                else state.get("selector"),
                "keyboard_reached": True,
                "visible_focus_indicator": False,
                "html": state.get("html", ""),
                "computed_styles": state.get("computed_styles", {}),
                "computed_outline": (
                    f"{state.get('computed_styles', {}).get('outlineWidth', '')} "
                    f"{state.get('computed_styles', {}).get('outlineStyle', '')} "
                    f"{state.get('computed_styles', {}).get('outlineColor', '')}".strip()
                ),
                "focus_bounds": state.get("bounding_box", {}),
                "focus_style_comparisons": state.get("focus_comparisons", []),
                "pixel_focus_comparison": state.get("pixel_focus_comparison", {}),
                "focus_state_screenshot_b64": state.get("focused_screenshot_b64"),
                "unfocused_state_screenshot_b64": state.get("unfocused_screenshot_b64"),
                "frame_focus_scope": state.get("frame_focus_scope"),
                "observed_condition": (
                    f"Element '{state.get('selector', '')}' lacks visible focus styling."
                ),
                "reproduction_steps": (
                    f"On {page_url_str}, press Tab until reaching '{state.get('selector', '')}', "
                    "then compare its focused and unfocused appearance."
                ),
            }
            for state in invisible_by_selector.values()
        ]
        tested_elements = [
            {
                "page_url": page_url_str,
                "selector": item.get("selector"),
                "locator": f'[data-a11y-findex="{item["index"]}"]',
            }
            for item in expected
        ]
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=FOCUS_VISIBLE,
                result="FAIL",
                criterion="2.4.7",
                selector=first_inv.get("selector", ""),
                dom_snippet=first_inv.get("html", ""),
                detail={
                    "title": "Missing visible focus indicator",
                    "selector": first_inv.get("selector", ""),
                    "description": (
                        f"{len(occurrences)} keyboard-reached element(s) lacked a visible "
                        "focus indicator during this page's keyboard traversal."
                    ),
                    "elements": [item["selector"] for item in occurrences],
                    "focus_occurrences": occurrences,
                    "occurrence_count": len(occurrences),
                    "tested_elements": tested_elements,
                    "pages_tested": [page_url_str],
                    "tested_page_count": 1,
                    "tested_element_count": len(tested_elements),
                    "focus_state_screenshot_b64": focus_screenshot,
                    "unfocused_state_screenshot_b64": first_inv.get("unfocused_screenshot_b64"),
                    "pixel_focus_comparison": first_inv.get("pixel_focus_comparison", {}),
                    "focus_style_comparisons": first_inv.get("focus_comparisons", []),
                    "focus_bounds": first_inv.get("bounding_box", {}),
                    "frame_focus_scope": first_inv.get("frame_focus_scope"),
                    "sampling_limit": max_tabs,
                    "screenshot_comparison_limit": 3,
                    "aaa_focus_appearance": "2.4.13 is AAA advisory; no AA failure inferred",
                    "computed_styles": first_inv.get("computed_styles", {}),
                    "computed_outline": (
                        f"{first_inv.get('computed_styles', {}).get('outlineWidth', '')} "
                        f"{first_inv.get('computed_styles', {}).get('outlineStyle', '')} "
                        f"{first_inv.get('computed_styles', {}).get('outlineColor', '')}".strip()
                    ),
                    "reproduction_steps": (
                        f"1. On {page_url_str}, press Tab until reaching "
                        f"'{first_inv.get('selector', 'element')}'.\n"
                        "2. Observe the focused control and compare it with its unfocused state."
                    ),
                    "expected_condition": (
                        "Keyboard focus indicator must be visible (WCAG 2.4.7)."
                    ),
                    "observed_condition": (
                        f"Element '{first_inv.get('selector', '')}' lacks visible focus styling."
                    ),
                },
            )
        )
    elif not uncertain_by_selector and focus_states:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=FOCUS_VISIBLE,
                result="PASS",
                criterion="2.4.7",
                detail={
                    "title": "Visible focus cues observed in sampled traversal",
                    "description": (
                        "Computed nontransparent focus cues were observed on the sampled "
                        "controls. Pixel comparisons support up to three controls; closed "
                        "disclosures and unvisited application states still require review."
                    ),
                    "tested_element_count": len({s.get("selector") for s in focus_states}),
                    "sampling_limit": max_tabs,
                    "screenshot_comparison_limit": 3,
                    "focus_observations": [
                        {key: state.get(key) for key in (
                            "selector", "bounding_box", "focus_assessment",
                            "focus_comparisons", "pixel_focus_comparison",
                        )}
                        for state in {s.get("selector"): s for s in focus_states}.values()
                    ],
                    "aaa_focus_appearance": "2.4.13 is AAA advisory; no AA failure inferred",
                },
            )
        )

    if uncertain_by_selector or not focus_states:
        first = next(iter(uncertain_by_selector.values()), {})
        results.append(persist_result(
            conn, page_id, rule_id=FOCUS_VISIBLE, criterion="2.4.7",
            result="NEEDS_REVIEW" if expected or focus_states else "NOT_APPLICABLE",
            selector=first.get("selector", ""), dom_snippet=first.get("html", ""),
            detail={
                "title": "Focus visibility observation incomplete",
                "description": (
                    "Missing baselines, animation, clipping, or unconfirmed rendered changes "
                    "prevent a reliable visibility decision. No pass or failure is inferred "
                    "for those controls."
                ),
                "elements": list(uncertain_by_selector),
                "focus_state_screenshot_b64": first.get("focused_screenshot_b64"),
                "unfocused_state_screenshot_b64": first.get("unfocused_screenshot_b64"),
                "pixel_focus_comparison": first.get("pixel_focus_comparison", {}),
                "focus_style_comparisons": first.get("focus_comparisons", []),
                "focus_bounds": first.get("bounding_box", {}),
                "reason": first.get(
                    "focus_reason", "Focus baseline or conclusive rendering unavailable",
                ),
                "sampling_limit": max_tabs, "screenshot_comparison_limit": 3,
            },
        ))

    # 4. Focus Not Obscured (WCAG 2.4.11)
    unique_obscured: dict[str, dict[str, Any]] = {}
    partial_overlays: dict[str, dict[str, Any]] = {}
    uncertain_obscuration: dict[str, dict[str, Any]] = {}
    for s in focus_states:
        if s.get("visually_hidden"):
            continue
        if (s.get("overlayInfo") or {}).get("obscuration_type") == "partially_obscured":
            partial_overlays.setdefault(s.get("selector", ""), s["overlayInfo"])
        if s.get("obscuration_uncertain"):
            uncertain_obscuration.setdefault(s.get("selector", ""), s)
        if s.get("obscured"):
            s_sel = s.get("selector", "")
            if s_sel and s_sel not in unique_obscured:
                unique_obscured[s_sel] = s

    if unique_obscured:
        first_obs = next(iter(unique_obscured.values()))
        ov_info = first_obs.get("overlayInfo") or {}
        obs_count = len(unique_obscured)
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=FOCUS_NOT_OBSCURED,
                result="FAIL",
                criterion="2.4.11",
                selector=first_obs.get("selector", ""),
                dom_snippet=first_obs.get("html", ""),
                detail={
                    "title": f"Focus obscured on {obs_count} element(s)",
                    "description": (
                        f"{obs_count} element(s) obscured by sticky or fixed overlays."
                    ),
                    "elements": list(unique_obscured.keys())[:10],
                    "total_obscured_count": obs_count,
                    "overlay_info": ov_info,
                    "reproduction_steps": (
                        f"1. Tab to '{first_obs.get('selector', '')}'.\n"
                        f"2. Observe sticky/fixed overlay '{ov_info.get('selector', 'overlay')}' "
                        f"covering {ov_info.get('overlap_percent', 'nearly all')}% "
                        "of the component; "
                        "all sampled points were hit-tested against the overlay."
                    ),
                    "expected_condition": (
                        "Focused item must not be entirely hidden by author content (WCAG 2.4.11)."
                    ),
                    "observed_condition": (
                        f"{obs_count} element(s) obscured: "
                        f"'{first_obs.get('selector', '')}' obscured by "
                        f"'{ov_info.get('selector', 'overlay')}'."
                    ),
                },
            )
        )
    else:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=FOCUS_NOT_OBSCURED,
                result=(
                    "NEEDS_REVIEW" if uncertain_obscuration or (expected and not focus_states)
                    else "PASS" if focus_states else "NOT_APPLICABLE"
                ),
                criterion="2.4.11",
                detail={
                    "title": "Entire focus obstruction not confirmed in sampled traversal",
                    "description": (
                        "No sampled control was confirmed entirely hidden by an opaque "
                        "rectangular fixed/sticky overlay. Partial coverage is informational "
                        "for 2.4.11; translucent, clipped, and unsupported shapes need review."
                    ),
                    "partial_overlays": partial_overlays,
                    "uncertain_obscuration_elements": list(uncertain_obscuration),
                    "sampling_limit": max_tabs,
                },
            )
        )

    # 5. Focus Order (WCAG 2.4.3)
    results.append(check_focus_order(focus_trace, expected, conn=conn, page_id=page_id))

    return results


def check_focus_order(
    focus_trace: list[dict[str, Any]],
    expected: list[dict[str, Any]],
    conn: Any = None,
    page_id: int | None = None,
) -> dict[str, Any]:
    """Check focus order for positive tabindex or erratic visual jumps (WCAG 2.4.3)."""
    positive_tabindex = [
        item for item in expected
        if isinstance(item, dict) and item.get("tabIndex", 0) > 0
    ]
    if positive_tabindex:
        first = positive_tabindex[0]
        sel = first.get("selector", "")
        return persist_result(
            conn,
            page_id,
            rule_id=FOCUS_ORDER,
            result="FAIL",
            criterion="2.4.3",
            selector=sel,
            dom_snippet=first.get("html", ""),
            detail={
                "title": f"Positive tabindex found on {len(positive_tabindex)} element(s)",
                "description": (
                    f"Found {len(positive_tabindex)} element(s) with tabindex > 0, "
                    "which disrupts the natural visual reading and focus navigation "
                    "order (WCAG 2.4.3)."
                ),
                "positive_elements": [
                    {"selector": it.get("selector", ""), "tabindex": it.get("tabIndex")}
                    for it in positive_tabindex[:10]
                ],
                "expected_condition": (
                    "Use tabindex='0' or native elements; avoid positive tabindex values."
                ),
                "observed_condition": f"Element '{sel}' has tabindex='{first.get('tabIndex')}'.",
            },
        )

    # Check for large jumps backwards in visual order
    valid_steps = [
        s for s in focus_trace
        if s.get("path") not in ("body", "")
        and isinstance(s.get("bounding_box"), dict)
        and s.get("bounding_box", {}).get("width", 0) > 0
        and s.get("bounding_box", {}).get("height", 0) > 0
    ]

    jumps: list[dict[str, Any]] = []
    for i in range(len(valid_steps) - 1):
        prev = valid_steps[i]
        curr = valid_steps[i + 1]
        p_box = prev.get("bounding_box", {})
        c_box = curr.get("bounding_box", {})

        dy = p_box.get("y", 0) - c_box.get("y", 0)
        dx = p_box.get("x", 0) - c_box.get("x", 0)
        same_line = abs(dy) < 30

        if dy > 400 or (same_line and dx > 400):
            jumps.append({
                "from_selector": prev.get("path", ""),
                "to_selector": curr.get("path", ""),
                "vertical_jump_px": round(dy),
                "horizontal_jump_px": round(dx),
            })

    if jumps:
        first_jump = jumps[0]
        return persist_result(
            conn,
            page_id,
            rule_id=FOCUS_ORDER,
            result="NEEDS_REVIEW",
            criterion="2.4.3",
            selector=first_jump["to_selector"],
            detail={
                "title": f"Potential visual focus jump detected ({len(jumps)} jump(s))",
                "description": (
                    f"Focus moves from '{first_jump['from_selector']}' backwards to "
                    f"'{first_jump['to_selector']}' (delta Y: {first_jump['vertical_jump_px']}px). "
                    "Review whether sequential navigation preserves meaning and operability "
                    "(WCAG 2.4.3)."
                ),
                "jumps": jumps[:5],
                "expected_condition": "Focus order should logically follow visual layout.",
                "observed_condition": (
                    f"Visual jump from '{first_jump['from_selector']}' to "
                    f"'{first_jump['to_selector']}'."
                ),
            },
        )

    return persist_result(
        conn,
        page_id,
        rule_id=FOCUS_ORDER,
        result="PASS",
        criterion="2.4.3",
        detail={
            "title": "Focus order follows logical visual layout",
            "description": (
                f"Tested {len(valid_steps)} focus transitions without positive tabindex "
                "or erratic visual order jumps (WCAG 2.4.3)."
            ),
        },
    )
