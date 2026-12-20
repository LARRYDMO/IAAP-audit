"""Shared DOM name inspection, confirmed against Chromium's accessibility tree.

The DOM fallback is intentionally identified as such. It covers common HTML/ARIA
name sources, but does not claim to implement every platform mapping or CSS
generated-content rule in the Accessible Name specification.
"""

import contextlib
import json
from typing import Any

_NAME_HELPERS = r"""
const a11yFlat = value => String(value || '').replace(/\s+/g, ' ').trim();
const a11yHidden = el => {
  for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
    const style = getComputedStyle(node);
    if (node.hidden || node.getAttribute('aria-hidden') === 'true' ||
        style.display === 'none' || style.visibility === 'hidden' ||
        style.visibility === 'collapse') return true;
  }
  return false;
};
const a11yVisuallyExposed = el => {
  // aria-hidden affects the accessible name, not whether label text is visible.
  const ownStyle = getComputedStyle(el);
  if (['hidden', 'collapse'].includes(ownStyle.visibility) ||
      /rgba\([^)]*,\s*0\)$/.test(ownStyle.color) ||
      /\/\s*0%?\s*\)$/.test(ownStyle.color)) return false;
  for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
    const style = getComputedStyle(node);
    if (node.hidden || style.display === 'none' || parseFloat(style.opacity || '1') === 0)
      return false;
    const rect = node.getBoundingClientRect();
    const inset = /^inset\(([^)]+)\)/.exec(style.clipPath);
    if (inset) {
      const values = inset[1].split(/\s+round\s+/)[0].trim().split(/\s+/);
      if (values.length <= 4 && values.every(value => /^-?[\d.]+(?:px|%)?$/.test(value))) {
        const sides = [values[0], values[1] || values[0], values[2] || values[0],
          values[3] || values[1] || values[0]];
        const pixels = sides.map((value, i) => parseFloat(value) *
          (value.endsWith('%') ? (i % 2 ? rect.width : rect.height) / 100 : 1));
        if (pixels[0] + pixels[2] >= rect.height ||
            pixels[1] + pixels[3] >= rect.width) return false;
      }
    }
    const clip = /^rect\(([^)]+)\)/.exec(style.clip);
    if (clip) {
      const edges = clip[1].split(/[,\s]+/).filter(Boolean).map(parseFloat);
      if (edges.length === 4 && edges.every(Number.isFinite) &&
          (edges[2] <= edges[0] || edges[1] <= edges[3])) return false;
    }
    if ((style.position === 'absolute' || style.position === 'fixed') &&
        (rect.right < 0 || rect.bottom < 0)) return false;
  }
  return true;
};
const a11yRenderedText = el => {
  const parts = [];
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const text = walker.currentNode;
    const parent = text.parentElement;
    if (!parent || !a11yFlat(text.textContent) || !a11yVisuallyExposed(parent) ||
        parent.closest('script, style, template, title')) continue;
    const valueControl = parent.closest(
      'input, select, textarea, [role="combobox"], [role="listbox"]');
    if (valueControl && (valueControl === el || el.contains(valueControl))) continue;
    const range = document.createRange();
    range.selectNodeContents(text);
    if (![...range.getClientRects()].some(rect => rect.width > 0 && rect.height > 0)) continue;
    parts.push(text.textContent);
  }
  return a11yFlat(parts.join(' '));
};
// Each synchronous collector owns its index. Subsequent calls inspect the
// document again so navigation and edits cannot reuse an earlier mapping.
let a11yIndexCounts, a11yNextIndex = 0;
const a11ySelector = el => {
  if (!a11yIndexCounts) {
    a11yIndexCounts = new Map();
    for (const node of document.querySelectorAll('[data-a11y-name-index]')) {
      const key = node.getAttribute('data-a11y-name-index');
      a11yIndexCounts.set(key, (a11yIndexCounts.get(key) || 0) + 1);
    }
  }
  const current = el.getAttribute('data-a11y-name-index');
  if (!/^\d+$/.test(current || '') || a11yIndexCounts.get(current) !== 1) {
    while (a11yIndexCounts.has(String(a11yNextIndex))) a11yNextIndex++;
    const key = String(a11yNextIndex++);
    el.setAttribute('data-a11y-name-index', key);
    a11yIndexCounts.set(key, 1);
    if (a11yIndexCounts.has(current)) {
      a11yIndexCounts.set(current, a11yIndexCounts.get(current) - 1);
    }
  }
  if (el.id && document.querySelectorAll('#' + CSS.escape(el.id)).length === 1)
    return '#' + CSS.escape(el.id);
  return '[data-a11y-name-index="' + el.getAttribute('data-a11y-name-index') + '"]';
};
const a11yPaintedUnderline = style => {
  const color = style.textDecorationColor || style.color || '';
  const transparent = color === 'transparent' ||
    /rgba\([^)]*,\s*0(?:\.0+)?\)$/.test(color) ||
    /\/\s*0(?:\.0+)?%?\s*\)$/.test(color);
  return (style.textDecorationLine || '').includes('underline') &&
    !transparent && parseFloat(style.textDecorationThickness) !== 0;
};
const a11yInlineDecorationPath = (from, source) => {
  for (let node = from; node && node !== source; node = node.parentElement) {
    const style = getComputedStyle(node);
    if (!['inline', 'contents'].includes(style.display) ||
        ['absolute', 'fixed'].includes(style.position) || style.cssFloat !== 'none') return false;
  }
  return true;
};
const a11yLinkCue = el => {
  const parentStyle = getComputedStyle(el.parentElement || el);
  const ancestorUnderlines = [];
  // Text decoration propagates through inline descendants without appearing in
  // their computed text-decoration. A link-only <u>/<span> can therefore paint
  // the link's underline even when getComputedStyle(link) says "none".
  // Shared text-block decoration does not distinguish the link from its prose.
  for (let owner = el.parentElement; owner; owner = owner.parentElement) {
    const style = getComputedStyle(owner);
    if (style.display !== 'inline' || !a11yInlineDecorationPath(el, owner)) break;
    const outside = document.createTreeWalker(owner, NodeFilter.SHOW_TEXT);
    let shared = false;
    while (outside.nextNode()) {
      const text = outside.currentNode;
      if (!el.contains(text) && a11yFlat(text.textContent) &&
          a11yVisuallyExposed(text.parentElement)) {
        const range = document.createRange();
        range.selectNodeContents(text);
        if ([...range.getClientRects()].some(rect => rect.width > 0 && rect.height > 0)) {
          shared = true;
          break;
        }
      }
    }
    if (shared) break;
    if (a11yPaintedUnderline(style)) ancestorUnderlines.push(owner);
  }
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  const colors = new Set();
  let count = 0, cued = 0;
  while (walker.nextNode()) {
    const text = walker.currentNode;
    if (!a11yFlat(text.textContent) || a11yHidden(text.parentElement) ||
        !a11yVisuallyExposed(text.parentElement)) continue;
    count++;
    colors.add(getComputedStyle(text.parentElement).color);
    let hasCue = ancestorUnderlines.some(owner =>
      a11yInlineDecorationPath(text.parentElement, owner));
    for (let node = text.parentElement; node; node = node.parentElement) {
      const style = getComputedStyle(node);
      hasCue ||= (a11yPaintedUnderline(style) &&
        a11yInlineDecorationPath(text.parentElement, node)) ||
        (parseFloat(style.borderBottomWidth) > 0 &&
         !['none', 'hidden'].includes(style.borderBottomStyle)) ||
        (parseFloat(style.outlineWidth) > 0 && style.outlineStyle !== 'none') ||
        style.fontWeight !== parentStyle.fontWeight || style.fontStyle !== parentStyle.fontStyle;
      if (node === el) break;
    }
    if (hasCue) cued++;
  }
  return {hasRenderedCue: count > 0 && cued === count,
    hasPartialRenderedCue: cued > 0 && cued < count,
    renderedTextNodes: count, renderedColors: [...colors]};
};
const a11yName = el => {
  a11ySelector(el);
  const problems = [];
  const content = (node, seen, referenced = false) => {
    if (node.nodeType === Node.TEXT_NODE) return node.textContent || '';
    if (node.nodeType !== Node.ELEMENT_NODE ||
        ['SCRIPT', 'STYLE', 'TEMPLATE'].includes(node.tagName)) return '';
    if (!referenced && a11yHidden(node)) return '';
    if (['IMG', 'SVG'].includes(node.tagName.toUpperCase()) ||
        node.hasAttribute('aria-label') || node.hasAttribute('aria-labelledby'))
      return compute(node, seen, referenced, true).name;
    if (['INPUT', 'SELECT', 'TEXTAREA'].includes(node.tagName)) return '';
    return [...node.childNodes].map(child => content(child, seen, referenced)).join(' ');
  };
  const compute = (node, ancestors, referenced = false, forceContent = false) => {
    if (ancestors.has(node)) {
      problems.push('cyclic_name_reference');
      return {name: '', method: 'cycle'};
    }
    const seen = new Set(ancestors); seen.add(node);
    const rawRefs = node.getAttribute('aria-labelledby');
    if (rawRefs !== null) {
      const ids = a11yFlat(rawRefs).split(' ').filter(Boolean);
      if (!ids.length) problems.push('empty_aria_labelledby');
      const uniqueIds = [...new Set(ids)];
      if (uniqueIds.length !== ids.length) problems.push('duplicate_name_reference');
      const targets = uniqueIds.map(id => {
        const matches = document.querySelectorAll('#' + CSS.escape(id));
        if (matches.length > 1) problems.push('duplicate_reference_id:' + id);
        if (!matches.length) problems.push('invalid_name_reference:' + id);
        return matches[0];
      }).filter(Boolean);
      if (targets.some(target => target === node)) problems.push('self_name_reference');
      // An entirely invalid IDREF list permits the next name source. A valid
      // reference with empty text remains empty, as the browser may expose it.
      if (targets.length && !referenced) return {
        name: a11yFlat(targets.map(target =>
          compute(target, seen, true, true).name).join(' ')), method: 'aria-labelledby'
      };
    }
    const aria = a11yFlat(node.getAttribute('aria-label'));
    if (aria) return {name: aria, method: 'aria-label'};
    if (node.labels && node.labels.length) {
      const labels = [...node.labels].map(label =>
        a11yFlat([...label.childNodes].map(child => content(child, seen, true)).join(' ')));
      if (labels.some(Boolean)) return {name: a11yFlat(labels.join(' ')), method: 'label'};
    }
    const tag = node.tagName.toLowerCase();
    if (tag === 'img' || (tag === 'input' && node.type === 'image')) {
      if (node.hasAttribute('alt')) return {
        name: a11yFlat(node.getAttribute('alt')), method: 'alt'};
    }
    if (tag === 'input' && ['button', 'submit', 'reset'].includes(node.type)) {
      const value = a11yFlat(node.value);
      if (value) return {name: value, method: 'value'};
      if (node.type === 'submit') return {name: 'Submit', method: 'native-default'};
      if (node.type === 'reset') return {name: 'Reset', method: 'native-default'};
    }
    if (tag === 'svg') {
      const title = [...node.children].find(child => child.tagName.toLowerCase() === 'title');
      if (title) return {name: a11yFlat(title.textContent), method: 'svg-title'};
    }
    const role = node.getAttribute('role') || '';
    if (forceContent || ['button', 'a', 'label', 'summary', 'option'].includes(tag) ||
        ['button', 'link', 'checkbox', 'radio', 'menuitem', 'tab'].includes(role)) {
      const text = a11yFlat([...node.childNodes]
        .map(child => content(child, seen, referenced)).join(' '));
      if (text) return {name: text, method: 'contents'};
    }
    const title = a11yFlat(node.getAttribute('title'));
    if (title) return {name: title, method: 'title'};
    if (['input', 'textarea'].includes(tag)) {
      const placeholder = a11yFlat(node.getAttribute('placeholder'));
      if (placeholder) return {name: placeholder, method: 'placeholder'};
    }
    return {name: '', method: 'none'};
  };
  const computed = compute(el, new Set());
  const labels = el.labels ? [...el.labels] : [];
  const visibleLabels = labels.map(a11yRenderedText).filter(Boolean);
  const rawRefs = a11yFlat(el.getAttribute('aria-labelledby'));
  const visibleRefs = rawRefs.split(' ').filter(Boolean).map(id => document.getElementById(id))
    .filter(Boolean).map(a11yRenderedText).filter(Boolean);
  const valueControl = el.matches(
    'select, textarea, input:not([type="button"]):not([type="submit"]):not([type="reset"]), ' +
    '[role="combobox"], [role="listbox"]');
  const legend = el.closest('fieldset')?.querySelector(':scope > legend');
  return {...computed, source: 'dom_fallback', problems: [...new Set(problems)],
    nodeKey: el.getAttribute('data-a11y-name-index'), hidden: a11yHidden(el),
    visibleText: valueControl ? '' : (a11yRenderedText(el) ||
      (el.tagName === 'INPUT' && ['button', 'submit', 'reset'].includes(el.type)
        ? a11yFlat(el.value) : '')),
    visibleLabel: a11yFlat([...visibleLabels, ...visibleRefs].join(' ')),
    visibleInstructions: legend ? a11yRenderedText(legend) : '',
    nativeValueControl: valueControl,
    fallbackLimitations: 'DOM approximation; browser AX confirmation unavailable'};
};
"""


