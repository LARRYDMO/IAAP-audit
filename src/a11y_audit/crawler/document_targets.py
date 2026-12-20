"""Recognize explicit PDF resources and simple viewer wrappers without guessing URLs."""

from __future__ import annotations

from html.parser import HTMLParser
from urllib.parse import parse_qs, urldefrag, urljoin, urlparse

PDF_TYPES = {"application/pdf", "application/x-pdf"}
VIEWER_PARAMETERS = {"file", "pdf", "doc", "document", "url", "src"}


def pdf_target_url(value: str, base_url: str, *, declared_pdf: bool = False) -> str | None:
    """Resolve a PDF URL, including a viewer's explicit file query parameter.

    Query values are decoded once by parse_qs; signed resource queries otherwise stay
    byte-for-byte intact for transport. Authorization belongs to the downloader.
    """
    absolute = urldefrag(urljoin(base_url, value.strip()))[0]
    parsed = urlparse(absolute)
    if parsed.scheme.lower() not in {"http", "https"}:
        return None
    path = parsed.path.lower()
    if path.endswith(".pdf"):
        return absolute
    viewer_route = any(token in path for token in ("viewer", "pdfjs", "/gview", "/view."))
    query_pdf = False
    for name, values in parse_qs(parsed.query).items():
        if name.lower() not in VIEWER_PARAMETERS or len(values) != 1:
            continue
        candidate = urljoin(absolute, values[0])
        candidate_parts = urlparse(candidate)
        if candidate_parts.scheme.lower() in {"http", "https"} and (
            candidate_parts.path.lower().endswith(".pdf")
            or name.lower() == "pdf"
        ):
            if viewer_route:
                return urldefrag(candidate)[0]
            # A published download endpoint may use file= to select its document.
            # That is not evidence the file is directly served at the query value.
            query_pdf = True
    if declared_pdf or query_pdf:
        return absolute
    return None


class _PDFWrapperParser(HTMLParser):
    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.targets: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name.lower(): value or "" for name, value in attrs}
        if tag not in {"iframe", "object", "embed", "a"}:
            return
        source = attributes.get("data" if tag == "object" else "href" if tag == "a"
                                else "src", "")
        if not source:
            return
        declared_pdf = attributes.get("type", "").lower() in PDF_TYPES
        declared_pdf |= attributes.get("download", "").lower().endswith(".pdf")
        target = pdf_target_url(source, self.base_url, declared_pdf=declared_pdf)
        if target:
            self.targets.add(target)


def single_wrapper_pdf(content: bytes, base_url: str) -> str | None:
    """Follow one explicit PDF target in bounded HTML, never scripts or guessed APIs.

    Multiple distinct documents require their own page inventory; silently choosing
    one would misrepresent which document was inspected. A wrapper's HTML <base>
    cannot override the validated response URL.
    """
    parser = _PDFWrapperParser(base_url)
    parser.feed(content[:1024 * 1024].decode("utf-8", errors="replace"))
    return next(iter(parser.targets)) if len(parser.targets) == 1 else None
