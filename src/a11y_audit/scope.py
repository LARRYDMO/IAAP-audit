"""Audit scope and user journey definitions for journey-scoped pre-audits."""

from __future__ import annotations

import fnmatch
import json
import logging
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import yaml

LOGGER = logging.getLogger(__name__)

PRIORITY_RANKS: dict[str, int] = {
    "critical": 0,
    "high": 1,
    "normal": 2,
    "unscoped": 3,
}

SHARED_COMPONENT_SELECTORS: tuple[str, ...] = (
    "header",
    "footer",
    "nav",
    "[role='banner']",
    "[role='contentinfo']",
    "#header",
    "#footer",
    ".header",
    ".footer",
    ".navbar",
    ".site-header",
    ".site-footer",
    ".main-nav",
    ".global-nav",
)

PRIORITY_LEVELS: tuple[str, ...] = ("P4", "P3", "P2", "P1")


class _ContentSignals(HTMLParser):
    """Extract authored headings/link text and destinations, without executing markup."""

    def __init__(self) -> None:
        super().__init__()
        self.signals: list[dict[str, str]] = []
        self.active: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in {"h1", "h2", "h3", "h4", "a"}:
            self.active.append(tag)
            if tag == "a":
                href = dict(attrs).get("href") or ""
                if href:
                    self.signals.append({"kind": "link_destination", "value": href})

    def handle_endtag(self, tag):
        if tag in self.active:
            self.active.remove(tag)

    def handle_data(self, data):
        if self.active and data.strip():
            self.signals.append({"kind": "content_text", "value": data.strip()[:500]})


@dataclass
class Journey:
    """A journey through the site representing a distinct user task or goal."""

    name: str
    priority: str = "normal"  # "critical", "high", "normal"
    url_patterns: list[str] = field(default_factory=list)
    selectors: list[str] = field(default_factory=list)
    documents: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        p = str(self.priority).strip().lower()
        if p not in ("critical", "high", "normal"):
            p = "normal"
        self.priority = p
        self.url_patterns = [str(pat).strip() for pat in self.url_patterns if str(pat).strip()]
        self.selectors = [str(sel).strip() for sel in self.selectors if str(sel).strip()]
        self.documents = [str(doc).strip() for doc in self.documents if str(doc).strip()]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "priority": self.priority,
            "url_patterns": self.url_patterns,
            "selectors": self.selectors,
            "documents": self.documents,
        }


def _matches_any_pattern(value: str, patterns: list[str]) -> bool:
    """Check if value matches any pattern via glob, regex, or substring."""
    if not value or not patterns:
        return False
    val_lower = value.lower()
    for pat in patterns:
        pat_lower = pat.lower()
        if fnmatch.fnmatch(val_lower, pat_lower):
            return True
        if pat_lower in val_lower:
            return True
        try:
            if re.search(pat, value, re.IGNORECASE):
                return True
        except re.error:
            pass
    return False


def _matches_selector_pattern(value: str, patterns: list[str]) -> bool:
    """Match literal CSS fragments without treating attributes as regex/glob syntax."""
    for pattern in patterns:
        if not value or not pattern:
            continue
        before = r"(?<![\w-])" if pattern[0].isalnum() else ""
        after = r"(?![\w-])" if pattern[-1].isalnum() else ""
        if re.search(before + re.escape(pattern) + after, value, re.IGNORECASE):
            return True
    return False