def _target_ax_nodes(session: Any, keys: set[str]) -> dict[str, dict[str, Any]]:
    """Read live AX nodes for a single target and its optional interactive parent."""
    document_id = session.send("DOM.getDocument", {"depth": 0})["root"]["nodeId"]
    matches = {}
    for key in keys:
        if not key.isascii() or not key.isdigit():
            continue
        node_ids = session.send("DOM.querySelectorAll", {
            "nodeId": document_id, "selector": f'[data-a11y-name-index="{key}"]',
        })["nodeIds"]
        if len(node_ids) != 1:
            # A duplicate or replaced marker no longer identifies this target.
            continue
        node_id = node_ids[0]
        tree = session.send("Accessibility.getPartialAXTree", {
            "nodeId": node_id, "fetchRelatives": False,
        })
        node = session.send("DOM.describeNode", {"nodeId": node_id, "depth": 0})["node"]
        attrs = node.get("attributes", [])
        if dict(zip(attrs[::2], attrs[1::2], strict=True)).get("data-a11y-name-index") != key:
            continue
        for candidate in tree["nodes"]:
            if candidate.get("backendDOMNodeId") == node["backendNodeId"]:
                matches[key] = candidate
                break
    return matches


def _browser_ax_nodes(session: Any, keys: set[str]) -> dict[str, dict[str, Any]]:
    """Avoid transferring both full trees for every individual evidence packet."""
    if len(keys) <= 2:
        # Engines lacking partial-tree support can still supply the complete tree.
        with contextlib.suppress(Exception):
            return _target_ax_nodes(session, keys)
    document = session.send("DOM.getDocument", {"depth": -1, "pierce": True})
    tree = session.send("Accessibility.getFullAXTree")
    backend_keys: dict[int, str] = {}

    def visit(node: Any) -> None:
        if not isinstance(node, dict):
            return
        attributes = node.get("attributes", [])
        attrs = dict(zip(attributes[::2], attributes[1::2], strict=False))
        key = attrs.get("data-a11y-name-index")
        backend_id = node.get("backendNodeId")
        if key in keys and isinstance(backend_id, int):
            backend_keys[backend_id] = key
        for child in node.get("children", []) + node.get("shadowRoots", []):
            visit(child)

    visit(document.get("root"))
    return {
        backend_keys[node["backendDOMNodeId"]]: node
        for node in tree.get("nodes", [])
        if node.get("backendDOMNodeId") in backend_keys
    }


