"""Stable, element-scoped CSS selector generation avoiding generic tags and utility classes."""

from __future__ import annotations

import re
from typing import Any

BARE_TAGS = frozenset(
    {"label", "button", "a", "input", "select", "textarea", "body", "html", "div", "span", "p"}
)
COMMON_UTILITY_CLASSES = frozenset(
    {
        "underline",
        "btn",
        "flex",
        "inline-flex",
        "grid",
        "block",
        "inline-block",
        "hidden",
        "visible",
        "active",
        "disabled",
        "text-sm",
        "text-xs",
        "text-lg",
        "text-xl",
        "text-base",
        "row",
        "col",
        "container",
        "absolute",
        "relative",
        "fixed",
        "sticky",
    }
)

TAILWIND_PREFIX_PATTERN = re.compile(
    r"^(?:(?:sm|md|lg|xl|2xl|hover|focus|active|disabled|group-hover|focus-visible):)?"
    r"(?:-?(?:top|bottom|left|right|translate|inset|z|w|h|p|px|py|pt|pb|pl|pr|m|mx|my|mt|mb|ml|mr|"
    r"bg|text|border|rounded|shadow|opacity|cursor|gap|space|items|justify|content|overflow|transition|duration)-|"
    r"(?:flex|grid|hidden|block|inline|relative|absolute|fixed|sticky)$)"
)


def css_escape(s: str) -> str:
    """Escape a CSS identifier according to W3C CSSOM specification."""
    if not s:
        return ""
    res: list[str] = []
    length = len(s)
    for idx, ch in enumerate(s):
        code = ord(ch)
        if code == 0:
            res.append("\uFFFD")
        elif (
            (0x0001 <= code <= 0x001F)
            or code == 0x007F
            or (idx == 0 and 0x0030 <= code <= 0x0039)
            or (idx == 1 and 0x0030 <= code <= 0x0039 and s[0] == "-")
        ):
            res.append(f"\\{code:x} ")
        elif idx == 0 and length == 1 and ch == "-":
            res.append("\\-")
        elif (
            code >= 0x0080
            or ch in "-_"
            or ("0" <= ch <= "9")
            or ("a" <= ch <= "z")
            or ("A" <= ch <= "Z")
        ):
            res.append(ch)
        else:
            res.append(f"\\{ch}")
    return "".join(res)


def is_utility_class(class_name: str) -> bool:
    """Check if class is a utility or Tailwind class."""
    clean = class_name.strip()
    if not clean:
        return True
    if clean.lower() in COMMON_UTILITY_CLASSES:
        return True
    if any(char in clean for char in ("/", "[", "]", "#", ":", "%")):
        return True
    return bool(TAILWIND_PREFIX_PATTERN.match(clean))