@dataclass
class ScopeProfile:
    """Profile containing journey definitions for a pre-audit."""

    journeys: list[Journey] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ScopeProfile:
        journeys_raw = data.get("journeys", [])
        journeys = []
        for j in journeys_raw:
            if isinstance(j, dict) and j.get("name"):
                journeys.append(
                    Journey(
                        name=str(j["name"]),
                        priority=str(j.get("priority", "normal")),
                        url_patterns=list(j.get("url_patterns") or []),
                        selectors=list(j.get("selectors") or []),
                        documents=list(j.get("documents") or []),
                    )
                )
        return cls(journeys=journeys)

    @classmethod
    def load(cls, path_or_str: str | Path) -> ScopeProfile:
        path = Path(path_or_str)
        content = path.read_text(encoding="utf-8") if path.is_file() else str(path_or_str)

        try:
            data = yaml.safe_load(content)
            if isinstance(data, dict):
                return cls.from_dict(data)
        except Exception:
            pass

        try:
            data = json.loads(content)
            if isinstance(data, dict):
                return cls.from_dict(data)
        except Exception as exc:
            raise ValueError(f"Could not parse scope profile from {path_or_str}: {exc}") from exc

        return cls(journeys=[])

    def to_dict(self) -> dict[str, Any]:
        return {"journeys": [j.to_dict() for j in self.journeys]}

    def to_yaml(self) -> str:
        return yaml.dump(self.to_dict(), sort_keys=False, indent=2)

    def is_shared_component(self, selector: str = "", component_id: str = "") -> bool:
        """Check if an element or component is part of a shared header/footer/navigation."""
        cid = (component_id or "").lower()
        if _matches_selector_pattern(cid, ["header", "footer", "nav", "banner", "contentinfo"]):
            return True
        sel = (selector or "").lower()
        if not sel:
            return False
        return _matches_selector_pattern(sel, list(SHARED_COMPONENT_SELECTORS))

    def match_page(self, url: str, title: str = "", html: str = "") -> list[str]:
        """Return names of journeys that match the given page URL or content."""
        parser = _ContentSignals()
        parser.feed(html)
        return list(dict.fromkeys(item["journey"] for item in self.match_page_signals(
            url, title, parser.signals
        )))

    def match_page_signals(
        self, url: str, title: str = "", signals: list[dict[str, str]] | None = None,
    ) -> list[dict[str, str]]:
        """Return each matched journey with the exact observed signal that justified it."""
        from urllib.parse import urlparse

        parsed_path = (urlparse(url).path or "/").lower()
        is_bio_page = "/people/" in parsed_path and parsed_path.rstrip("/") != "/people"

        def _is_strong(sig: dict[str, str]) -> bool:
            kind = str(sig.get("kind") or "")
            val = str(sig.get("value") or "").lower()
            if kind in ("url", "title", "form"):
                return True
            if kind == "link_destination":
                return (
                    ".pdf" in val
                    or ".doc" in val
                    or val.startswith("mailto:")
                )
            return False

        matched: list[dict[str, str]] = []
        for j in self.journeys:
            candidates = [{"kind": "url", "value": url}, {"kind": "title", "value": title}]
            candidates.extend(signals or [])
            patterns = j.url_patterns + j.documents
            if "grievance" in j.name.lower():
                patterns += ["*grievance*", "*complaint*", "*escalation*", "*investor*charter*"]

            strong_hits: list[dict[str, str]] = []
            weak_hits: list[dict[str, str]] = []
            seen_weak: set[str] = set()
            for signal in candidates:
                val = str(signal.get("value") or "")
                if not _matches_any_pattern(val, patterns):
                    continue
                if _is_strong(signal):
                    strong_hits.append(signal)
                    break
                if not is_bio_page:
                    key = f"{signal.get('kind')}:{val[:120].lower()}"
                    if key not in seen_weak:
                        seen_weak.add(key)
                        weak_hits.append(signal)

            chosen = (
                strong_hits[0]
                if strong_hits
                else (weak_hits[0] if len(weak_hits) >= 2 else None)
            )
            if chosen is not None:
                matched.append({
                    "journey": j.name,
                    "signal": str(chosen.get("kind")),
                    "value": str(chosen.get("value") or "")[:500],
                })
        return matched

    def match_document(self, url_or_filename: str) -> list[str]:
        """Return names of journeys that match the given document URL or filename."""
        matched: list[str] = []
        for j in self.journeys:
            if _matches_any_pattern(url_or_filename, j.documents) or _matches_any_pattern(
                url_or_filename, j.url_patterns
            ):
                matched.append(j.name)
        return matched

    def match_component(
        self,
        selector: str = "",
        component_id: str = "",
        page_url: str = "",
        page_journeys: list[str] | None = None,
    ) -> list[str]:
        """Tag component with journeys it belongs to.

        Shared components (header, footer, nav) belong to all active journeys.
        """
        if self.is_shared_component(selector, component_id):
            return [j.name for j in self.journeys]

        matched: list[str] = []
        for j in self.journeys:
            if selector and _matches_selector_pattern(selector, j.selectors):
                matched.append(j.name)

        if not matched and page_journeys:
            matched.extend(page_journeys)
        elif not matched and page_url:
            matched.extend(self.match_page(page_url))

        # Deduplicate preserving order
        seen: set[str] = set()
        res = []
        for name in matched:
            if name not in seen:
                seen.add(name)
                res.append(name)
        return res

    def get_journey(self, name: str) -> Journey | None:
        for j in self.journeys:
            if j.name.lower() == name.lower():
                return j
        return None

    def highest_priority(self, journey_names: list[str]) -> str:
        """Return highest priority among the given journey names."""
        best_prio = "unscoped"
        best_rank = 3
        for name in journey_names:
            j = self.get_journey(name)
            if j:
                rank = PRIORITY_RANKS.get(j.priority, 2)
                if rank < best_rank:
                    best_rank = rank
                    best_prio = j.priority
        return best_prio


