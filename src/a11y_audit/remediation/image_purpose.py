"""Describe image attributes and explicit enclosing controls without guessing from filenames."""

from __future__ import annotations

import re
from html import escape
from html.parser import HTMLParser
from urllib.parse import urlsplit


class ImageContext(HTMLParser):
    """Read a single image and, only for an unambiguous snippet, its direct control."""

    def __init__(self, snippet: str) -> None:
        super().__init__()
        self.snippet = snippet
        self.image: dict[str, str] | None = None
        self.control: dict[str, str] = {}
        self.tags: list[str] = []
        self.text: list[str] = []
        self._start = 0
        self._raw = ""
        try:
            self.feed(snippet)
            self.close()
        except AssertionError:
            self.tags.append("invalid")
        if self.tags not in (["img"], ["a", "img", "/a"], ["button", "img", "/button"]):
            self.control = {}
            self.image = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Read actual attributes only, rejecting duplicate attributes as ambiguous."""
        self.tags.append(tag)
        values = {k: v or "" for k, v in attrs}
        if len(values) != len(attrs):
            self.tags.append("invalid")
        if tag in {"a", "button"}:
            self.control = values
        elif tag == "img":
            self.image = values
            self._raw = self.get_starttag_text() or ""
            line, column = self.getpos()
            self._start = sum(map(len, self.snippet.splitlines(True)[:line - 1])) + column

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Treat an XHTML-style image as one void element."""
        self.handle_starttag(tag, attrs)
        if tag != "img":
            self.tags.append("invalid")

    def handle_endtag(self, tag: str) -> None:
        """Require an actual closing tag for enclosing controls."""
        self.tags.append("/" + tag)

    def handle_data(self, data: str) -> None:
        """Ignore whitespace but reject text outside the target control."""
        if data.strip():
            if self.tags in (["a"], ["a", "img"], ["button"], ["button", "img"]):
                self.text.append(data)
            else:
                self.tags.append("invalid")

    @property
    def usable(self) -> bool:
        """Decline proposed markup where existing semantics need review."""
        return bool(
            self.image is not None
            and self.tags[0] in {"a", "button"}
            and (self.tags[0] != "a" or self.control.get("href", "").strip())
            and not {"aria-labelledby", "aria-hidden", "hidden", "inert", "role"} & (
                self.control.keys() | self.image.keys()
            )
            and not {"aria-label", "tabindex", "usemap", "ismap", "onclick"} & self.image.keys()
        )

    @property
    def control_name(self) -> str:
        """Return an explicit label or text inside the same captured control."""
        if not self.usable:
            return ""
        return self.control.get("aria-label", "").strip() or " ".join(" ".join(self.text).split())

    @property
    def unnamed_menu(self) -> bool:
        """Require an explicitly declared menu control with no recorded name."""
        return bool(
            self.usable and self.tags[0] == "button"
            and self.control.get("aria-haspopup") == "menu"
            and not self.control_name and not self.control.get("title")
            and self.image is not None and not self.image.get("alt") and not self.image.get("title")
        )

    @property
    def action(self) -> str:
        """Use a recorded action or narrowly recognized destination, never inferred ownership."""
        if (not self.usable or self.tags[0] != "a" or self.control_name
                or "title" in self.control or "download" in self.control):
            return ""
        href = self.control.get("href", "").strip()
        email = re.fullmatch(r"mailto:([\w.+-]+@[\w.-]+\.[\w-]+)(?:\?[^#]*)?", href, re.I)
        if email:
            return "Email " + email[1]
        phone = re.fullmatch(r"tel:(\+?[0-9][0-9(). -]*)", href, re.I)
        if phone:
            return "Call " + phone[1]
        try:
            url = urlsplit(href)
        except ValueError:
            return ""
        if url.scheme not in {"https", "http"} or url.query or url.fragment:
            return ""
        host = url.netloc.lower().removeprefix("www.")
        path = url.path.rstrip("/")
        if host == "linkedin.com" and re.fullmatch(r"/company/[\w-]+", path):
            return "LinkedIn company profile"
        if host == "youtube.com" and re.fullmatch(r"/@[\w.-]+", path):
            return "YouTube channel " + path[1:]
        if (
            host in {"x.com", "twitter.com"}
            and re.fullmatch(r"/[A-Za-z0-9_]{1,15}", path)
            and path.lower() not in {
                "/home", "/search", "/explore", "/settings", "/login", "/logout", "/signup",
                "/messages", "/notifications", "/i", "/share", "/intent", "/about", "/jobs",
            }
        ):
            return "X page " + host + path
        return ""

    def proposal(self, alt: str) -> str:
        """Add the proposed attribute to the recorded image without replacing other content."""
        if not self.usable or self.image is None or self.image.get("alt") or not self._raw:
            return ""
        if not self.snippet.startswith(self._raw, self._start):
            return ""
        tag = self._raw
        if "alt" in self.image:
            # Only edit a unique, literal empty attribute, never text in another attribute.
            if not alt or len(re.findall(r"\s+alt\b", tag, re.I)) != 1:
                return ""
            tag, count = re.subn(r"""\s+alt\s*=\s*(?:""|'')(?=\s|/?>)""", "", tag, flags=re.I)
            if count != 1:
                return ""
        attrs = f' alt="{escape(alt, quote=True)}"' if alt else ' alt="" aria-hidden="true"'
        changed = tag[:4] + attrs + tag[4:]
        return self.snippet[:self._start] + changed + self.snippet[self._start + len(self._raw):]

    @property
    def observation(self) -> str:
        """Report the observed attribute without assuming the image's role or user impact."""
        if self.image is None:
            return "Image alternative needs review in the original page context."
        if "alt" not in self.image:
            return "Image lacks an 'alt' attribute entirely."
        alt = self.image["alt"]
        if not alt:
            return "Image has empty alt text (alt='')."
        return f"Image has alt text (alt='{alt}')."
