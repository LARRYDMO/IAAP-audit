"""Detect the framework behind a page from response metadata and markup."""

from collections.abc import Mapping
from dataclasses import dataclass, field


@dataclass(frozen=True)
class FrameworkDetection:
    """Framework detection result with auditable signals."""

    name: str
    confidence: float
    signals: tuple[str, ...] = field(default_factory=tuple)


def _headers(headers: Mapping[str, str] | None) -> dict[str, str]:
    """Normalize response header names and values for matching."""
    return {
        str(key).lower(): str(value).lower()
        for key, value in (headers or {}).items()
    }


def detect_framework(
    markup: str,
    headers: Mapping[str, str] | None = None,
) -> FrameworkDetection:
    """Detect React, Next.js, Vue, Angular, WordPress, or plain HTML.

    Detection is intentionally conservative: a framework is reported only when
    its response headers or markup contain a recognizable signature.
    """
    html = markup.lower()
    response_headers = _headers(headers)
    powered_by = response_headers.get("x-powered-by", "")
    server = response_headers.get("server", "")
    candidates: list[FrameworkDetection] = []

    if "__next_data__" in html or "id=\"__next\"" in html or "id='__next'" in html:
        candidates.append(
            FrameworkDetection("Next.js", 0.99, ("__NEXT_DATA__ or __next root",))
        )
    if (
        "data-reactroot" in html
        or "data-react-helmet" in html
        or "react" in powered_by
        or "react" in html and "webpack" in html
    ):
        candidates.append(FrameworkDetection("React", 0.90, ("React markup/header signature",)))
    if (
        "ng-version" in html
        or "_ngcontent-" in html
        or "_nghost-" in html
        or "angular" in powered_by
        or "angular" in html and "ng-" in html
    ):
        candidates.append(
            FrameworkDetection("Angular", 0.98, ("Angular attribute/header signature",))
        )
    if (
        "data-v-" in html
        or "id=\"app\"" in html and "vue" in html
        or "vue" in powered_by
        or "vue" in html and "__vue" in html
    ):
        candidates.append(FrameworkDetection("Vue", 0.92, ("Vue markup/header signature",)))
    if (
        "wordpress" in html
        or         "wp-content" in html
        or "wp-includes/" in html
        or "wordpress" in powered_by
        or "wordpress" in server
    ):
        candidates.append(
            FrameworkDetection("WordPress", 0.98, ("WordPress markup/header signature",))
        )

    if candidates:
        return max(candidates, key=lambda result: result.confidence)
    return FrameworkDetection("plain HTML", 0.60, ("no supported framework signature",))