def adjust_priority_for_scope(
    base_priority: str,
    in_scope: bool,
    journey_names: list[str],
    profile: ScopeProfile | None = None,
    is_decorative: bool = False,
) -> str:
    """Compute adjusted remediation priority based on journey priority and rubric.

    Rule:
    - A critical-journey finding is raised one level (e.g. P4->P3, P3->P2, P2->P1).
    - An unscoped decorative finding is lowered one level (never below P4).
    """
    prio = str(base_priority or "P4").upper()
    if prio not in PRIORITY_LEVELS:
        prio = "P4"

    curr_idx = PRIORITY_LEVELS.index(prio)

    if in_scope and profile is not None:
        highest = profile.highest_priority(journey_names)
        if highest == "critical":
            # Raise one level (move towards P1)
            new_idx = min(len(PRIORITY_LEVELS) - 1, curr_idx + 1)
            return PRIORITY_LEVELS[new_idx]
    elif not in_scope and is_decorative:
        # Lower one level (never below P4)
        new_idx = max(0, curr_idx - 1)
        return PRIORITY_LEVELS[new_idx]

    return prio


def is_finding_decorative(finding: dict[str, Any]) -> bool:
    """Determine whether a finding concerns purely decorative or exempt content."""
    if finding.get("triage_verdict") == "DECORATIVE":
        return True

    rule_id = str(finding.get("rule_id") or "").lower()
    if "decorative" in rule_id:
        return True

    desc = (
        str(finding.get("description") or "") + " " + str(finding.get("title") or "")
    ).lower()
    dec_keywords = (
        "purely decorative",
        "decorative image",
        "decorative text",
        "exempt from 1.4.3",
    )
    if any(k in desc for k in dec_keywords):
        return True

    detail = finding.get("detail")
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except Exception:
            detail = {}
    return bool(
        isinstance(detail, dict)
        and (
            detail.get("is_decorative")
            or detail.get("text_classification") == "decorative"
            or detail.get("alt_status") == "decorative"
        )
    )