def evaluate_with_names(page: Any, expression: str) -> Any:
    """Evaluate a collector using shared helpers and attach browser AX names.

    Collectors expose ``nameInfo`` and optionally ``parentNameInfo``. Chromium
    confirmation is optional so non-Chromium browsers and offline unit mocks can
    still provide explicitly identified DOM evidence.
    """
    expression = expression.replace("() => {", "() => {\n" + _NAME_HELPERS, 1)
    result = page.evaluate(expression)
    infos: dict[str, list[dict[str, Any]]] = {}

    def collect(value: Any) -> None:
        if isinstance(value, dict):
            if value.get("source") == "dom_fallback" and isinstance(value.get("nodeKey"), str):
                infos.setdefault(value["nodeKey"], []).append(value)
            for child in value.values():
                collect(child)
        elif isinstance(value, list):
            for child in value:
                collect(child)

    collect(result)
    if not infos:
        return result
    session = None
    try:
        session = page.context.new_cdp_session(page)
        for key, node in _browser_ax_nodes(session, set(infos)).items():
            ignored = bool(node.get("ignored"))
            name = node.get("name", {}).get("value")
            for info in infos[key]:
                info["browserIgnored"] = ignored
                if not ignored and isinstance(name, str):
                    info.update(dom_name=info["name"], name=name, source="browser_ax")
                    info.pop("fallbackLimitations", None)
    except Exception:
        # Unsupported engines, detached pages, or failed CDP inspection retain
        # the DOM evidence and its explicit limitations instead of inventing a name.
        pass
    finally:
        if session is not None:
            with contextlib.suppress(Exception):
                session.detach()

    def update(value: Any) -> None:
        if isinstance(value, dict):
            if isinstance(value.get("nameInfo"), dict):
                value["accessibleName"] = value["nameInfo"]["name"]
            if isinstance(value.get("parentNameInfo"), dict):
                value["parentAccessibleName"] = value["parentNameInfo"]["name"]
            for child in value.values():
                update(child)
        elif isinstance(value, list):
            for child in value:
                update(child)

    update(result)
    return result


