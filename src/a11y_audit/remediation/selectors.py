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
    """Return a non-mutating exact selector and measured count (0 means unmeasured).

    A snippet cannot establish live uniqueness. Never claim it did. Live targets
    must already resolve uniquely; synthesis must not arbitrarily pick a match.
    """
    from ..checks.visual import VISUAL_HELPERS_JS

    hint = (selector_hint or "").strip()
    if page is not None and hint:
        try:
            result = page.evaluate("target => {" + VISUAL_HELPERS_JS + """
                let nodes;
                try { nodes = document.querySelectorAll(target); } catch (_) { return null; }
                if (nodes.length !== 1) return null;
                return stableTargetSelector(nodes[0]);
            }""", hint)
            if result and result.get("match_count") == 1:
                return str(result["selector"]), 1
        except Exception:
            pass
        return "", 0
    if (hint and hint.lower() not in BARE_TAGS and "data-a11y-" not in hint
            and not re.search(r"(?:svelte-|css-|sc-|jsx-)", hint)
            and not re.fullmatch(r"[a-z][a-z0-9-]*:nth-of-type\(\d+\)", hint)
            and not re.fullmatch(r"a\[href=[\"']/[\"']\]", hint)):
        return hint, 0
    root = re.match(r"^<([a-zA-Z0-9_-]+)([^>]*)>", (dom_snippet or "").strip())
    tag, attrs = (root.group(1).lower(), root.group(2)) if root else ("", "")
    identifier = re.search(r"\bid=[\"']([^\"']+)[\"']", attrs)
    if identifier and not identifier.group(1).startswith(("__a11y", "a11y-")):
        return "#" + css_escape(identifier.group(1)), 0
    classes = re.search(r"\bclass=[\"']([^\"']+)[\"']", attrs)
    stable = [c for c in (classes.group(1).split() if classes else [])
              if not c.startswith(("svelte-", "css-", "sc-", "jsx-", "ng-", "a11y-"))
              and not is_utility_class(c)]
    if tag and stable:
        return tag + "".join("." + css_escape(c) for c in stable), 0
    for attribute in ("href", "name", "type", "aria-label"):
        value = re.search(rf'''\b{attribute}=["']([^"']+)["']''', attrs)
        if value and value.group(1) != "/":
            escaped = value.group(1).replace("\\", "\\\\").replace('"', '\\"')
            return f'{tag}[{attribute}="{escaped}"]', 0
    return "", 0


def qualify_visual_selector(page: Any, selector: str) -> dict[str, Any]:
    """Measure target uniqueness and shared visibility without altering source markup."""
    from ..checks.visual import VISUAL_HELPERS_JS

    return page.evaluate("selector => {" + VISUAL_HELPERS_JS + """
      let matches;
      try { matches = document.querySelectorAll(selector); } catch (_) { return {}; }
      if (matches.length !== 1) return {selector_match_count: matches.length, visible:false};
      const el = matches[0], target = stableTargetSelector(el);
      return {selector_match_count:target.match_count, visible:!isVisuallyHidden(el),
              remediation_selector:target.selector};
    }""", selector)
