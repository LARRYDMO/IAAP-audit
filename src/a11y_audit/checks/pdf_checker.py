"""PDF accessibility auditing engine for WCAG 2.2 and PDF/UA techniques (PDF1-PDF23).

Audits linked or embedded PDF documents for:
- Tagged structure (/MarkInfo /Marked true and /StructTreeRoot) [1.3.1, PDF9, PDF10]
- Document title (/Title or XMP dc:title and /ViewerPreferences DisplayDocTitle) [2.4.2, PDF18]
- Natural language catalog declaration (/Lang) and matching detected text [3.1.1, PDF16]
- Scanned / image-only detection without OCR text layer [1.1.1, 1.4.5, PDF7]
- Structure tree tags (headings, tables, figure alt attributes) [1.1.1, 1.3.1, PDF1, PDF6]
- Interactive form field tooltips (/TU) [4.1.2, 1.3.1, 3.3.2, PDF12]
- Bookmarks for documents over 20 pages [2.4.5, PDF2]
- Assistive technology security / extraction permissions [1.1.1, 4.1.2, PDF20]
- Embedded viewer controls check (toolbar/navpanes) [1.4.4, 2.4.5]
- Hindi / Marathi language of parts review [3.1.2]
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import logging
import re
import sqlite3
import tempfile
import urllib.parse
from pathlib import Path
from time import monotonic
from typing import Any, BinaryIO

import pypdf

from ..safety import validate_url
from ..url_utils import sanitize_text, sanitize_url

LOGGER = logging.getLogger(__name__)

DEVANAGARI_PATTERN = re.compile(r"[\u0900-\u097F]")


def _safe_deref(obj: Any) -> Any:
    """Dereference indirect objects safely if possible."""
    if hasattr(obj, "get_object"):
        try:
            return obj.get_object()
        except Exception:
            return obj
    return obj


def _extract_struct_tree_stats(root_obj: Any) -> dict[str, int]:
    """Recursively traverse the structure tree to collect tag statistics."""
    stats = {
        "headings": 0,
        "figures": 0,
        "figures_with_alt": 0,
        "tables": 0,
        "total_elements": 0,
    }

    struct_root = _safe_deref(root_obj.get("/StructTreeRoot"))
    if not isinstance(struct_root, dict):
        return stats

    visited: set[int] = set()

    def traverse(node: Any, depth: int = 0) -> None:
        if depth > 50 or node is None:
            return
        node_id = id(node)
        if node_id in visited:
            return
        visited.add(node_id)

        node = _safe_deref(node)
        if isinstance(node, list):
            for item in node:
                traverse(item, depth + 1)
            return

        if not isinstance(node, dict):
            return

        stats["total_elements"] += 1
        s_val = str(node.get("/S") or "").lstrip("/")
        s_upper = s_val.upper()

        if s_upper in {"H", "H1", "H2", "H3", "H4", "H5", "H6"}:
            stats["headings"] += 1
        elif s_upper in {"TABLE", "TR", "TH", "TD"}:
            stats["tables"] += 1
        elif s_upper == "FIGURE":
            stats["figures"] += 1
            alt = node.get("/Alt")
            if alt is not None:
                alt_str = str(alt).strip()
                if alt_str:
                    stats["figures_with_alt"] += 1

        k = _safe_deref(node.get("/K"))
        if k is not None:
            traverse(k, depth + 1)

    k_root = _safe_deref(struct_root.get("/K"))
    if k_root is not None:
        traverse(k_root, 0)

    return stats


def compute_pdf_document_counts(rows: list[Any]) -> dict[str, Any]:
    """Return unique fetched document and host-page counts for one scan."""
    documents: set[str] = set()
    host_pages: set[str] = set()
    host_page_ids: set[int] = set()
    for row in rows:
        data = dict(row)
        if int(data.get("file_size_bytes") or 0) <= 0:
            continue
        url = sanitize_url(str(data.get("url") or ""))
        file_name = str(data.get("file_name") or "")
        raw: dict[str, Any] = {}
        if data.get("raw_details"):
            with contextlib.suppress(ValueError, TypeError):
                raw = json.loads(data["raw_details"])
        summary = raw.get("summary", {})
        host_page_ids.update(int(value) for value in summary.get("host_page_ids", [])
                             if isinstance(value, int))
        documents.add(str(summary.get("resource_key") or url or file_name))
        for referring_url in summary.get("host_page_urls", []):
            if referring_url:
                host_pages.add(sanitize_url(str(referring_url)))
        host_page = sanitize_url(str(data.get("page_url") or ""))
        if not host_page and data.get("raw_details"):
            with contextlib.suppress(ValueError, TypeError):
                raw = json.loads(data["raw_details"])
                host_page = sanitize_url(str(raw.get("summary", {}).get("host_page_url") or ""))
        if host_page:
            host_pages.add(host_page)
    return {
        "unique_documents": documents,
        "unique_host_pages": host_pages,
        "unique_host_page_ids": host_page_ids,
        "document_count": len(documents),
        "host_page_count": len(host_page_ids) if host_page_ids else len(host_pages),
    }


def audit_pdf(
    pdf_bytes: bytes,
    url: str,
    host_page_url: str = "",
    host_page_lang: str = "en",
    has_navigation: bool = False,
) -> dict[str, Any]:
    """Inspect a temporary local PDF; remove its bytes on success and every failure.

    Seekable files let both parsers inspect downloaded attachments and repairable
    PDFs consistently. A server-supplied filename never becomes a filesystem path.
    This does not perform OCR or bypass document passwords.
    """
    temporary_pdf: Path | None = None
    try:
        with tempfile.TemporaryDirectory(prefix="a11y-pdf-") as temporary_directory:
            temporary_pdf = Path(temporary_directory) / "document.pdf"
            temporary_pdf.write_bytes(pdf_bytes)
            with temporary_pdf.open("rb") as stream:
                result = _audit_pdf_document(stream, len(pdf_bytes), url, host_page_url,
                                             host_page_lang, has_navigation)
    except Exception as exc:
        # Lazy catalog/page parsing can fail long after PdfReader construction.
        # Never turn unreadable pages into structural PASS results or abort a scan.
        result = _unreadable_pdf(url, host_page_url, len(pdf_bytes),
                                 f"PDF inspection failed ({type(exc).__name__})", "FAILED")
    result["summary"]["temporary_download"] = True
    result["summary"]["temporary_file_removed"] = (
        temporary_pdf is None or not temporary_pdf.exists()
    )
    return result


def _unreadable_pdf(url: str, host_page_url: str, file_size: int, error: str,
                    reason: str = "INVALID_OR_CORRUPT") -> dict[str, Any]:
    clean_url = sanitize_url(url)
    filename = urllib.parse.urlparse(clean_url).path.rsplit("/", 1)[-1] or "document.pdf"
    return {"summary": {
        "file_name": filename, "url": clean_url, "host_page_url": sanitize_url(host_page_url),
        "title": "", "display_title": filename, "page_count": 0, "file_size_bytes": file_size,
        "status": "NOT_TESTED", "parse_status": "FAILED", "parse_reason": reason,
        "accessibility_status": "NOT_TESTED", "text_extraction_status": "NOT_TESTED",
        "is_image_only": False, "error": error, "issues": [error],
        "ocr_status": "NOT_PERFORMED",
    }, "findings": []}


def _audit_pdf_document(
    pdf_stream: BinaryIO, file_size: int, url: str, host_page_url: str,
    host_page_lang: str, has_navigation: bool,
) -> dict[str, Any]:
    """Audit a seekable local file against supported WCAG/PDF techniques."""
    clean_url = sanitize_url(url)
    clean_host_url = sanitize_url(host_page_url)
    file_name = urllib.parse.urlparse(clean_url).path.rsplit("/", 1)[-1] or "document.pdf"

    findings: list[dict[str, Any]] = []

    try:
        reader = pypdf.PdfReader(pdf_stream, strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            return _unreadable_pdf(
                url, host_page_url, file_size,
                "Password-protected PDF: a password is required to inspect the document.",
                "PASSWORD_REQUIRED",
            )
        page_count = len(reader.pages)
        if page_count == 0:
            return _unreadable_pdf(url, host_page_url, file_size,
                                   "PDF has no readable pages.", "NO_PAGES")
    except Exception as exc:
        LOGGER.warning("Could not parse PDF %s (%s)", clean_url, type(exc).__name__)
        return _unreadable_pdf(url, host_page_url, file_size,
                               f"Invalid or corrupt PDF ({type(exc).__name__})")

    trailer = getattr(reader, "trailer", {}) or {}
    catalog = _safe_deref(trailer.get("/Root")) or {}
    if not isinstance(catalog, dict):
        catalog = {}

    # 1. Tagged PDF & Structure Tree (WCAG 1.3.1, Techniques PDF9, PDF10)
    mark_info = _safe_deref(catalog.get("/MarkInfo")) or {}
    is_marked = False
    if isinstance(mark_info, dict) and bool(mark_info.get("/Marked")):
        is_marked = True

    has_struct_tree = "/StructTreeRoot" in catalog
    struct_stats = _extract_struct_tree_stats(catalog) if has_struct_tree else {}
    struct_tree_has_children = struct_stats.get("total_elements", 0) > 0
    is_tagged = is_marked and has_struct_tree and struct_tree_has_children

    if not is_tagged:
        findings.append(
            {
                "rule_id": "pdf-tagged",
                "criterion": "1.3.1",
                "result": "FAIL",
                "technique": "PDF9",
                "severity": "HIGH",
                "title": f"Untagged PDF document: {file_name}",
                "description": (
                    f"Document '{file_name}' lacks structural tagging (/MarkInfo /Marked true "
                    "or a StructTreeRoot with children). Without tags, screen readers cannot "
                    "navigate headings, "
                    "lists, tables, or read content in logical reading order."
                ),
                "recommendation": (
                    "Export the document as a Tagged PDF (PDF/UA or WCAG technique PDF9) to embed "
                    "headings, logical reading order, and document semantics."
                ),
                "selector": "pdf:catalog/MarkInfo",
            }
        )
    else:
        findings.append(
            {
                "rule_id": "pdf-tagged",
                "criterion": "1.3.1",
                "result": "PASS",
                "technique": "PDF9",
                "severity": "LOW",
                "title": f"Tagged PDF structure present: {file_name}",
                "description": (
                    "Document includes /MarkInfo /Marked true and a StructTreeRoot with children."
                ),
                "recommendation": "Maintain structured tags across future document revisions.",
                "selector": "pdf:catalog/MarkInfo",
            }
        )

    # 2. Document Title & DisplayDocTitle (WCAG 2.4.2, Technique PDF18)
    doc_title = ""
    try:
        if reader.metadata and reader.metadata.title:
            doc_title = str(reader.metadata.title).strip()
    except Exception:
        pass
    if not doc_title:
        meta_dict = _safe_deref(trailer.get("/Info")) or {}
        if isinstance(meta_dict, dict) and meta_dict.get("/Title"):
            doc_title = str(meta_dict.get("/Title")).strip()

    has_meaningful_title = bool(doc_title and not doc_title.lower().endswith(".pdf"))

    viewer_prefs = _safe_deref(catalog.get("/ViewerPreferences")) or {}
    display_doc_title = False
    if isinstance(viewer_prefs, dict) and bool(viewer_prefs.get("/DisplayDocTitle")):
        display_doc_title = True

    if not has_meaningful_title or not display_doc_title:
        missing_reasons = []
        if not has_meaningful_title:
            missing_reasons.append("document /Title metadata is missing or generic")
        if not display_doc_title:
            missing_reasons.append("/ViewerPreferences DisplayDocTitle is not set to true")
        reason_str = " and ".join(missing_reasons)

        findings.append(
            {
                "rule_id": "pdf-title",
                "criterion": "2.4.2",
                "result": "FAIL",
                "technique": "PDF18",
                "severity": "MEDIUM",
                "title": f"Missing or unconfigured document title: {file_name}",
                "description": (
                    f"In '{file_name}', {reason_str}. WCAG 2.4.2 requires a descriptive document "
                    "title displayed in the window or tab header."
                ),
                "recommendation": (
                    "Specify a descriptive title in document metadata and set "
                    "/ViewerPreferences << /DisplayDocTitle true >> (technique PDF18)."
                ),
                "selector": "pdf:metadata/Title",
            }
        )
    else:
        findings.append(
            {
                "rule_id": "pdf-title",
                "criterion": "2.4.2",
                "result": "PASS",
                "technique": "PDF18",
                "severity": "LOW",
                "title": f"Document title configured: {file_name}",
                "description": f"Document title is '{doc_title}' with DisplayDocTitle enabled.",
                "recommendation": "Keep document title updated when content changes.",
                "selector": "pdf:metadata/Title",
            }
        )

    # 3. Natural Language & Language Detection (WCAG 3.1.1, Technique PDF16)
    catalog_lang = str(catalog.get("/Lang") or "").strip()
    page_extraction: list[dict[str, Any]] = []
    extracted_text_pieces: list[str] = []
    for page_number, page in enumerate(reader.pages, start=1):
        page_text = ""
        extraction_method = "pypdf"
        extraction_errors: list[str] = []
        try:
            page_text = page.extract_text() or ""
        except Exception as exc:
            extraction_errors.append(f"pypdf: {type(exc).__name__}")
        if not page_text.strip():
            try:
                from pdfminer.high_level import extract_text_to_fp
                from pdfminer.layout import LAParams

                buffer = io.StringIO()
                pdf_stream.seek(0)
                extract_text_to_fp(
                    pdf_stream,
                    buffer,
                    laparams=LAParams(),
                    page_numbers=[page_number - 1],
                    output_type="text",
                    codec=None,
                )
                page_text = buffer.getvalue()
                if page_text.strip():
                    extraction_method = "pdfminer"
            except ImportError:
                # The optional second parser is not a required runtime dependency.
                pass
            except Exception as exc:
                extraction_errors.append(f"pdfminer: {type(exc).__name__}")
                page_text = ""
        chars = len(page_text.strip())
        page_extraction.append(
            {
                "page": page_number,
                "extracted_characters": chars,
                "extraction_method": extraction_method if chars else "none",
                "has_ocr_text": False,
                "extraction_status": "COMPLETED" if chars else (
                    "FAILED" if extraction_errors else "NO_TEXT"),
                "extraction_errors": extraction_errors if not chars else [],
            }
        )
        if page_text.strip():
            extracted_text_pieces.append(page_text.strip())

    full_text = " ".join(extracted_text_pieces)
    words = full_text.split()
    word_count = len(words)
    extraction_failed = any(info["extraction_status"] == "FAILED" for info in page_extraction)
    is_image_only = not extraction_failed and page_count > 0 and all(
        int(page_info["extracted_characters"]) == 0
        and not bool(page_info["has_ocr_text"])
        for page_info in page_extraction
    )
    if extraction_failed:
        findings.append({
            "rule_id": "pdf-text-extraction", "criterion": "1.3.1",
            "result": "NEEDS_REVIEW", "technique": "PDF3", "severity": "MEDIUM",
            "title": f"Some PDF page text could not be read: {file_name}",
            "description": (
                "The local text parsers failed on one or more pages. This is an inspection "
                "limitation, not proof of missing text or an image-only document. Structural "
                "metadata checks are reported separately; text-dependent checks need review."
            ),
            "recommendation": (
                "Open the original PDF, verify text selection and screen-reader reading order, "
                "and re-export a tagged PDF from the source if its text objects are damaged. "
                "If pages are scans, run OCR and verify its accuracy before adding tags."
            ), "selector": "pdf:pages/content",
        })

    detected_lang = ""
    is_hindi_marathi = bool(DEVANAGARI_PATTERN.search(full_text))

    language_source = "catalog" if catalog_lang else ""
    if not is_image_only and word_count >= 15:
        try:
            import langdetect

            langdetect.DetectorFactory.seed = 0
            detected_lang = langdetect.detect(full_text)
            language_source = "detected from text"
        except Exception:
            pass

    if is_hindi_marathi and detected_lang not in {"hi", "mr"}:
        detected_lang = "hi"
        language_source = "detected from text"

    if is_image_only and not catalog_lang:
        language_source = "undetected"

    lang_match = True
    if not catalog_lang:
        lang_match = False
        findings.append(
            {
                "rule_id": "pdf-lang",
                "criterion": "3.1.1",
                "result": "FAIL",
                "technique": "PDF16",
                "severity": "HIGH",
                "title": f"Missing natural language identifier: {file_name}",
                "description": (
                    f"Document '{file_name}' does not specify a natural language in the document "
                    "catalog (/Lang). Assistive technologies cannot determine speech synthesizer "
                    "pronunciation rules."
                ),
                "recommendation": (
                    f"Specify the BCP-47 language code in the document catalog (e.g., "
                    f"/Lang ({detected_lang or 'en'})) per technique PDF16."
                ),
                "selector": "pdf:catalog/Lang",
            }
        )
    elif detected_lang:
        cat_primary = catalog_lang.lower().split("-")[0].strip()
        det_primary = detected_lang.lower().split("-")[0].strip()
        # Accept hi and mr interchangeably if script matches Devanagari
        is_same_lang = cat_primary == det_primary or (
            cat_primary in {"hi", "mr"} and det_primary in {"hi", "mr"}
        )
        if not is_same_lang:
            lang_match = False
            findings.append(
                {
                    "rule_id": "pdf-lang",
                    "criterion": "3.1.1",
                    "result": "FAIL",
                    "technique": "PDF16",
                    "severity": "HIGH",
                    "title": f"Language mismatch in document: {file_name}",
                    "description": (
                        f"Document specifies /Lang '{catalog_lang}', but extracted text "
                        f"({word_count} words) was detected as '{detected_lang}'."
                    ),
                    "recommendation": (
                        f"Update the document /Lang attribute to accurately match content "
                        f"language '{detected_lang}'."
                    ),
                    "selector": "pdf:catalog/Lang",
                }
            )
        else:
            findings.append(
                {
                    "rule_id": "pdf-lang",
                    "criterion": "3.1.1",
                    "result": "PASS",
                    "technique": "PDF16",
                    "severity": "LOW",
                    "title": f"Natural language specified and verified: {file_name}",
                    "description": (
                        f"Document /Lang is '{catalog_lang}' and matches text language "
                        f"'{detected_lang}'."
                    ),
                    "recommendation": "Preserve language metadata across document revisions.",
                    "selector": "pdf:catalog/Lang",
                }
            )
    else:
        # Detected language is unknown / unverified
        lang_match = False
        findings.append(
            {
                "rule_id": "pdf-lang-unverified",
                "criterion": "3.1.1",
                "result": "NEEDS_REVIEW",
                "technique": "PDF16",
                "severity": "MEDIUM",
                "title": f"Document language unverified: {file_name}",
                "description": (
                    f"Document '{file_name}' specifies /Lang '{catalog_lang}', but the language "
                    "could not be verified automatically due to insufficient extractable text. "
                    "Auditor review required."
                ),
                "recommendation": (
                    "Manually verify that document text matches the declared language."
                ),
                "selector": "pdf:catalog/Lang",
            }
        )

    # 4. Scanned / Image-Only Documents (WCAG 1.1.1, 1.4.5, Technique PDF7)
    if is_image_only:
        findings.append(
            {
                "rule_id": "pdf-image-only",
                "criterion": "1.1.1",
                "result": "FAIL",
                "technique": "PDF7",
                "severity": "CRITICAL",
                "title": f"Scanned or image-only document lacks text layer: {file_name}",
                "description": (
                    f"Document '{file_name}' ({page_count} page(s)) contains no extractable text "
                    "content. This may be a scan, blank pages, or content drawn without a "
                    "readable text layer. No OCR was performed. Inspect the document to confirm "
                    "which pages contain meaningful content and whether an alternative exists."
                ),
                "recommendation": (
                    "Apply Optical Character Recognition (OCR) to generate a selectable, tagged "
                    "text layer beneath the scan, or provide an accessible HTML/text alternative "
                    "(technique PDF7)."
                ),
                "selector": "pdf:pages/content",
            }
        )

    # 5. Structure Tree Tags (Headings, Tables, Figure Alt) (WCAG 1.1.1, 1.3.1)
    has_alt_tags = True

    if has_struct_tree and not is_image_only and not extraction_failed and full_text.strip():
        fig_count = struct_stats.get("figures", 0)
        fig_alt_count = struct_stats.get("figures_with_alt", 0)
        if fig_count > 0 and fig_alt_count < fig_count:
            has_alt_tags = False
            missing_fig = fig_count - fig_alt_count
            findings.append(
                {
                    "rule_id": "pdf-figure-alt",
                    "criterion": "1.1.1",
                    "result": "FAIL",
                    "technique": "PDF1",
                    "severity": "HIGH",
                    "title": f"Figures lack alternative text in document: {file_name}",
                    "description": (
                        f"Found {fig_count} figure tag(s) in '{file_name}', but {missing_fig} "
                        "lack a descriptive /Alt attribute in the structure tree."
                    ),
                    "recommendation": (
                        "Provide descriptive alternative text for all figures using the /Alt "
                        "attribute on /Figure structure tags (technique PDF1)."
                    ),
                    "selector": "pdf:structTree/Figure",
                }
            )
    elif is_image_only:
        for rule_id, criterion, title in (
            ("pdf-figure-alt", "1.1.1", "Figure alternative-text check not tested"),
            ("pdf-structure-headings", "1.3.1", "Structural heading check not tested"),
        ):
            findings.append(
            {
                "rule_id": rule_id,
                "criterion": criterion,
                "result": "NOT_TESTED",
                "technique": "PDF1" if rule_id == "pdf-figure-alt" else "PDF9",
                "severity": "INFO",
                "title": f"{title}: {file_name}",
                "description": (
                    f"'{file_name}' is image-only with zero extracted characters on every "
                    "page and no OCR text; structure-dependent checks were not run."
                ),
                "recommendation": "Apply OCR and add a tagged structure tree before testing.",
                "selector": "pdf:structTree",
            }
            )

    if (
        has_struct_tree
        and not is_image_only
        and not extraction_failed
        and page_count > 1
        and word_count > 100
        and struct_stats.get("headings", 0) == 0
    ):
        findings.append(
            {
                "rule_id": "pdf-structure-headings",
                "criterion": "1.3.1",
                "result": "FAIL",
                "technique": "PDF9",
                "severity": "MEDIUM",
                "title": f"Document lacks structural headings: {file_name}",
                "description": (
                    f"Document '{file_name}' ({page_count} pages, {word_count} words) contains "
                    "no /H or /H1-/H6 structure tags in its tag tree."
                ),
                "recommendation": (
                    "Tag section titles and major topics with appropriate heading levels "
                    "(/H1-/H6) to facilitate assistive technology navigation."
                ),
                "selector": "pdf:structTree/Headings",
            }
        )

    # 6. Interactive Form Fields Tooltips (WCAG 4.1.2, Technique PDF12)
    forms_have_tooltips = True
    form_field_count = 0
    missing_tu: list[str] = []
    try:
        fields = reader.get_fields() or {}
        form_field_count = len(fields)
        if fields:
            for fname, fdict in fields.items():
                f_obj = _safe_deref(fdict)
                if isinstance(f_obj, dict):
                    tu = f_obj.get("/TU")
                    if not tu:
                        missing_tu.append(fname)
            if missing_tu:
                forms_have_tooltips = False
                findings.append(
                    {
                        "rule_id": "pdf-form-tooltips",
                        "criterion": "4.1.2",
                        "result": "FAIL",
                        "technique": "PDF12",
                        "severity": "HIGH",
                        "title": f"Interactive form fields lack tooltips (/TU): {file_name}",
                        "description": (
                            f"In '{file_name}', {len(missing_tu)} form field(s) lack accessible "
                            f"tooltip descriptions (/TU): {', '.join(missing_tu[:5])}."
                        ),
                        "recommendation": (
                            "Provide a concise, descriptive tooltip (/TU entry) for each form "
                            "field per technique PDF12."
                        ),
                        "selector": "pdf:catalog/AcroForm/Fields",
                    }
                )
    except Exception:
        pass

    # 7. Bookmarks for Documents Over 20 Pages (WCAG 2.4.5, Technique PDF2)
    has_bookmarks = None
    if page_count > 20:
        has_bookmarks = False
        try:
            outline = reader.outline or []
            if outline:
                has_bookmarks = True
        except Exception:
            pass
        if not has_bookmarks:
            findings.append(
                {
                    "rule_id": "pdf-bookmarks",
                    "criterion": "2.4.5",
                    "result": "NEEDS_REVIEW" if has_navigation else "FAIL",
                    "technique": "PDF2",
                    "severity": "MEDIUM",
                    "title": f"Large document lacks navigational bookmarks: {file_name}",
                    "description": (
                        f"Document '{file_name}' has {page_count} pages but provides no "
                        "bookmarks (/Outlines). "
                        + (
                            "A download or other navigation exists; verify whether bookmarks "
                            "are necessary for the available navigation."
                            if has_navigation
                            else (
                                "Documents over 20 pages require bookmarks for "
                                "multi-page navigation."
                            )
                        )
                    ),
                    "recommendation": (
                        "Generate a hierarchy of bookmarks matching the document's table of "
                        "contents or headings (technique PDF2)."
                    ),
                    "selector": "pdf:catalog/Outlines",
                }
            )
        else:
            findings.append(
                {
                    "rule_id": "pdf-bookmarks",
                    "criterion": "2.4.5",
                    "result": "PASS",
                    "technique": "PDF2",
                    "severity": "LOW",
                    "title": f"Document bookmarks configured: {file_name}",
                    "description": (
                        f"Document has {page_count} pages and includes navigational bookmarks."
                    ),
                    "recommendation": "Maintain bookmarks across large documents.",
                    "selector": "pdf:catalog/Outlines",
                }
            )

    # 8. Assistive Technology Accessibility Permissions (WCAG 1.1.1, 4.1.2, Technique PDF20)
    accessibility_permission = True
    if getattr(reader, "is_encrypted", False):
        try:
            encrypt_dict = _safe_deref(trailer.get("/Encrypt"))
            if isinstance(encrypt_dict, dict):
                p_val = encrypt_dict.get("/P")
                if p_val is not None:
                    # Bit 10 (value 512) indicates content copying for accessibility is permitted
                    p_int = int(p_val)
                    if (p_int & 512) == 0:
                        accessibility_permission = False
                        findings.append(
                            {
                                "rule_id": "pdf-accessibility-permission",
                                "criterion": "4.1.2",
                                "result": "FAIL",
                                "technique": "PDF20",
                                "severity": "HIGH",
                                "title": (
                                    f"Security settings block assistive technology: {file_name}"
                                ),
                                "description": (
                                    f"Security permissions in '{file_name}' prohibit text copying "
                                    "for accessibility (permission bit 10 is false). Screen "
                                    "readers cannot extract document text."
                                ),
                                "recommendation": (
                                    "Enable 'Enable text access for screen reader devices for the "
                                    "visually impaired' in security settings (technique PDF20)."
                                ),
                                "selector": "pdf:encrypt/P",
                            }
                        )
        except Exception:
            pass

    # 9. Hindi / Marathi Language of Parts (WCAG 3.1.2)
    if is_hindi_marathi and host_page_lang and host_page_lang.lower().startswith("en"):
        findings.append(
            {
                "rule_id": "pdf-embedded-lang-parts",
                "criterion": "3.1.2",
                "result": "NEEDS_REVIEW",
                "technique": "PDF16",
                "severity": "MEDIUM",
                "title": f"Embedded Hindi/Marathi document in English page: {file_name}",
                "description": (
                    f"Document '{file_name}' contains Hindi/Marathi (Devanagari) content and is "
                    f"embedded inside an English ('{host_page_lang}') host page. WCAG 3.1.2 "
                    "requires specifying the language of parts so assistive tech can switch "
                    "voice engines."
                ),
                "recommendation": (
                    "Ensure the embedding container (<iframe ...> or parent section) or link "
                    "specifies hreflang='hi' or hreflang='mr', and that the document has /Lang "
                    "set to 'hi' or 'mr'."
                ),
                "selector": "pdf:catalog/Lang",
            }
        )

    # Status calculation for the PDF
    has_any_fail = any(f.get("result") == "FAIL" for f in findings)
    has_any_review = any(f.get("result") == "NEEDS_REVIEW" for f in findings)
    if has_any_fail:
        pdf_status = "FAIL"
    elif has_any_review:
        pdf_status = "REVIEW"
    else:
        pdf_status = "PASS"

    issues_list = [f["title"] for f in findings if f.get("result") in ("FAIL", "NEEDS_REVIEW")]

    summary = {
        "file_name": file_name,
        "url": clean_url,
        "host_page_url": clean_host_url,
        "title": doc_title or file_name,
        "display_title": doc_title or file_name,
        "page_count": page_count,
        "file_size_bytes": file_size,
        "is_tagged": is_tagged,
        "has_struct_tree": has_struct_tree,
        "struct_tree_has_children": struct_tree_has_children,
        "marked_true": is_marked,
        "has_title": has_meaningful_title,
        "display_doc_title": display_doc_title,
        "catalog_lang": catalog_lang,
        "detected_lang": detected_lang,
        "language_source": language_source,
        "lang_match": lang_match,
        "is_image_only": is_image_only,
        "no_text_page_count": sum(
            1 for page_info in page_extraction
            if int(page_info["extracted_characters"]) == 0
            and not bool(page_info["has_ocr_text"])
        ),
        "content_type": (
            "IMAGE-ONLY"
            if is_image_only
            else (
                "MIXED"
                if any(int(p["extracted_characters"]) == 0 for p in page_extraction)
                else "TEXT"
            )
        ),
        "page_extraction": page_extraction,
        "text_extraction_status": (
            "PARTIAL" if extraction_failed and full_text.strip() else
            "FAILED" if extraction_failed else "COMPLETED" if full_text.strip() else "NO_TEXT"
        ),
        "extracted_character_count": sum(p["extracted_characters"] for p in page_extraction),
        "extracted_word_count": word_count,
        "ocr_status": "NOT_PERFORMED",
        "extraction_method": (
            "OCR"
            if any(p["has_ocr_text"] for p in page_extraction)
            else (
                "pdfminer"
                if any(p["extraction_method"] == "pdfminer" for p in page_extraction)
                else "pypdf"
            )
        ),
        "has_alt_tags": has_alt_tags,
        "forms_have_tooltips": forms_have_tooltips,
        "form_field_count": form_field_count,
        "missing_tu_count": len(missing_tu),
        "has_bookmarks": has_bookmarks,
        "accessibility_permission": accessibility_permission,
        "status": pdf_status,
        "issues": issues_list,
    }

    summary['parse_status'] = 'COMPLETED'
    summary['accessibility_status'] = 'PARTIAL' if extraction_failed else 'COMPLETED'
    summary['evaluation_scope'] = 'Supported structural/metadata checks; semantic and visual '
    summary['evaluation_scope'] += 'reading order, alternatives and assistive use require review.'
    return {"summary": summary, "findings": findings}


def load_pdf_finding_scope(
    conn: sqlite3.Connection, scan_id: int, rule_id: str, finding_id: int | None = None,
) -> dict[str, Any]:
    """Separate affected documents, measured host references, and redacted display URLs."""
    rows = []
    document_urls: set[str] = set()
    measured_keys: set[str] = set()
    if finding_id is not None:
        for record in conn.execute(
            "SELECT detail FROM finding_occurrences WHERE finding_id = ? UNION ALL "
            "SELECT content FROM evidence WHERE finding_id = ? AND evidence_type = 'check_detail'",
            (finding_id, finding_id),
        ):
            with contextlib.suppress(TypeError, ValueError):
                detail = json.loads(record[0] or "{}")
                if isinstance(detail, dict) and detail.get("document_resource_key"):
                    measured_keys.add(str(detail["document_resource_key"]))
    for row in conn.execute("SELECT * FROM document_audits WHERE scan_id = ?", (scan_id,)):
        try:
            raw = json.loads(row["raw_details"] or "{}")
        except (TypeError, ValueError):
            continue
        if (finding_id is not None
                and raw.get("summary", {}).get("resource_key") not in measured_keys):
            continue
        if any(finding.get("rule_id") == rule_id and finding.get("result") in {
            "FAIL", "NEEDS_REVIEW", "INCONCLUSIVE"
        } for finding in raw.get("findings", [])):
            rows.append(row)
            document_urls.add(sanitize_url(str(row["url"])))
    counts = compute_pdf_document_counts(rows)
    return {
        "document_count": counts["document_count"],
        "host_reference_count": counts["host_page_count"],
        "host_page_ids": sorted(counts["unique_host_page_ids"]),
        "document_resource_keys": sorted(counts["unique_documents"]),
        "display_host_urls": sorted(counts["unique_host_pages"]),
        "document_urls": sorted(document_urls),
        "scope_known": finding_id is None or bool(measured_keys),
    }


def load_pdf_stage_counts(conn: sqlite3.Connection, scan_id: int) -> dict[str, int]:
    """Count transport, parsing and supported-check execution as separate stages."""
    counts = dict.fromkeys((
        "total", "fetched", "failed_fetch", "parsed", "parse_failed", "checks_completed",
        "partially_tested", "not_tested", 'fetch_unknown', 'parse_unknown', 'checks_unknown',
    ), 0)
    seen: set[str] = set()
    for row in conn.execute("SELECT * FROM document_audits WHERE scan_id = ?", (scan_id,)):
        try:
            raw = json.loads(row["raw_details"] or "{}")
        except (TypeError, ValueError):
            raw = {}
        raw = raw if isinstance(raw, dict) else {}
        summary = raw.get("summary", {})
        summary = summary if isinstance(summary, dict) else {}
        identity = str(summary.get("resource_key") or row["url"] or row["id"])
        if identity in seen:
            continue
        seen.add(identity)
        fetched = summary.get('fetch_status') == 'COMPLETED'
        fetch_failed = summary.get('fetch_status') == 'FAILED' or 'could not fetch' in str(
            summary.get('error') or '').lower()
        parsed = not fetch_failed and summary.get('parse_status') == 'COMPLETED'
        checks_completed = parsed and summary.get('accessibility_status') == 'COMPLETED'
        partial = parsed and any(finding.get("result") in {
            "NEEDS_REVIEW", "INCONCLUSIVE", "NOT_TESTED"
        } for finding in raw.get("findings", []) if isinstance(finding, dict))
        counts["total"] += 1
        counts["fetched"] += int(fetched)
        counts["failed_fetch"] += int(fetch_failed)
        counts['fetch_unknown'] += int(not fetched and not fetch_failed)
        counts['parse_unknown'] += int(not summary.get('parse_status'))
        counts['checks_unknown'] += int(not summary.get('accessibility_status'))
        counts["parsed"] += int(parsed)
        counts["parse_failed"] += int(summary.get('parse_status') == 'FAILED')
        counts["checks_completed"] += int(checks_completed)
        counts["partially_tested"] += int(partial)
        counts["not_tested"] += int(not checks_completed)
    return counts


def download_and_audit_pdf(
    url: str,
    authorized: set[str],
    host_page_url: str = "",
    host_page_lang: str = "en",
    has_navigation: bool = False,
    max_bytes: int = 50 * 1024 * 1024,
    page: Any = None,
    timeout_seconds: float = 15.0,
    allowed_document_hosts: list[str] | None = None,
) -> dict[str, Any]:
    """Fetch through validated redirects with a bounded streaming body, then audit."""
    from ..crawler.document_policy import document_validator
    from ..crawler.document_targets import single_wrapper_pdf
    from ..crawler.safe_fetch import FetchError, browser_fetch_bytes, fetch_bytes

    parsed_input = urllib.parse.urlparse(url)
    if parsed_input.scheme.lower() not in {"http", "https"}:
        raise ValueError("PDF fetch URL must have http or https scheme")
    clean_url = sanitize_url(url)
    clean_host_url = sanitize_url(host_page_url)
    file_name = urllib.parse.urlparse(clean_url).path.rsplit("/", 1)[-1] or "document.pdf"
    resource_key = hashlib.sha256(urllib.parse.urldefrag(url)[0].encode()).hexdigest()
    transport_attempts: list[dict[str, str]] = []
    deadline = monotonic() + timeout_seconds

    def remaining_time() -> float:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise FetchError('download deadline exceeded', url=url)
        return remaining

    def validate_document(response: Any) -> None:
        # Validate both transports with the same policy. An HTTP-200 challenge
        # page is a failed document retrieval and may need browser credentials.
        if len(response.content) > max_bytes:
            raise FetchError('document exceeds size limit', url=response.final_url)
        accepted = {'', 'application/pdf', 'application/x-pdf', 'application/octet-stream',
                    'binary/octet-stream', 'application/download', 'application/force-download'}
        attachment = str(getattr(response, 'content_disposition', '')).lower()
        if response.content_type not in accepted and '.pdf' not in attachment:
            raise FetchError('response Content-Type is not a PDF document', url=response.final_url)
        if b'%PDF-' not in response.content[:1024]:
            raise FetchError('response does not have a PDF header', url=response.final_url)

    def resolve_response(response: Any, *, browser_context: bool = False) -> Any:
        """Resolve at most two explicit HTML viewer wrappers under the same limits."""
        seen: set[str] = set()
        for depth in range(3):
            try:
                validate_document(response)
                return response
            except FetchError as invalid:
                if str(invalid).startswith('document exceeds size limit'):
                    raise
                html = response.content.lstrip().lower()
                if response.content_type not in {'text/html', 'application/xhtml+xml'} and not (
                    html.startswith((b'<!doctype html', b'<html'))
                ):
                    raise
                candidate = single_wrapper_pdf(response.content, response.final_url)
                if not candidate or candidate in seen or depth >= 2:
                    raise
            seen.add(candidate)
            # Never follow iframe/script destinations without the document host +
            # public-address policy, even if the parent viewer was authorized.
            try:
                validator(candidate, authorized)
            except ValueError as exc:
                raise FetchError(f'unsafe/unauthorized address: {sanitize_text(str(exc))}',
                                 url=candidate) from exc
            response = (browser_fetch_bytes(
                page, candidate, authorized, max_bytes=max_bytes,
                timeout_seconds=remaining_time(), validate=validator,
            ) if browser_context else fetch_bytes(
                candidate, authorized, max_bytes=max_bytes, timeout_seconds=remaining_time(),
                page=page, validate=validator,
            ))
            transport_attempts.append({'transport': 'viewer_document',
                                       'status': 'RECEIVED',
                                       'url': sanitize_url(candidate)})
        return response

    try:
        validator = document_validator(host_page_url, authorized, allowed_document_hosts,
                                       address_validator=validate_url)
        host = (parsed_input.hostname or '').lower()
        if host == 'docsend.com' or host.endswith('.docsend.com'):
            raise FetchError('NOT_RETRIEVABLE (third-party viewer); raw PDF link required')
        try:
            fetched = fetch_bytes(
                url, authorized, max_bytes=max_bytes, timeout_seconds=remaining_time(),
                page=page, validate=validator,
            )
            fetched = resolve_response(fetched)
            transport_attempts.append({'transport': 'http', 'status': 'COMPLETED'})
        except FetchError as initial:
            transport_attempts.append({'transport': 'http', 'status': 'FAILED',
                                       'reason': str(initial)})
            fetched = None
            if (
                str(initial).startswith('HTTP 404')
                and host
                and not host.startswith('www.')
            ):
                www_netloc = f"www.{host}"
                if parsed_input.port:
                    www_netloc = f"{www_netloc}:{parsed_input.port}"
                www_url = urllib.parse.urlunparse(parsed_input._replace(netloc=www_netloc))
                try:
                    validator(www_url, authorized)
                    www_fetched = fetch_bytes(
                        www_url, authorized, max_bytes=max_bytes,
                        timeout_seconds=remaining_time(), page=page, validate=validator,
                    )
                    www_fetched = resolve_response(www_fetched)
                    fetched = www_fetched
                    transport_attempts.append(
                        {'transport': 'http_www_fallback', 'status': 'COMPLETED'}
                    )
                except Exception as www_exc:
                    transport_attempts.append(
                        {'transport': 'http_www_fallback', 'status': 'FAILED',
                         'reason': str(www_exc)}
                    )
            if fetched is None:
                # Policy/size rejection must never trigger a less restrictive browser request.
                retryable = str(initial).startswith((
                    'HTTP ', 'network request', 'response Content-Type is not a PDF document',
                    'response does not have a PDF header',
                ))
                if page is None or not retryable:
                    raise
                retry_timeout = remaining_time()
                try:
                    fetched = browser_fetch_bytes(
                        page, initial.url or url, authorized, max_bytes=max_bytes,
                        timeout_seconds=retry_timeout, validate=validator)
                    fetched = resolve_response(fetched, browser_context=True)
                    transport_attempts.append(
                        {'transport': 'browser_context', 'status': 'COMPLETED'}
                    )
                except Exception as retry:
                    transport_attempts.append(
                        {'transport': 'browser_context', 'status': 'FAILED',
                         'reason': str(retry)}
                    )
                    raise FetchError(
                        f'{initial}; {retry}',
                        url=getattr(retry, 'url', '') or initial.url or url,
                    ) from retry
    except (FetchError, OSError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, (FetchError, ValueError)) else "network request failed"
        if "NOT_RETRIEVABLE" in reason:
            LOGGER.debug("PDF download skipped for %s: %s", clean_url, reason)
        else:
            LOGGER.warning("PDF download not tested for %s: %s", clean_url, reason)
        error = f"could not fetch: {reason}"
        return {
            "summary": {
                "file_name": file_name, "url": clean_url, "host_page_url": clean_host_url,
                "host_page_urls": [clean_host_url] if clean_host_url else [],
                "title": "", "display_title": file_name, "page_count": 0,
                "file_size_bytes": 0, "status": "NOT_TESTED", "error": error,
                "issues": [error], "fetch_status": "FAILED", "parse_status": "NOT_TESTED",
                "accessibility_status": "NOT_TESTED",
                "resource_key": resource_key,
                "requested_url": clean_url,
                "resolved_url": sanitize_url(getattr(exc, 'url', '') or url),
                "failure_url": sanitize_url(getattr(exc, 'url', '') or url),
                "retrieval_status": (
                    'NOT_RETRIEVABLE' if 'NOT_RETRIEVABLE' in reason else 'FAILED'),
                "transport_attempts": transport_attempts,
                "stages": {"download": "FAILED", "parse": "NOT_TESTED",
                           "accessibility_checks": "NOT_TESTED"},
            },
            "findings": [],
        }
    result = audit_pdf(
        fetched.content, clean_url, host_page_url=host_page_url,
        host_page_lang=host_page_lang, has_navigation=has_navigation,
    )
    summary = result["summary"]
    summary["fetch_status"] = "COMPLETED"
    summary["requested_url"] = clean_url
    summary["resolved_url"] = sanitize_url(fetched.final_url)
    summary["transport_attempts"] = transport_attempts
    summary["resource_key"] = resource_key
    summary.setdefault("parse_status", "FAILED" if summary.get("error") else "COMPLETED")
    summary.setdefault("accessibility_status", (
        "NOT_TESTED" if summary.get("error") else "COMPLETED"
    ))
    summary["host_page_urls"] = [clean_host_url] if clean_host_url else []
    summary["redirect_count"] = fetched.redirect_count
    summary["final_url"] = sanitize_url(fetched.final_url)
    summary["content_sha256"] = hashlib.sha256(fetched.content).hexdigest()
    summary["stages"] = {
        "download": summary["fetch_status"], "parse": summary["parse_status"],
        "accessibility_checks": summary["accessibility_status"],
    }
    return result


def check_embedded_viewer(
    iframe_src: str,
    iframe_title: str = "",
    host_page_url: str = "",
    has_download_link: bool = True,
) -> list[dict[str, Any]]:
    """Check embedded PDF viewer configurations (toolbar=0/navpanes=0) and download fallback."""
    findings: list[dict[str, Any]] = []
    lower_src = (iframe_src or "").lower()

    # Toolbar=0 and navpanes=0 suppress user zoom, search, and page controls
    has_toolbar_disabled = "toolbar=0" in lower_src
    has_navpanes_disabled = "navpanes=0" in lower_src

    if has_toolbar_disabled or has_navpanes_disabled:
        suppressed: list[str] = []
        if has_toolbar_disabled:
            suppressed.append("toolbar=0 (disables zoom, print, search, and page navigation)")
        if has_navpanes_disabled:
            suppressed.append("navpanes=0 (disables bookmark pane and document outline)")
        sup_str = " and ".join(suppressed)

        fallback_msg = (
            "A direct Download PDF link exists on the page."
            if has_download_link
            else "No direct 'Download PDF' alternative link was found on the host page."
        )

        findings.append(
            {
                "rule_id": "pdf-viewer-controls-obscured",
                "criterion": "1.4.4",
                "result": "NEEDS_REVIEW",
                "technique": "G142",
                "severity": "MEDIUM",
                "title": "Embedded PDF viewer suppresses native browser zoom and search controls",
                "description": (
                    f"The embedded PDF viewer uses parameters {sup_str}. "
                    "This prevents low-vision users from resizing content (SC 1.4.4) and limits "
                    f"document navigation pathways (SC 2.4.5). {fallback_msg}"
                ),
                "recommendation": (
                    "Remove 'toolbar=0' and 'navpanes=0' parameters from the PDF viewer URL "
                    "to allow native browser zoom, search, and outline controls, or provide a "
                    "prominent direct 'Download Document (PDF)' link adjacent to the viewer."
                ),
                "selector": "iframe[src*='pdf']",
            }
        )

    return findings


def audit_page_pdf_documents(
    page: Any,
    conn: sqlite3.Connection,
    page_id: int,
    scan_id: int,
    output_dir: Path | str,
    authorized: set[str],
    assessment: Any = None,
    timings: Any = None,
    allowed_document_hosts: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Scan active page for linked/embedded PDF documents, audit them, and record results."""
    from ..crawler.document_targets import PDF_TYPES, pdf_target_url
    from ._common import persist_result

    host_url = str(getattr(page, "url", ""))
    host_lang = "en"
    with contextlib.suppress(Exception):
        host_lang = str(page.evaluate("() => document.documentElement.lang || 'en'"))

    pdf_elements: list[dict[str, Any]] = []
    with contextlib.suppress(Exception):
        pdf_elements = (
            page.evaluate(
                r"""() => {
              const items = [];
              document.querySelectorAll('iframe,object,embed').forEach(f => {
                const src = f.getAttribute(f.tagName === 'OBJECT' ? 'data' : 'src') || '';
                const title = f.getAttribute('title') || '';
                if (src) items.push({ type: 'iframe', src: src, title: title,
                  mime: f.getAttribute('type') || '' });
              });
              document.querySelectorAll('a[href]').forEach(a => {
                const href = a.getAttribute('href') || a.href || '';
                if (href && (href.toLowerCase().includes('docsend.com/') ||
                             href.toLowerCase().includes('.pdf') ||
                             /application\/(x-)?pdf/i.test(a.getAttribute('type') || '') ||
                             /\.pdf$/i.test(a.getAttribute('download') || '') ||
                             /\bpdf\b/i.test(a.textContent || ''))) {
                  items.push({ type: 'link', src: href, text: (a.textContent || '').trim(),
                    mime: a.getAttribute('type') || '', download: a.getAttribute('download') || '',
                    pdfLabel: /\bpdf\b/i.test(a.textContent || '') });
                }
              });
              return items;
            }"""
            )
            or []
        )

    # Ensure embedded PDF detected by render quality assessment is included
    if assessment and getattr(assessment, "has_embedded_pdf", False):
        emb_url = getattr(assessment, "embedded_pdf_url", "")
        if emb_url and not any(it.get("src") == emb_url for it in pdf_elements):
            pdf_elements.append({"type": "iframe", "src": emb_url, "title": ""})

    has_download_link = any(
        it.get("type") == "link" or ".pdf" in str(it.get("src") or "").lower()
        for it in pdf_elements
    )

    all_findings: list[dict[str, Any]] = []

    for elem in pdf_elements:
        elem_src = str(elem.get("src") or "").strip()
        if not elem_src:
            continue

        # 1. Embedded viewer controls check (toolbar=0/navpanes=0)
        if elem.get("type") == "iframe":
            viewer_findings = check_embedded_viewer(
                iframe_src=elem_src,
                iframe_title=str(elem.get("title") or ""),
                host_page_url=host_url,
                has_download_link=has_download_link,
            )
            for vf in viewer_findings:
                persist_result(
                    conn,
                    page_id,
                    rule_id=vf["rule_id"],
                    result=vf["result"],
                    selector=vf.get("selector", "iframe"),
                    criterion=vf["criterion"],
                    dom_snippet=(
                        f'<iframe src="{sanitize_url(elem_src)}" title="{elem.get("title", "")}">'
                    ),
                    detail=vf,
                )
                all_findings.append(vf)

        # 2. Resolve explicit PDF links, typed downloads and viewer file queries.
        # Relative viewer query values resolve against the viewer, not the host page.
        declared_pdf = (
            str(elem.get("mime") or "").lower() in PDF_TYPES
            or str(elem.get("download") or "").lower().endswith(".pdf")
            or bool(elem.get("pdfLabel"))
            or 'docsend.com/' in elem_src.lower()
        )
        target_src = pdf_target_url(elem_src, host_url, declared_pdf=declared_pdf)
        if not target_src:
            continue

        full_pdf_url = urllib.parse.urljoin(host_url, target_src)
        clean_pdf_url = sanitize_url(full_pdf_url)
        resource_key = hashlib.sha256(
            urllib.parse.urldefrag(full_pdf_url)[0].encode()
        ).hexdigest()
        prior_result: dict[str, Any] | None = None
        prior_id: int | None = None
        for previous in conn.execute(
            "SELECT id, raw_details FROM document_audits WHERE scan_id = ? AND url = ?",
            (scan_id, clean_pdf_url),
        ):
            with contextlib.suppress(ValueError, TypeError):
                candidate = json.loads(previous["raw_details"] or "{}")
                if candidate.get("summary", {}).get("resource_key") == resource_key:
                    prior_result = candidate
                    prior_id = int(previous["id"])
                    break
        if prior_result is not None:
            prior_summary = prior_result["summary"]
            prior_pages = set(prior_summary.get("host_page_ids") or [])
            if page_id in prior_pages:
                continue
            prior_summary["host_page_ids"] = sorted(prior_pages | {page_id})
            prior_summary["host_page_urls"] = sorted(
                set(prior_summary.get("host_page_urls") or []) | {sanitize_url(host_url)}
            )
            conn.execute("UPDATE document_audits SET raw_details = ? WHERE id = ?",
                         (json.dumps(prior_result), prior_id))
            conn.commit()

        # Extract display title fallback from element or host page URL
        display_title = (elem.get("title") or elem.get("text") or "").strip()
        if not display_title or display_title.lower().endswith(".pdf"):
            host_parsed = urllib.parse.urlparse(host_url)
            host_qs = urllib.parse.parse_qs(host_parsed.query)
            if "title" in host_qs and host_qs["title"]:
                display_title = urllib.parse.unquote_plus(host_qs["title"][0]).strip()

        pdf_audit_res = prior_result or download_and_audit_pdf(
            full_pdf_url,
            authorized,
            host_page_url=host_url,
            host_page_lang=host_lang,
            has_navigation=has_download_link,
            page=page,
            allowed_document_hosts=allowed_document_hosts,
        )
        summary = pdf_audit_res.get("summary", {})
        if summary and prior_result is None:
            summary["host_page_ids"] = [page_id]
            final_title = display_title or summary.get("title") or summary.get("file_name", "")
            if summary.get("title") and not summary.get("title").lower().endswith(".pdf"):
                final_title = summary["title"]
            summary["display_title"] = final_title
            conn.execute(
                """
                INSERT INTO document_audits (
                    scan_id, page_id, url, file_name, title, page_count, file_size_bytes,
                    is_tagged, has_struct_tree, has_title, display_doc_title,
                    catalog_lang, detected_lang, lang_match, is_image_only,
                    has_alt_tags, forms_have_tooltips, has_bookmarks, accessibility_permission,
                    raw_details
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    scan_id,
                    page_id,
                    summary["url"],
                    summary.get("file_name", ""),
                    final_title,
                    summary.get("page_count", 0),
                    summary.get("file_size_bytes", 0),
                    1 if summary.get("is_tagged") else 0,
                    1 if summary.get("has_struct_tree") else 0,
                    1 if summary.get("has_title") else 0,
                    1 if summary.get("display_doc_title") else 0,
                    summary.get("catalog_lang", ""),
                    summary.get("detected_lang", ""),
                    1 if summary.get("lang_match") else 0,
                    1 if summary.get("is_image_only") else 0,
                    1 if summary.get("has_alt_tags") else 0,
                    1 if summary.get("forms_have_tooltips") else 0,
                    1 if summary.get("has_bookmarks") else 0,
                    1 if summary.get("accessibility_permission") else 0,
                    json.dumps(pdf_audit_res),
                ),
            )
            conn.commit()

        for pf in pdf_audit_res.get("findings", []):
            pf = {
                **pf, "document_resource_key": summary.get("resource_key"),
                "document_url": summary.get("url"), "document_count": 1,
            }
            persist_result(
                conn,
                page_id,
                rule_id=pf["rule_id"],
                result=pf["result"],
                selector=pf.get("selector", "document:root"),
                criterion=pf["criterion"],
                dom_snippet=f"PDF Document: {summary.get('file_name', 'document.pdf')}",
                detail=pf,
            )
            all_findings.append(pf)

    return all_findings


def audit_discovered_pdf_documents(
    context: Any,
    page_urls: list[str],
    scan_id: int,
    conn: sqlite3.Connection,
    output_dir: Path | str,
    authorized: set[str],
    timings: Any = None,
    allowed_document_hosts: list[str] | None = None,
) -> int:
    """Enumerate every distinct PDF across all discovered pages (including template-skipped pages)
    and ensure each distinct PDF is audited once.
    """
    if not page_urls or not context:
        return 0

    rows = conn.execute(
        "SELECT id, url, status FROM pages WHERE scan_id = ?",
        (scan_id,),
    ).fetchall()
    pages_by_url = {r["url"]: r for r in rows}

    audited_count = 0
    for u in page_urls:
        p_row = pages_by_url.get(u)
        if not p_row:
            continue
        p_status = str(p_row["status"] or "").lower()
        if p_status != "skipped_template_cluster":
            continue

        page_id = p_row["id"]
        try:
            p = context.new_page()
            p.goto(u, wait_until="networkidle", timeout=12000)
            audit_page_pdf_documents(
                page=p,
                conn=conn,
                page_id=page_id,
                scan_id=scan_id,
                output_dir=output_dir,
                authorized=authorized,
                timings=timings,
                allowed_document_hosts=allowed_document_hosts,
            )
            audited_count += 1
        except Exception as exc:
            LOGGER.debug("Could not inspect skipped page for documents %s: %s", u, exc)
        finally:
            with contextlib.suppress(Exception):
                p.close()

    # Consolidate and group PDF findings across the scan
    group_pdf_findings(conn, scan_id)
    for summary_line in summarize_third_party_pdf_skips(conn, scan_id):
        LOGGER.info(summary_line)
    return audited_count


def summarize_third_party_pdf_skips(conn: sqlite3.Connection, scan_id: int) -> list[str]:
    """Aggregate third-party PDF viewer skips by domain into concise summary lines."""
    rows = conn.execute(
        "SELECT url, raw_details FROM document_audits WHERE scan_id = ? ORDER BY id",
        (scan_id,),
    ).fetchall()
    counts_by_domain: dict[str, int] = {}
    for row in rows:
        raw_str = row["raw_details"] if hasattr(row, "keys") else row[1]
        if not raw_str:
            continue
        try:
            summary = json.loads(raw_str).get("summary", {})
        except Exception:
            continue
        err = str(summary.get("error") or "")
        if (
            summary.get("retrieval_status") == "NOT_RETRIEVABLE"
            and "third-party viewer" in err.lower()
        ):
            url = str(summary.get("url") or (row["url"] if hasattr(row, "keys") else row[0]) or "")
            domain = urllib.parse.urlparse(url).netloc.lower() or "unknown"
            counts_by_domain[domain] = counts_by_domain.get(domain, 0) + 1
    lines: list[str] = []
    for domain, count in sorted(counts_by_domain.items()):
        noun = "link" if count == 1 else "links"
        lines.append(
            f"documents: skipped {count} third-party viewer {noun} ({domain}) — "
            "raw PDF link required"
        )
    return lines


def group_pdf_findings(conn: sqlite3.Connection, scan_id: int) -> None:
    """Consolidate repetitive PDF findings into single grouped findings with affected file lists.

    e.g. 'N of 16 PDFs have no document language' (SC 3.1.1)
         'N of 16 PDFs lack document title or DisplayDocTitle' (SC 2.4.2)
         'N of 16 PDFs are untagged' (SC 1.3.1)
    """
    from ..db import repo
    from ..decision.lifecycle import get_finding_lifecycle
    from ..decision.occurrences import (
        observed_occurrence_summary,
        record_finding_occurrences,
        transfer_finding_occurrences,
    )

    scan = conn.execute("SELECT status FROM scans WHERE id = ?", (scan_id,)).fetchone()
    latest = conn.execute("SELECT MAX(id) FROM scans").fetchone()[0]
    if not scan or latest != scan_id or str(scan["status"]).lower() not in {
        "pending", "running", "in_progress",
    }:
        return

    doc_rows = conn.execute(
        "SELECT * FROM document_audits WHERE scan_id = ? ORDER BY id",
        (scan_id,),
    ).fetchall()
    total_docs = len(doc_rows)
    if total_docs <= 1:
        return

    parsed_docs: list[dict[str, Any]] = []
    for r in doc_rows:
        d = dict(r)
        raw_res: dict[str, Any] = {}
        if d.get("raw_details"):
            with contextlib.suppress(Exception):
                raw_res = json.loads(d["raw_details"])
        d["raw"] = raw_res
        d["findings"] = raw_res.get("findings", [])
        parsed_docs.append(d)

    rules_to_group = [
        ("pdf-lang", "3.1.1", "HIGH", "HIGH"),
        ("pdf-title", "2.4.2", "MEDIUM", "MEDIUM"),
        ("pdf-tagged", "1.3.1", "HIGH", "HIGH"),
        ("pdf-image-only", "1.1.1", "CRITICAL", "URGENT"),
        ("pdf-form-tooltips", "4.1.2", "HIGH", "HIGH"),
        ("pdf-bookmarks", "2.4.5", "MEDIUM", "P4"),
        ("pdf-embedded-lang-parts", "3.1.2", "MEDIUM", "MEDIUM"),
    ]

    for rule_id, criterion, default_sev, default_prio in rules_to_group:
        affected_docs: list[dict[str, Any]] = []
        is_review_rule = rule_id in {"pdf-embedded-lang-parts", "pdf-bookmarks"}
        target_result = "NEEDS_REVIEW" if is_review_rule else "FAIL"

        for pd in parsed_docs:
            # Only consider successfully fetched documents
            if (pd.get("file_size_bytes") or 0) <= 0:
                continue
            summary_info = pd.get("raw", {}).get("summary", {})
            if summary_info.get("status") == "NOT_TESTED":
                continue

            has_matched = any(
                f.get("rule_id") == rule_id and f.get("result") == target_result
                for f in pd["findings"]
            )
            if rule_id == "pdf-tagged" and pd.get("is_tagged"):
                has_matched = False
            is_tag_fail = rule_id == "pdf-tagged" and not pd.get("is_tagged")
            is_title_fail = rule_id == "pdf-title" and (
                not pd.get("has_title") or not pd.get("display_doc_title")
            )
            is_lang_fail = rule_id == "pdf-lang" and (
                not pd.get("catalog_lang") or not pd.get("lang_match")
            )
            if has_matched or is_tag_fail or is_title_fail or is_lang_fail:
                affected_docs.append(pd)

        count = len(affected_docs)
        if count == 0:
            continue

        if rule_id == "pdf-lang":
            title = f"{count} of {total_docs} PDFs have no document language"
            desc = (
                f"{count} of {total_docs} PDF documents do not specify a valid natural language "
                "in the document catalog (/Lang) or contain language mismatches. Assistive "
                "technologies cannot determine pronunciation rules.\n\nAffected documents:\n"
                + "\n".join(f"- {d.get('file_name', 'document.pdf')}" for d in affected_docs)
            )
            recomm = (
                "Specify the BCP-47 language code in the document catalog (/Lang) for all "
                "documents (technique PDF16)."
            )
        elif rule_id == "pdf-title":
            title = f"{count} of {total_docs} PDFs lack document title or DisplayDocTitle"
            desc = (
                f"{count} of {total_docs} PDF documents lack descriptive /Title metadata or "
                "/ViewerPreferences DisplayDocTitle is disabled. WCAG 2.4.2 requires a descriptive "
                "document title displayed in the window or tab header.\n\nAffected documents:\n"
                + "\n".join(f"- {d.get('file_name', 'document.pdf')}" for d in affected_docs)
            )
            recomm = (
                "Specify a descriptive title in document metadata and set "
                "/ViewerPreferences << /DisplayDocTitle true >> (technique PDF18)."
            )
        elif rule_id == "pdf-tagged":
            title = f"{count} of {total_docs} PDFs are untagged"
            desc = (
                f"{count} of {total_docs} PDF documents lack structural tagging (/MarkInfo "
                "/Marked true or /StructTreeRoot). Without tags, screen readers cannot navigate "
                "headings, lists, tables, or read content in logical reading order.\n\n"
                "Affected documents:\n"
                + "\n".join(f"- {d.get('file_name', 'document.pdf')}" for d in affected_docs)
            )
            recomm = (
                "Export documents as Tagged PDF (PDF/UA or WCAG technique PDF9) to embed "
                "headings, reading order, and document semantics."
            )
        elif rule_id == "pdf-image-only":
            title = f"{count} of {total_docs} PDFs are image-only scans without text layer"
            desc = (
                f"{count} of {total_docs} PDF documents contain no extractable text layer.\n\n"
                "Affected documents:\n"
                + "\n".join(f"- {d.get('file_name', 'document.pdf')}" for d in affected_docs)
            )
            recomm = "Apply OCR to generate a selectable text layer (technique PDF7)."
        elif rule_id == "pdf-form-tooltips":
            title = f"{count} of {total_docs} PDFs have form fields missing tooltips (/TU)"
            desc = (
                f"{count} of {total_docs} PDF documents contain interactive form fields "
                "lacking /TU.\n\nAffected documents:\n"
                + "\n".join(f"- {d.get('file_name', 'document.pdf')}" for d in affected_docs)
            )
            recomm = (
                "Provide a concise, descriptive tooltip (/TU entry) for each form field "
                "(technique PDF12)."
            )
        elif rule_id == "pdf-bookmarks":
            title = f"{count} of {total_docs} large PDFs lack bookmarks (REVIEW)"
            desc = (
                f"{count} of {total_docs} PDF documents exceed 20 pages but lack bookmarks.\n\n"
                "Affected documents:\n"
                + "\n".join(f"- {d.get('file_name', 'document.pdf')}" for d in affected_docs)
            )
            recomm = (
                "Generate a hierarchy of bookmarks matching document headings (technique PDF2)."
            )
        elif rule_id == "pdf-embedded-lang-parts":
            title = (
                f"{count} of {total_docs} PDFs have embedded Hindi/Marathi content on English pages"
            )
            desc = (
                f"{count} of {total_docs} PDF documents contain Hindi/Marathi content embedded "
                "in an English host site, requiring review of language switching.\n\n"
                "Affected documents:\n"
                + "\n".join(f"- {d.get('file_name', 'document.pdf')}" for d in affected_docs)
            )
            recomm = "Ensure embedding links/iframes specify hreflang='hi' or hreflang='mr'."
        else:
            continue

        # Collect affected URLs including host pages and cluster URLs
        counts = compute_pdf_document_counts(affected_docs)
        affected_url_set: set[str] = set(counts["unique_host_pages"])

        affected_urls = sorted(affected_url_set)
        final_count = counts["document_count"]
        host_count = counts["host_page_count"]
        title = title.replace(
            f"{count} of {total_docs} PDFs",
            f"{count} of {total_docs} documents",
        )
        if rule_id == "pdf-tagged":
            title = f"{count} of {total_docs} documents untagged"
            if host_count:
                title += f" (hosted on {host_count} pages)"
        elif rule_id == "pdf-lang":
            title = f"{count} of {total_docs} documents have no document language"
            if host_count:
                title += f" (hosted on {host_count} pages)"
        elif host_count:
            title = f"{title} (hosted on {host_count} pages)"
        count_suffix = (
            f" Affects {count} unique documents, {host_count} unique host pages."
        )
        full_desc = f"{desc}{count_suffix}"

        # Replace only compatible current-scan representatives, preserving provenance first.
        original_findings = conn.execute(
            """
            SELECT f.* FROM findings f
            LEFT JOIN check_results cr ON f.check_result_id = cr.id
            LEFT JOIN pages p ON cr.page_id = p.id
            LEFT JOIN scan_check_results scr ON f.scan_check_result_id = scr.id
            WHERE (p.scan_id = ? OR scr.scan_id = ?) AND f.rule_id = ?
            """,
            (scan_id, scan_id, rule_id),
        ).fetchall()
        state = get_finding_lifecycle(original_findings[0]) if original_findings else {
            "finding_status": "OPEN" if target_result == "FAIL" else "NEEDS_REVIEW",
            "remediation_status": "SUGGESTED", "verification_status": "NOT_VERIFIED",
        }
        keys = ("finding_status", "remediation_status", "verification_status")
        if any(tuple(get_finding_lifecycle(row)[key] for key in keys)
               != tuple(state[key] for key in keys) for row in original_findings):
            continue
        if state["remediation_status"] not in {"NOT_STARTED", "SUGGESTED"}:
            continue

        first_cr = conn.execute(
            """
            SELECT cr.id FROM check_results cr
            JOIN pages p ON p.id = cr.page_id
            WHERE p.scan_id = ? AND cr.rule_id = ? AND cr.result = ?
            LIMIT 1
            """,
            (scan_id, rule_id, target_result),
        ).fetchone()
        cr_id = first_cr["id"] if first_cr else None
        fp = f"pdf-group::{rule_id}::{scan_id}"

        grouped_id = repo.add_finding(
            conn,
            fingerprint=fp,
            title=title,
            check_result_id=cr_id,
            description=full_desc,
            recommendation=recomm,
            public_id=f"F-{rule_id.upper()}-GROUPED",
            wcag_criterion=criterion,
            severity=default_sev,
            priority=default_prio,
            status="OPEN" if target_result == "FAIL" else "NEEDS_REVIEW",
            finding_status=state["finding_status"],
            remediation_status=state["remediation_status"],
            verification_status=state["verification_status"],
            record_occurrence=False,
            rule_id=rule_id,
            occurrence_count=final_count,
            affected_urls=json.dumps(affected_urls),
            dom_snippet=(
                f"PDF Documents ({count} of {total_docs} affected; "
                f"{host_count} host pages)"
            ),
        )
        original_ids = [int(row["id"]) for row in original_findings]
        transfer_finding_occurrences(
            conn, original_ids, grouped_id,
            reason=("Consolidated PDF rule representatives while preserving measured host "
                    "references, source IDs, evidence, lifecycle and verification history."),
        )
        recorded_checks = {row[0] for row in conn.execute(
            "SELECT check_result_id FROM finding_occurrences WHERE finding_id = ?", (grouped_id,)
        )}
        for check in conn.execute(
            "SELECT cr.*, p.url AS page_url FROM check_results cr JOIN pages p ON p.id=cr.page_id "
            "WHERE p.scan_id=? AND cr.rule_id=? AND cr.result=?",
            (scan_id, rule_id, target_result),
        ).fetchall():
            if check["id"] in recorded_checks:
                continue
            try:
                detail = json.loads(check["detail"] or "{}")
            except (TypeError, ValueError):
                detail = {}
            evidence_id = repo.add_evidence(
                conn, finding_id=grouped_id, page_id=check["page_id"],
                evidence_type="check_detail", content=check["detail"],
            )
            record_finding_occurrences(
                conn, grouped_id, check_result_id=check["id"], page_id=check["page_id"],
                page_url=check["page_url"], selector=detail.get("selector") or "document:root",
                html=detail.get("html") or "", detail=detail, evidence_ids=[evidence_id],
            )
        if original_ids:
            placeholders = ",".join("?" for _ in original_ids)
            conn.execute(f"DELETE FROM findings WHERE id IN ({placeholders})", original_ids)
        measured_count, measured_urls = observed_occurrence_summary(conn, grouped_id)
        conn.execute(
            "UPDATE findings SET occurrence_count = ?, affected_urls = ? WHERE id = ?",
            (measured_count, json.dumps(measured_urls or affected_urls), grouped_id),
        )
        conn.commit()