def derive_draft_scope(
    pages: list[dict[str, Any]] | None = None,
    documents: list[dict[str, Any]] | None = None,
    links: list[str] | None = None,
) -> ScopeProfile:
    """Derive a draft scope profile from pages, links, forms, and documents.

    Keywords:
    - Policy/Disclosures: terms, policy, privacy, disclosure, disclaimer
    - Grievance: grievance, redressal, ombudsman, complaint, nodal
    - Contact: contact, support, help, reach-us, locate-us, branch
    - Forms: apply, enquire, enquiry, form, register, loan, lead, calculator
    - Financial reporting: financial, investor, annual-report, results, risk, liquidity
    """
    pages = pages or []
    documents = documents or []
    links = links or []

    policy_urls = ["*policy*", "*disclosure*", "*terms*", "*privacy*", "*disclaimer*"]
    policy_docs = ["*policy*", "*disclosure*", "*terms*", "*privacy*"]

    grievance_urls = ["*grievance*", "*redressal*", "*ombudsman*", "*complaint*", "*nodal*"]
    grievance_docs = ["*grievance*", "*redressal*", "*ombudsman*", "*complaint*",
                      "*escalation*", "*investor*charter*"]

    contact_urls = ["*contact*", "*support*", "*help*", "*reach-us*", "*branches*"]

    apply_urls = ["*apply*", "*enquire*", "*enquiry*", "*form*", "*register*", "*loan*"]
    apply_selectors = ["form", "input", "select", "textarea"]

    financial_urls = [
        "*financial*",
        "*investor*",
        "*annual-report*",
        "*results*",
        "*liquidity*",
        "*risk*",
    ]
    financial_docs = ["*annual*", "*financial*", "*liquidity*", "*risk*", "*report*"]

    # Check for specific pages containing forms or specific titles
    for p in pages:
        url = str(p.get("url") or "")
        has_form = p.get("has_form") or "<form" in str(p.get("html") or "")
        if has_form and url and url not in apply_urls:
            apply_urls.append(url)

    journeys = [
        Journey(
            name="Read policies and disclosures",
            priority="critical",
            url_patterns=policy_urls,
            selectors=[".policy-content", "article.policy", "[data-journey='policy']"],
            documents=policy_docs,
        ),
        Journey(
            name="Grievance redressal",
            priority="critical",
            url_patterns=grievance_urls,
            selectors=[".grievance-form", "[data-journey='grievance']"],
            documents=grievance_docs,
        ),
        Journey(
            name="Contact and support",
            priority="high",
            url_patterns=contact_urls,
            selectors=[".contact-info", "[data-journey='contact']"],
            documents=[],
        ),
        Journey(
            name="Apply or enquire (forms)",
            priority="high",
            url_patterns=apply_urls,
            selectors=apply_selectors,
            documents=[],
        ),
        Journey(
            name="Financial reporting",
            priority="normal",
            url_patterns=financial_urls,
            selectors=[".financial-reports", "[data-journey='financial']"],
            documents=financial_docs,
        ),
    ]

    return ScopeProfile(journeys=journeys)