def generate_most_specific_selector(
    dom_snippet: str = "",
    selector_hint: str = "",
    page: Any | None = None,
) -> tuple[str, int]:
    """Generate the most specific stable selector.

    Order: id > data-testid > stable attribute > class combo > nth path.
    Never emits unescaped Tailwind utility class chains.
    Returns:
        (scoped_selector, match_count)
    """
    clean_hint = (selector_hint or "").strip()
    snippet = (dom_snippet or "").strip()

    # If page is available, inspect live element if target exists
    if page is not None and clean_hint:
        try:
            js_script = """(target) => {
                let el = null;
                try { el = document.querySelector(target); } catch(e) {}
                if (!el) return null;

                const tag = el.tagName.toLowerCase();

                // 1. ID
                if (el.id) {
                    const idSel = '#' + CSS.escape(el.id);
                    try {
                        const count = document.querySelectorAll(idSel).length;
                        if (count === 1) return { sel: idSel, count: 1 };
                    } catch(e) {}
                }

                // 2. data-testid
                for (const attr of ['data-testid', 'data-test-id']) {
                    const val = el.getAttribute(attr);
                    if (val) {
                        const testSel = `${tag}[${attr}="${CSS.escape(val)}"]`;
                        try {
                            const count = document.querySelectorAll(testSel).length;
                            return { sel: testSel, count: count };
                        } catch(e) {}
                    }
                }

                // 3. Stable attribute (name, type, role, href)
                for (const attr of ['name', 'type', 'role', 'aria-label', 'placeholder']) {
                    const val = el.getAttribute(attr);
                    if (val && val.length < 50) {
                        const attrSel = `${tag}[${attr}="${CSS.escape(val)}"]`;
                        try {
                            const count = document.querySelectorAll(attrSel).length;
                            if (count === 1) return { sel: attrSel, count: 1 };
                        } catch(e) {}
                    }
                }

                // 4. Semantic classes (filter out utility & framework classes)
                const isUtil = (c) => {
                    const low = c.toLowerCase();
                    if (['flex','grid','hidden','block','relative','absolute',
                         'fixed','sticky','underline','btn'].includes(low)) return true;
                    if (c.includes('/') || c.includes('[') || c.includes(']') ||
                        c.includes('#') || c.includes(':')) return true;
                    const isPref = (
                        /^-?(top|bottom|left|right|translate|inset|z|w|h|p|m|bg|text|border|rounded|cursor)-/
                    );
                    if (isPref.test(c)) return true;
                    return false;
                };
                const classes = Array.from(el.classList || []).filter(
                    c => !c.startsWith('svelte-') && !c.startsWith('ng-') && !isUtil(c)
                );
                if (classes.length > 0) {
                    const classSel = tag + '.' + classes.map(c => CSS.escape(c)).join('.');
                    try {
                        const count = document.querySelectorAll(classSel).length;
                        if (count === 1) return { sel: classSel, count: 1 };
                    } catch(e) {}
                }

                // 5. Hierarchical path / nth-of-type
                let path = [];
                let curr = el;
                const docEl = document.documentElement;
                while (curr && curr.nodeType === Node.ELEMENT_NODE && curr !== docEl) {
                    let part = curr.tagName.toLowerCase();
                    if (curr.id) {
                        const idCand = '#' + CSS.escape(curr.id);
                        try {
                            if (document.querySelectorAll(idCand).length === 1) {
                                path.unshift(idCand);
                                break;
                            }
                        } catch(e) {}
                    }
                    const cList = Array.from(curr.classList || []).filter(
                        c => !c.startsWith('svelte-') && !c.startsWith('ng-') && !isUtil(c)
                    );
                    if (cList.length > 0) {
                        part += '.' + cList.map(c => CSS.escape(c)).join('.');
                    }
                    const parent = curr.parentElement;
                    if (parent) {
                        const siblings = Array.from(parent.children).filter(
                            child => child.tagName.toLowerCase() === curr.tagName.toLowerCase()
                        );
                        if (siblings.length > 1) {
                            const idx = siblings.indexOf(curr) + 1;
                            part += `:nth-of-type(${idx})`;
                        }
                    }
                    path.unshift(part);
                    const candidate = path.join(' > ');
                    try {
                        const count = document.querySelectorAll(candidate).length;
                        if (count === 1) return { sel: candidate, count: 1 };
                    } catch(e) {}
                    curr = curr.parentElement;
                }
                const fullPath = path.join(' > ');
                const matchCount = document.querySelectorAll(fullPath).length;
                return { sel: fullPath, count: matchCount };
            }"""
            res = page.evaluate(js_script, clean_hint)
            if res and isinstance(res, dict) and res.get("sel"):
                return res["sel"], int(res.get("count", 1))
        except Exception:
            pass

    # Static DOM snippet analysis
    root_tag_match = re.match(r"^<([a-zA-Z0-9_-]+)([^>]*)>", snippet)
    tag = root_tag_match.group(1).lower() if root_tag_match else ""
    root_attrs = root_tag_match.group(2) if root_tag_match else snippet

    # 1. ID on root element
    id_match = re.search(r'\bid=["\']([^"\']+)["\']', root_attrs)
    if id_match:
        return f"#{css_escape(id_match.group(1))}", 1

    # 2. data-testid on root element
    test_id_match = re.search(r'\b(data-testid|data-test-id)=["\']([^"\']+)["\']', root_attrs)
    if test_id_match:
        prefix = tag if tag else ""
        attr_name = test_id_match.group(1)
        val = css_escape(test_id_match.group(2))
        return f'{prefix}[{attr_name}="{val}"]', 1

    # 3. Semantic class combination on root element (excluding utility classes)
    class_match = re.search(r'\bclass=["\']([^"\']+)["\']', root_attrs)
    if class_match:
        classes = [
            c
            for c in class_match.group(1).split()
            if not c.startswith("svelte-") and not c.startswith("ng-")
        ]
        semantic = [c for c in classes if not is_utility_class(c)]
        if semantic:
            prefix = tag if tag else "element"
            class_str = "." + ".".join(css_escape(c) for c in semantic)
            candidate = f"{prefix}{class_str}"
            if candidate not in BARE_TAGS:
                return candidate, 1

    # 4. Stable attribute on root element (href, name, aria-label, placeholder)
    if tag == "a":
        href_match = re.search(r'\bhref=["\']([^"\']+)["\']', root_attrs)
        if href_match and not href_match.group(1).startswith("#"):
            return f'a[href="{href_match.group(1)}"]', 1

    for attr in ("name", "aria-label", "placeholder"):
        attr_match = re.search(rf'\b{attr}=["\']([^"\']+)["\']', root_attrs)
        if attr_match and len(attr_match.group(1)) < 50:
            prefix = tag if tag else ""
            return f'{prefix}[{attr}="{css_escape(attr_match.group(1))}"]', 1

    if tag == "input":
        type_match = re.search(r'\btype=["\']([^"\']+)["\']', root_attrs)
        if type_match:
            return f'input[type="{css_escape(type_match.group(1))}"]', 1

    # 5. ID anywhere in snippet
    id_match_any = re.search(r'\bid=["\']([^"\']+)["\']', snippet)
    if id_match_any:
        return f"#{css_escape(id_match_any.group(1))}", 1

    # 6. Fallback to clean_hint if valid CSS and not bare tag/utility class
    if clean_hint and clean_hint.lower() not in BARE_TAGS:
        # Check if clean_hint contains unescaped special characters
        patterns = (
            r'\[[a-zA-Z0-9_-]+="[^"]*"\]',
            r"#[a-zA-Z0-9_-]+",
            r":nth-of-type\(\d+\)",
        )
        has_unescaped = any(ch in clean_hint for ch in ("/", "[", "]", "#", ":")) and not any(
            re.search(p, clean_hint) for p in patterns
        )
        if not has_unescaped and not is_utility_class(clean_hint.lstrip(".")):
            match_count = 1
            if page is not None:
                try:
                    match_count = page.locator(clean_hint).count()
                except Exception:
                    match_count = 1
            return clean_hint, match_count

    # 7. Fallback based on tag + tag boundary
    fallback = f"{tag}:nth-of-type(1)" if tag else "element"
    return fallback, 1
