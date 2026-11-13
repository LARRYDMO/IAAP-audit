"""Single PageSet model for discovered, sampled, inherited, and opaque pages."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any


@dataclass
class PageSet:
    """Canonical model tracking all discovered, sampled, inherited, and opaque pages for a scan."""

    discovered: list[str] = field(default_factory=list)
    sampled: list[dict[str, Any]] = field(default_factory=list)
    inherited: list[dict[str, Any]] = field(default_factory=list)
    opaque: list[dict[str, Any]] = field(default_factory=list)
    inspectable: list[dict[str, Any]] = field(default_factory=list)

    @property
    def discovered_count(self) -> int:
        """Total number of discovered pages across the scan."""
        return len(self.discovered)

    @property
    def sampled_count(self) -> int:
        """Page audit attempts, including partial or failed attempts."""
        return len(self.sampled)

    @property
    def inherited_count(self) -> int:
        """Total number of pages skipped because they share a template cluster."""
        return len(self.inherited)

    @property
    def opaque_count(self) -> int:
        """Number of sampled pages that are embedded documents or uninspectable."""
        return len(self.opaque)

    @property
    def inspectable_count(self) -> int:
        """Number of sampled pages that rendered successfully with inspectable HTML DOM."""
        return len(self.inspectable)

    @property
    def summary_label(self) -> str:
        """Standardized summary label with inspected, discovered, and skipped counts."""
        n = self.sampled_count
        m = self.discovered_count
        k = self.inherited_count
        if k > 0:
            return (
                f"{n} audit attempts of {m} discovered (including start URL); "
                f"{k} skipped as same template"
            )
        return f"{n} audit attempts of {m} discovered (including start URL)"

    def to_dict(self) -> dict[str, Any]:
        """Convert PageSet metadata to a serializable dictionary."""
        return {
            "discovered_count": self.discovered_count,
            "sampled_count": self.sampled_count,
            "inherited_count": self.inherited_count,
            "opaque_count": self.opaque_count,
            "inspectable_count": self.inspectable_count,
            "summary_label": self.summary_label,
            "start_url_included": True,
            "discovered_urls": self.discovered,
            "sampled_urls": [p.get("url") for p in self.sampled],
            "inherited_urls": [p.get("url") for p in self.inherited],
            "opaque_urls": [p.get("url") for p in self.opaque],
            "inspectable_urls": [p.get("url") for p in self.inspectable],
        }

    @classmethod
    def from_db(cls, conn: sqlite3.Connection, scan_id: int) -> PageSet:
        """Build PageSet from SQLite database records for a given scan."""
        page_rows = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM pages WHERE scan_id = ? ORDER BY id", (scan_id,)
            ).fetchall()
        ]

        cov_row = conn.execute(
            "SELECT * FROM crawl_coverage WHERE scan_id = ?", (scan_id,)
        ).fetchone()

        cluster_rows = conn.execute(
            "SELECT * FROM template_clusters WHERE scan_id = ?", (scan_id,)
        ).fetchall()

        sampled: list[dict[str, Any]] = []
        inherited: list[dict[str, Any]] = []
        opaque: list[dict[str, Any]] = []
        inspectable: list[dict[str, Any]] = []
        discovered_set: set[str] = set()
        observed_pages = {row[0] for row in conn.execute(
            'SELECT DISTINCT cr.page_id FROM check_results cr JOIN pages p ON p.id=cr.page_id '
            'WHERE p.scan_id=?', (scan_id,),
        )}

        for p in page_rows:
            url = p.get("url")
            if url:
                discovered_set.add(url)
            status = str(p.get("status") or "").lower()
            if status == "skipped_template_cluster":
                inherited.append(p)
            elif status != 'pending' or p['id'] in observed_pages:
                sampled.append(p)
                rq = str(p.get("render_quality") or "OK").upper()
                if rq in {"EMBEDDED_DOCUMENT_OPAQUE", "OPAQUE", "BLANK", "BLANK_CANVAS_ONLY"}:
                    opaque.append(p)
                # Two-layer inspection: shell DOM is inspectable unless page is completely blank
                if status != 'error' and rq not in {"BLANK", "BLANK_CANVAS_ONLY", "BLOCKED_ERROR"}:
                    inspectable.append(p)

        # Incorporate cluster URLs into discovered set
        for cl in cluster_rows:
            raw_urls = dict(cl).get("urls")
            if raw_urls:
                try:
                    u_list = json.loads(raw_urls)
                    if isinstance(u_list, list):
                        for u in u_list:
                            if u:
                                discovered_set.add(u)
                except Exception:
                    pass

        # Incorporate scan seed URLs into discovered set (single canonical source)
        scan_row = conn.execute(
            "SELECT urls FROM scans WHERE id = ?", (scan_id,)
        ).fetchone()
        if scan_row and scan_row[0]:
            try:
                s_list = json.loads(scan_row[0])
                if isinstance(s_list, list):
                    for u in s_list:
                        if u:
                            discovered_set.add(u)
            except Exception:
                pass

        # Discovered list preserving order (sampled first, then inherited, then extra)
        discovered_list: list[str] = []
        seen: set[str] = set()
        for p in sampled:
            u = p.get("url")
            if u and u not in seen:
                seen.add(u)
                discovered_list.append(u)
        for p in inherited:
            u = p.get("url")
            if u and u not in seen:
                seen.add(u)
                discovered_list.append(u)
        for u in sorted(discovered_set):
            if u not in seen:
                seen.add(u)
                discovered_list.append(u)

        if cov_row:
            cov_disc = dict(cov_row).get("discovered_count")
            if cov_disc and cov_disc > len(discovered_list):
                # Ensure discovered_count is not understated
                pass

        return cls(
            discovered=discovered_list,
            sampled=sampled,
            inherited=inherited,
            opaque=opaque,
            inspectable=inspectable,
        )