def apply_scope_to_scan(
    conn: Any,
    scan_id: int,
    profile: ScopeProfile,
) -> dict[str, Any]:
    """Tag pages, documents, and findings for a scan with their matching journeys.

    Adjusts finding priorities based on journey priority and decorative status.
    Returns summary metrics of the scoped scan.
    """
    # 0. Store scope profile in scan's config_json so it persists
    scan_row = conn.execute("SELECT config_json FROM scans WHERE id = ?", (scan_id,)).fetchone()
    if scan_row:
        try:
            cfg = json.loads(scan_row["config_json"] or "{}")
        except Exception:
            cfg = {}
        cfg["scope"] = profile.to_dict()
        conn.execute("UPDATE scans SET config_json = ? WHERE id = ?", (json.dumps(cfg), scan_id))

    # 1. Tag pages
    page_rows = conn.execute(
        "SELECT id, url, title FROM pages WHERE scan_id = ?", (scan_id,)
    ).fetchall()

    page_journey_map: dict[int, list[str]] = {}
    for p in page_rows:
        pid = p["id"]
        url = str(p["url"] or "")
        title = str(p["title"] or "")
        discovered = cfg.get('discovered_page_content', {}).get(url, {})
        signals = discovered.get('content_signals', [])
        title = title or discovered.get('title', '')
        shape_row = conn.execute(
            "SELECT content FROM evidence WHERE page_id=? AND evidence_type='page_shape' "
            "ORDER BY id DESC LIMIT 1", (pid,),
        ).fetchone()
        if shape_row:
            try:
                signals = json.loads(shape_row[0]).get("content_signals") or signals
            except (TypeError, ValueError, AttributeError):
                signals = []
        matches = profile.match_page_signals(url, title, signals)
        matched = list(dict.fromkeys(item["journey"] for item in matches))
        conn.execute("INSERT INTO evidence(page_id,evidence_type,content) VALUES(?,?,?)",
                     (pid, "journey_matches", json.dumps(matches)))
        page_journey_map[pid] = matched
        in_scope = 1 if matched else 0
        conn.execute(
            "UPDATE pages SET in_scope = ?, journeys = ? WHERE id = ?",
            (in_scope, json.dumps(matched), pid),
        )

    # 2. Tag document audits
    doc_rows = conn.execute(
        "SELECT id, page_id, url, file_name, title FROM document_audits WHERE scan_id = ?",
        (scan_id,),
    ).fetchall()

    for d in doc_rows:
        did = d["id"]
        d_url = str(d["url"] or "")
        fname = str(d["file_name"] or "")
        d_title = str(d["title"] or "")
        matched = profile.match_document(d_url)
        if not matched and fname:
            matched = profile.match_document(fname)
        if not matched and d_title:
            matched = profile.match_document(d_title)
        if not matched and d["page_id"] in page_journey_map:
            matched = list(page_journey_map[d["page_id"]])

        in_scope = 1 if matched else 0
        conn.execute(
            "UPDATE document_audits SET in_scope = ?, journeys = ? WHERE id = ?",
            (in_scope, json.dumps(matched), did),
        )

    # 3. Tag findings
    finding_rows = conn.execute(
        """
        SELECT f.id, f.public_id, f.rule_id, f.selector, f.component_id,
               f.affected_urls, f.priority, f.description, f.title, f.triage_verdict,
               f.dom_snippet, cr.detail, cr.page_id, p.url AS page_url
        FROM findings f
        LEFT JOIN check_results cr ON f.check_result_id = cr.id
        LEFT JOIN pages p ON cr.page_id = p.id
        WHERE p.scan_id = ? OR f.scan_check_result_id IN (
            SELECT id FROM scan_check_results WHERE scan_id = ?
        )
        """,
        (scan_id, scan_id),
    ).fetchall()

    in_scope_count = 0
    out_of_scope_count = 0

    for f in finding_rows:
        fid = f["id"]
        selector = str(f["selector"] or "")
        cid = str(f["component_id"] or "")
        f_dict = dict(f)

        # Check shared component (header/footer/nav)
        if profile.is_shared_component(selector, cid):
            f_journeys = [j.name for j in profile.journeys]
        else:
            f_journeys = list(page_journey_map.get(f['page_id'], []))
            for occurrence in conn.execute(
                'SELECT DISTINCT page_id FROM finding_occurrences WHERE finding_id=?', (fid,)
            ):
                for name in page_journey_map.get(occurrence['page_id'], []):
                    if name not in f_journeys:
                        f_journeys.append(name)
            # Match journey selectors
            for j in profile.journeys:
                if (selector and _matches_selector_pattern(selector, j.selectors)
                        and j.name not in f_journeys):
                    f_journeys.append(j.name)

            # Match affected URLs / page URLs
            urls = []
            if f["affected_urls"]:
                try:
                    urls = json.loads(f["affected_urls"])
                except Exception:
                    urls = [f["affected_urls"]]
            if f["page_url"] and f["page_url"] not in urls:
                urls.append(f["page_url"])

            for u in urls:
                u_str = str(u)
                for j in profile.journeys:
                    matches_j = _matches_any_pattern(
                        u_str, j.url_patterns
                    ) or _matches_any_pattern(u_str, j.documents)
                    if matches_j and j.name not in f_journeys:
                        f_journeys.append(j.name)

            # Match PDF documents if PDF finding
            rule_id = str(f["rule_id"] or "").lower()
            if "pdf" in rule_id:
                title_desc = f"{f['title']} {f['description']} {f_dict.get('dom_snippet', '')}"
                for j in profile.journeys:
                    matches_doc = _matches_any_pattern(
                        title_desc, j.documents
                    ) or _matches_any_pattern(title_desc, j.url_patterns)
                    if matches_doc and j.name not in f_journeys:
                        f_journeys.append(j.name)

        in_scope = bool(f_journeys)
        if not f_journeys:
            f_journeys = ["unscoped"]
            out_of_scope_count += 1
        else:
            in_scope_count += 1

        is_dec = is_finding_decorative(f_dict)
        base_priority = f["priority"] or "P4"
        adj_prio = adjust_priority_for_scope(
            base_priority=base_priority,
            in_scope=in_scope,
            journey_names=f_journeys if in_scope else [],
            profile=profile,
            is_decorative=is_dec,
        )

        conn.execute(
            "UPDATE findings SET in_scope = ?, journeys = ?, priority = ? WHERE id = ?",
            (1 if in_scope else 0, json.dumps(f_journeys), adj_prio, fid),
        )

    conn.commit()

    return {
        "scan_id": scan_id,
        "total_findings": len(finding_rows),
        "in_scope_findings": in_scope_count,
        "out_of_scope_findings": out_of_scope_count,
    }