def name_evidence(item: dict[str, Any]) -> dict[str, Any]:
    """Return stable, reportable name evidence without asserting full conformance."""
    info = item.get("nameInfo", {})
    return {
        "accessible_name": item.get("accessibleName", info.get("name", "")),
        "accessible_name_source": info.get("source", "legacy_dom_heuristic"),
        "accessible_name_method": info.get("method", "unknown"),
        "name_diagnostics": info.get("problems", []),
        "visible_text": info.get("visibleText", ""),
        "visible_label": info.get("visibleLabel", ""),
        "visible_instructions": info.get("visibleInstructions", ""),
        **({"name_fallback_limitations": info["fallbackLimitations"]}
           if info.get("fallbackLimitations") else {}),
    }


def inspect_link_interaction_cues(page: Any, selector: str) -> dict[str, Any]:
    """Inspect rendered hover/focus CSS without clicking or running site handlers.

    Chromium pseudo-state forcing avoids changing the real keyboard focus or
    dispatching page focus/mouse handlers. Failure leaves the interaction check
    explicitly incomplete rather than assuming the cue is present or absent.
    """
    session = None
    node_id = None
    try:
        session = page.context.new_cdp_session(page)
        document = session.send("DOM.getDocument")
        node_id = session.send("DOM.querySelector", {
            "nodeId": document["root"]["nodeId"], "selector": selector,
        })["nodeId"]
        if not node_id:
            return {"interactionCheckComplete": False, "interactionReason": "Selector not found"}
        session.send("CSS.enable")
        observed: dict[str, Any] = {"interactionCheckComplete": True}
        for state in ("hover", "focus"):
            pseudo = [state, "focus-visible"] if state == "focus" else [state]
            session.send("CSS.forcePseudoState", {"nodeId": node_id, "forcedPseudoClasses": pseudo})
            expression = "() => {\n" + _NAME_HELPERS + (
                "\nconst el = document.querySelector(" + json.dumps(selector)
                + "); return el ? a11yLinkCue(el) : null; }"
            )
            cue = page.evaluate(expression)
            if not isinstance(cue, dict):
                raise ValueError("Rendered interaction evidence unavailable")
            observed[state + "HasNonColorCue"] = bool(cue.get("hasRenderedCue"))
        return observed
    except Exception as exc:
        return {"interactionCheckComplete": False, "interactionReason": str(exc)}
    finally:
        if session is not None:
            try:
                if node_id:
                    session.send("CSS.forcePseudoState", {
                        "nodeId": node_id, "forcedPseudoClasses": [],
                    })
                session.detach()
            except Exception:
                pass
