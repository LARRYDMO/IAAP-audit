"""Shared rendered visibility and non-mutating target identity helpers."""

VISUAL_HELPERS_JS = r"""
function isVisuallyHidden(el) {
  if (!el || !el.isConnected) return true;
  const rect = el.getBoundingClientRect();
  if (!rect.width || !rect.height || (rect.width <= 1 && rect.height <= 1)) return true;
  if (rect.right + scrollX < -1000 || rect.bottom + scrollY < -1000) return true;
  if (parseFloat(getComputedStyle(el).fontSize) === 0 &&
      !el.matches('img,video,canvas,picture,input,button,select,textarea') &&
      !el.querySelector('img,svg,video,canvas')) return true;
  for (let node = el; node; node = node.parentElement) {
    const s = getComputedStyle(node);
    if (node.getAttribute('aria-hidden') === 'true' || node.hidden ||
        s.display === 'none' || ['hidden','collapse'].includes(s.visibility) ||
        parseFloat(s.opacity) === 0 || s.contentVisibility === 'hidden') return true;
    const clip = s.clip.replaceAll(',', ' ').replace(/\s+/g, '');
    if (/^rect\(0(?:px)?0(?:px)?0(?:px)?0(?:px)?\)$/.test(clip) ||
        /inset\(\s*50%/.test(s.clipPath)) return true;
  }
  return false;
}
function cleanObservedHTML(el) {
  const copy = el.cloneNode(true);
  for (const node of [copy, ...copy.querySelectorAll('*')]) {
    for (const attr of [...node.attributes]) {
      if (attr.name.startsWith('data-a11y-')) node.removeAttribute(attr.name);
    }
  }
  return copy.outerHTML;
}
function stableTargetSelector(el) {
  const unique = sel => {
    try { return document.querySelectorAll(sel).length === 1 &&
      document.querySelector(sel) === el; } catch (_) { return false; }
  };
  const stableClasses = node => [...node.classList].filter(c =>
    !/^(svelte-|css-|sc-|jsx-|ng-|a11y-)/.test(c) &&
    !/[:\[\]#/%]/.test(c) && !/^(flex|grid|block|hidden|absolute|relative|fixed)$/.test(c));
  const tag = el.localName;
  if (el.id && !/^(__a11y|a11y-)/.test(el.id)) {
    const sel = '#' + CSS.escape(el.id);
    if (unique(sel)) return {selector: sel, match_count: 1};
  }
  const classes = stableClasses(el);
  for (let count = 1; count <= classes.length; count++) {
    const sel = tag + classes.slice(0, count).map(c => '.' + CSS.escape(c)).join('');
    if (unique(sel)) return {selector: sel, match_count: 1};
  }
  for (const attr of [...el.attributes]) {
    if (!attr.name.startsWith('data-') || attr.name.startsWith('data-a11y-') ||
        !attr.value || attr.value.length > 120) continue;
    const sel = tag + '[' + CSS.escape(attr.name) + '=' + JSON.stringify(attr.value) + ']';
    if (unique(sel)) return {selector: sel, match_count: 1};
  }
  const path = [];
  for (let node = el; node && node.nodeType === 1; node = node.parentElement) {
    if (node !== el && node.id) {
      const idSel = '#' + CSS.escape(node.id);
      if (document.querySelectorAll(idSel).length === 1) {
        path.unshift(idSel);
        break;
      }
    }
    let part = node.localName;
    const siblings = node.parentElement ? [...node.parentElement.children]
      .filter(sibling => sibling.localName === node.localName) : [];
    if (siblings.length > 1) part += ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')';
    path.unshift(part);
    if (node !== el && node.matches('main,header,footer,nav,aside,[role=main]') &&
        document.querySelectorAll(path.join(' > ')).length === 1) break;
  }
  const selector = path.join(' > ');
  return {selector, match_count: unique(selector) ? 1 : 0};
}

function sampleTargetClientRects(el) {
  const hit = {sampled:0, blocked:0, outside_viewport:0, geometry:'client_rects',
    client_rect_count:0, samples_per_rect:9, blockers:[], limitation:''};
  const rects = [...el.getClientRects()];
  hit.client_rect_count = rects.length;
  if (!rects.length || rects.length > 64) {
    hit.limitation = 'Target must have between 1 and 64 rendered client rectangles.';
    return hit;
  }
  for (const rect of rects) {
    if (![rect.left,rect.top,rect.right,rect.bottom,rect.width,rect.height]
        .every(Number.isFinite) || rect.width <= 0 || rect.height <= 0) {
      hit.limitation = 'Target client rectangle geometry is invalid or empty.';
      return hit;
    }
    if (rect.left < -1 || rect.top < -1 || rect.right > innerWidth + 1 ||
        rect.bottom > innerHeight + 1) {
      hit.limitation = 'Target client rectangles are clipped or outside the viewport.';
      return hit;
    }
  }
  const blockers = new Set();
  for (const rect of rects) {
    for (const fx of [.2,.5,.8]) for (const fy of [.2,.5,.8]) {
      const x = rect.left + rect.width*fx, y = rect.top + rect.height*fy;
      hit.sampled++;
      if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) {
        hit.outside_viewport++; continue;
      }
      const top = document.elementFromPoint(x,y);
      if (!top || !(top === el || el.contains(top))) {
        hit.blocked++;
        if (top) blockers.add(top.tagName.toLowerCase());
      }
    }
  }
  hit.blockers = [...blockers];
  return hit;
}
"""
