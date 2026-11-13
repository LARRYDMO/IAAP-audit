"""Benchmark definitions and loader for accessibility test suites (GDS benchmark)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
ROOT_FINDINGS_PATH = ROOT_DIR / "expected_findings.json"
EXPECTED_FINDINGS_PATH = ROOT_DIR / "eval" / "benchmark" / "expected_findings.json"
MIRROR_FINDINGS_PATH = ROOT_DIR / "eval" / "expected_findings.json"


@dataclass
class BenchmarkExpectedEntry:
    """Expected accessibility finding for a benchmark test case."""

    test_page: str
    url: str
    slug: str
    title: str
    category: str
    description: str
    wcag_criterion: str
    wcag_level: str
    wcag_AA: bool
    best_practice_only: bool
    expected_rules: list[str]
    source: str = ""
    unsure_reason: str | None = None
    axe_expected_outcome: str = "Unknown"

    @property
    def is_wcag_a_aa(self) -> bool:
        """Alias for wcag_AA."""
        return self.wcag_AA

    @property
    def is_best_practice(self) -> bool:
        """Alias for best_practice_only."""
        return self.best_practice_only

    def to_dict(self) -> dict[str, Any]:
        """Convert entry to a dictionary."""
        return asdict(self)


class ExpectedFindingsLookup(dict):
    """Dictionary supporting lookup by test_page, url, or slug."""

    def __init__(self, entries: dict[str, BenchmarkExpectedEntry]) -> None:
        super().__init__(entries)
        self._by_url: dict[str, BenchmarkExpectedEntry] = {}
        self._by_slug: dict[str, BenchmarkExpectedEntry] = {}
        for entry in entries.values():
            self._by_url[entry.url] = entry
            self._by_slug[entry.slug] = entry

    def __getitem__(self, key: str) -> BenchmarkExpectedEntry:
        # Direct lookup (e.g. 'tests/foo.html')
        if key in self:
            return super().__getitem__(key)
        # Normalized relative path
        if key.startswith("/tests/"):
            clean = key.lstrip("/")
            if clean in self:
                return super().__getitem__(clean)
        # By full URL
        if key in self._by_url:
            return self._by_url[key]
        # By slug
        if key in self._by_slug:
            return self._by_slug[key]
        return super().__getitem__(key)

    def get(self, key: str, default: Any = None) -> Any:  # type: ignore[override]
        try:
            return self[key]
        except KeyError:
            return default


def load_expected_findings(path: Path | str | None = None) -> ExpectedFindingsLookup:
    """Load benchmark expected findings from JSON into an indexable lookup structure."""
    if path:
        target_path = Path(path)
    elif EXPECTED_FINDINGS_PATH.exists():
        target_path = EXPECTED_FINDINGS_PATH
    elif ROOT_FINDINGS_PATH.exists():
        target_path = ROOT_FINDINGS_PATH
    elif MIRROR_FINDINGS_PATH.exists():
        target_path = MIRROR_FINDINGS_PATH
    else:
        raise FileNotFoundError(f"Expected findings file not found at {EXPECTED_FINDINGS_PATH}")

    with open(target_path, encoding="utf-8") as f:
        raw = json.load(f)

    entries: dict[str, BenchmarkExpectedEntry] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            # Filter out legacy fields if present
            data = {
                k2: v2 for k2, v2 in v.items() if k2 not in ("is_wcag_a_aa", "is_best_practice")
            }
            # Provide default if missing
            if "wcag_AA" not in data and "is_wcag_a_aa" in v:
                data["wcag_AA"] = v["is_wcag_a_aa"]
            if "best_practice_only" not in data and "is_best_practice" in v:
                data["best_practice_only"] = v["is_best_practice"]
            entries[k] = BenchmarkExpectedEntry(**data)
    elif isinstance(raw, list):
        for item in raw:
            data = {
                k2: v2 for k2, v2 in item.items() if k2 not in ("is_wcag_a_aa", "is_best_practice")
            }
            if "wcag_AA" not in data and "is_wcag_a_aa" in item:
                data["wcag_AA"] = item["is_wcag_a_aa"]
            if "best_practice_only" not in data and "is_best_practice" in item:
                data["best_practice_only"] = item["is_best_practice"]
            entry = BenchmarkExpectedEntry(**data)
            entries[entry.test_page] = entry
    else:
        raise ValueError("Invalid format for expected findings")

    return ExpectedFindingsLookup(entries)


@dataclass
class PageBenchmarkResult:
    """Benchmark evaluation outcome for a single test page."""

    test_page: str
    url: str
    slug: str
    category: str
    expected_criterion: str
    expected_rules: list[str]
    is_wcag_a_aa: bool
    status: str
    found_findings: list[str]
    is_tp: bool
    is_missed: bool
    is_unexpected: bool = False

    def __init__(
        self,
        test_page: str,
        url: str,
        slug: str,
        category: str,
        expected_criterion: str,
        expected_rules: list[str],
        is_wcag_a_aa: bool,
        status: str,
        found_findings: list[str],
        is_tp: bool,
        is_missed: bool,
        is_unexpected: bool | None = None,
        is_extra: bool | None = None,
    ) -> None:
        self.test_page = test_page
        self.url = url
        self.slug = slug
        self.category = category
        self.expected_criterion = expected_criterion
        self.expected_rules = expected_rules
        self.is_wcag_a_aa = is_wcag_a_aa
        self.status = status
        self.found_findings = found_findings
        self.is_tp = is_tp
        self.is_missed = is_missed
        if is_unexpected is not None:
            self.is_unexpected = is_unexpected
        elif is_extra is not None:
            self.is_unexpected = is_extra
        else:
            self.is_unexpected = False

    @property
    def is_extra(self) -> bool:
        """Backward-compatible alias for is_unexpected."""
        return self.is_unexpected

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["is_extra"] = self.is_unexpected
        return d


@dataclass
class BenchmarkSummary:
    """Aggregated benchmark evaluation summary with precision and recall."""

    total_pages: int
    true_positives: int
    missed: int
    unexpected: int
    precision: float
    recall: float
    page_results: list[PageBenchmarkResult]

    def __init__(
        self,
        total_pages: int,
        true_positives: int,
        missed: int,
        unexpected: int | None = None,
        precision: float = 0.0,
        recall: float = 0.0,
        page_results: list[PageBenchmarkResult] | None = None,
        extra: int | None = None,
    ) -> None:
        self.total_pages = total_pages
        self.true_positives = true_positives
        self.missed = missed
        if unexpected is not None:
            self.unexpected = unexpected
        elif extra is not None:
            self.unexpected = extra
        else:
            self.unexpected = 0
        self.precision = precision
        self.recall = recall
        self.page_results = page_results or []

    @property
    def extra(self) -> int:
        """Backward-compatible alias for unexpected."""
        return self.unexpected

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_pages": self.total_pages,
            "true_positives": self.true_positives,
            "missed": self.missed,
            "unexpected": self.unexpected,
            "extra": self.unexpected,
            "precision": round(self.precision, 4),
            "recall": round(self.recall, 4),
            "pages": {p.test_page: p.to_dict() for p in self.page_results},
        }


def evaluate_scan_benchmark(
    scan_id: int,
    expected: ExpectedFindingsLookup | None = None,
    db_path: Path | str | None = None,
    post_triage: bool = False,
) -> BenchmarkSummary:
    """Evaluate scan results against expected findings and compute benchmark metrics."""
    import sqlite3

    if expected is None:
        expected = load_expected_findings()

    database = Path(db_path) if db_path else ROOT_DIR / "data" / "a11y_audit.db"
    conn = sqlite3.connect(database)
    c = conn.cursor()

    pages = c.execute(
        "SELECT id, url FROM pages WHERE scan_id = ? AND url LIKE '%tests/%' ORDER BY id ASC",
        (scan_id,),
    ).fetchall()

    # Pre-index any companion example-pages that GDS test cases delegate to
    gds_example_map: dict[str, str] = {
        "language-of-content-html-element-has-an-empty-lang-attribute": "empty.html",
        (
            "language-of-content-html-element-has-an-invalid-value-in-the-lang-attribute"
        ): "invalid.html",
        "language-of-content-html-element-is-missing-a-lang-attribute": "missing.html",
        "page-title-empty-page-title": "empty.html",
        "page-title-missing-page-title": "missing.html",
        "page-title-inappropriate-page-title": "inappropriate.html",
        (
            "language-of-content-html-element-has-lang-attribute-set-to-wrong-language"
        ): "inappropriate.html",
        (
            "content-content-is-not-organised-into-well-defined-groups-or-chunks-"
            "using-headings,-lists,-and-other-visual-mechanisms"
        ): "unorganised_content.html",
    }
    example_rows = c.execute(
        "SELECT id, url FROM pages WHERE scan_id = ? AND url LIKE '%example-pages%'",
        (scan_id,),
    ).fetchall()
    example_pages_by_name: dict[str, int] = {row[1].split("/")[-1]: row[0] for row in example_rows}

    page_results: list[PageBenchmarkResult] = []
    tp_count = 0
    missed_count = 0
    unexpected_count = 0

    for pid, url in pages:
        entry = expected.get(url)
        slug = url.split("/")[-1].replace(".html", "")
        test_page = f"tests/{url.split('/')[-1]}"
        if not entry:
            entry = expected.get(slug)

        if post_triage:
            raw_checks = c.execute(
                "SELECT DISTINCT f.rule_id, f.wcag_criterion FROM findings f "
                "JOIN check_results cr ON f.check_result_id = cr.id "
                "WHERE cr.page_id = ? AND f.status != 'LIKELY_FALSE_POSITIVE' "
                "AND (f.triage_verdict IS NULL OR f.triage_verdict != 'likely_false_positive')",
                (pid,),
            ).fetchall()
        else:
            raw_checks = c.execute(
                "SELECT DISTINCT rule_id, criterion FROM check_results "
                "WHERE page_id = ? AND result = 'FAIL'",
                (pid,),
            ).fetchall()

        # If GDS delegates the test defect to a companion example page, merge its failures
        if slug in gds_example_map:
            companion_name = gds_example_map[slug]
            companion_id = example_pages_by_name.get(companion_name)
            if companion_id:
                if post_triage:
                    companion_checks = c.execute(
                        "SELECT DISTINCT f.rule_id, f.wcag_criterion FROM findings f "
                        "JOIN check_results cr ON f.check_result_id = cr.id "
                        "WHERE cr.page_id = ? AND f.status != 'LIKELY_FALSE_POSITIVE' "
                        "AND (f.triage_verdict IS NULL "
                        "OR f.triage_verdict != 'likely_false_positive')",
                        (companion_id,),
                    ).fetchall()
                else:
                    companion_checks = c.execute(
                        "SELECT DISTINCT rule_id, criterion FROM check_results "
                        "WHERE page_id = ? AND result = 'FAIL'",
                        (companion_id,),
                    ).fetchall()
                raw_checks = list(set(raw_checks + companion_checks))

        found_items = [f"{r[0]} ({r[1]})" for r in raw_checks]

        if not entry:
            is_unexpected = len(raw_checks) > 0
            if is_unexpected:
                unexpected_count += len(raw_checks)
            page_results.append(
                PageBenchmarkResult(
                    test_page=test_page,
                    url=url,
                    slug=slug,
                    category="Unknown",
                    expected_criterion="N/A",
                    expected_rules=[],
                    is_wcag_a_aa=False,
                    status="unexpected" if is_unexpected else "pass",
                    found_findings=found_items,
                    is_tp=False,
                    is_missed=False,
                    is_unexpected=is_unexpected,
                )
            )
            continue

        is_tp = False
        page_unexpected = 0
        for r_id, crit in raw_checks:
            rule_match = any(r_id == er or er in r_id for er in entry.expected_rules)
            crit_match = crit == entry.wcag_criterion
            if rule_match or crit_match:
                is_tp = True
            else:
                page_unexpected += 1

        is_missed = False
        if entry.wcag_AA:
            if is_tp:
                tp_count += 1
            else:
                is_missed = True
                missed_count += 1
            unexpected_count += page_unexpected
        else:
            if len(raw_checks) > 0:
                page_unexpected = len(raw_checks)
                unexpected_count += page_unexpected

        is_unexpected = page_unexpected > 0

        if is_tp and is_unexpected:
            status = "TP, unexpected"
        elif is_tp:
            status = "TP"
        elif is_missed and is_unexpected:
            status = "missed, unexpected"
        elif is_missed:
            status = "missed"
        elif is_unexpected:
            status = "unexpected"
        else:
            status = "pass"

        page_results.append(
            PageBenchmarkResult(
                test_page=entry.test_page,
                url=entry.url,
                slug=entry.slug,
                category=entry.category,
                expected_criterion=entry.wcag_criterion,
                expected_rules=entry.expected_rules,
                is_wcag_a_aa=entry.wcag_AA,
                status=status,
                found_findings=found_items,
                is_tp=is_tp,
                is_missed=is_missed,
                is_unexpected=is_unexpected,
            )
        )

    conn.close()

    total_eval = len(page_results)
    precision = (
        tp_count / (tp_count + unexpected_count) if (tp_count + unexpected_count) > 0 else 0.0
    )
    recall = tp_count / (tp_count + missed_count) if (tp_count + missed_count) > 0 else 0.0

    return BenchmarkSummary(
        total_pages=total_eval,
        true_positives=tp_count,
        missed=missed_count,
        unexpected=unexpected_count,
        precision=precision,
        recall=recall,
        page_results=page_results,
    )


def format_benchmark_table(summary: BenchmarkSummary) -> str:
    """Format benchmark results into a clear readable table."""
    lines: list[str] = []
    lines.append(f"{'Test Page':<55} | {'Expected':<22} | {'Found':<28} | {'Status':<18}")
    lines.append("-" * 130)
    for p in summary.page_results:
        slug_trunc = (p.slug[:53] + "..") if len(p.slug) > 55 else p.slug
        expected_rules_repr = p.expected_rules[:1]
        expected_str = (
            f"{p.expected_criterion} {expected_rules_repr}"
            if p.expected_rules
            else p.expected_criterion
        )
        found_str = (", ".join(p.found_findings[:2])) if p.found_findings else "none"
        if len(found_str) > 28:
            found_str = found_str[:25] + "..."
        lines.append(f"{slug_trunc:<55} | {expected_str:<22} | {found_str:<28} | {p.status:<18}")

    lines.append("-" * 130)
    lines.append(f"Total Pages Evaluated : {summary.total_pages}")
    lines.append(f"True Positives (TP)   : {summary.true_positives}")
    lines.append(f"Missed (FN)           : {summary.missed}")
    lines.append(f"Unexpected (FP)       : {summary.unexpected}")
    lines.append(f"Overall Precision     : {summary.precision:.2%}")
    lines.append(f"Overall Recall        : {summary.recall:.2%}")
    return "\n".join(lines)


def format_missed_items(summary: BenchmarkSummary) -> str:
    """Format categorized diagnostic report of missed benchmark items."""
    missed_pages = [p for p in summary.page_results if p.is_missed]
    if not missed_pages:
        return "No missed benchmark test cases."

    categories: dict[str, list[PageBenchmarkResult]] = {
        "focus-not-visible": [],
        "wrong lang": [],
        "colour-alone": [],
        "line-height": [],
        "list/heading markup": [],
        "other": [],
    }

    for p in missed_pages:
        slug = p.slug.lower()
        cat = p.category.lower()
        if "focus-not-visible" in slug or "focus" in slug:
            categories["focus-not-visible"].append(p)
        elif "wrong-language" in slug or "wrong" in slug or ("lang" in slug and "language" in cat):
            categories["wrong lang"].append(p)
        elif (
            "colour-alone" in slug or "color-alone" in slug or "identifying-links-by-colour" in slug
        ):
            categories["colour-alone"].append(p)
        elif "line-height" in slug or "typography" in slug:
            categories["line-height"].append(p)
        elif (
            "list-not-marked" in slug
            or "unorganised" in slug
            or "heading" in slug
            or "list" in slug
            or "content-is-not-organised" in slug
            or "chunk" in slug
        ):
            categories["list/heading markup"].append(p)
        else:
            categories["other"].append(p)

    reasons: dict[str, str] = {
        "focus-not-visible": (
            "Element lacks visible focus indicator during Tab navigation, but no inline "
            "outline:none defect detected statically. Requires runtime visual focus-ring tracking."
        ),
        "wrong lang": (
            'HTML lang attribute is syntactically valid BCP 47 (e.g., lang="en"), but page text '
            "is in another language (e.g. Welsh/German). Requires natural language AI detection."
        ),
        "colour-alone": (
            "Color used as sole differentiator for information (e.g., green/red mushroom status "
            "or link without underlines in body). Requires semantic text comprehension."
        ),
        "line-height": (
            "Inadequate CSS line-height (< 1.5 in running text blocks) affecting reading comfort. "
            "Axe-core does not flag line-height without explicit text spacing stylesheets."
        ),
        "list/heading markup": (
            "Visual lists or headings styled with plain <div> or text glyphs (e.g. '* bullet') "
            "instead of semantic <ul>/<ol>/<li> or <h1>-<h6>. Requires layout structure parsing."
        ),
        "other": "Contextual semantic defect beyond standard static axe-core heuristic rules.",
    }

    lines = []
    lines.append("=" * 80)
    lines.append("MISSED BENCHMARK ITEMS (DETAILED BREAKDOWN)")
    lines.append("=" * 80)

    for cat_name, items in categories.items():
        if not items:
            continue
        lines.append(f"\n* Category: [{cat_name.upper()}] ({len(items)} missed)")
        lines.append(f"  Explanation: {reasons.get(cat_name, '')}")
        lines.append("  " + "-" * 76)
        for it in items:
            crit = it.expected_criterion
            rules = ", ".join(it.expected_rules) if it.expected_rules else "none"
            found = ", ".join(it.found_findings) if it.found_findings else "none"
            lines.append(f"  * Slug     : {it.slug}")
            lines.append(f"    Page     : {it.test_page}")
            lines.append(f"    Criterion: WCAG {crit} | Expected: [{rules}]")
            lines.append(f"    Reported : [{found}]")
            lines.append("")

    return "\n".join(lines)


def format_baseline_comparison(
    baseline: dict[str, Any],
    current: BenchmarkSummary,
) -> str:
    """Format a comparison table between baseline and current run."""
    b_tp = baseline.get("true_positives", 0)
    b_missed = baseline.get("missed", 0)
    b_unexp = baseline.get("unexpected", baseline.get("extra", 0))
    b_prec = float(baseline.get("precision", 0.0))
    b_rec = float(baseline.get("recall", 0.0))

    c_tp = current.true_positives
    c_missed = current.missed
    c_unexp = current.unexpected
    c_prec = current.precision
    c_rec = current.recall

    lines = []
    lines.append("=" * 65)
    lines.append("BENCHMARK BASELINE COMPARISON")
    lines.append("=" * 65)
    lines.append(f"{'Metric':<25} | {'Baseline':<12} | {'Current':<12} | {'Delta':<10}")
    lines.append("-" * 65)
    lines.append(f"{'True Positives (TP)':<23} | {b_tp:<10} | {c_tp:<10} | {c_tp - b_tp:+d}")
    lines.append(
        f"{'Missed (FN)':<23} | {b_missed:<10} | {c_missed:<10} | {c_missed - b_missed:+d}"
    )
    lines.append(
        f"{'Unexpected (FP)':<23} | {b_unexp:<10} | {c_unexp:<10} | {c_unexp - b_unexp:+d}"
    )
    lines.append(f"{'Precision':<23} | {b_prec:<10.2%} | {c_prec:<10.2%} | {c_prec - b_prec:+.2%}")
    lines.append(f"{'Recall':<23} | {b_rec:<10.2%} | {c_rec:<10.2%} | {c_rec - b_rec:+.2%}")
    lines.append("=" * 65)
    return "\n".join(lines)


def load_benchmark_baseline(path: Path | str) -> dict[str, Any] | None:
    """Load benchmark baseline JSON if it exists."""
    p = Path(path)
    if not p.exists():
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_benchmark_baseline(
    path: Path | str,
    data: BenchmarkSummary | dict[str, Any],
) -> None:
    """Save benchmark baseline to JSON."""
    from datetime import UTC, datetime

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    payload = data.to_dict() if isinstance(data, BenchmarkSummary) else data
    if "timestamp" not in payload:
        payload["timestamp"] = datetime.now(UTC).isoformat()
    with open(p, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


def compute_category_breakdown(summary: BenchmarkSummary) -> dict[str, dict[str, Any]]:
    """Compute precision and recall metrics broken down by WCAG test category."""
    categories: dict[str, dict[str, Any]] = {}
    for p in summary.page_results:
        cat = p.category or "Unknown"
        if cat not in categories:
            categories[cat] = {
                "total": 0,
                "tp": 0,
                "missed": 0,
                "unexpected": 0,
                "precision": 0.0,
                "recall": 0.0,
            }
        c = categories[cat]
        c["total"] += 1
        if p.is_tp:
            c["tp"] += 1
        if p.is_missed:
            c["missed"] += 1
        if p.is_unexpected:
            c["unexpected"] += 1

    for c in categories.values():
        denom_p = c["tp"] + c["unexpected"]
        denom_r = c["tp"] + c["missed"]
        c["precision"] = c["tp"] / denom_p if denom_p > 0 else 0.0
        c["recall"] = c["tp"] / denom_r if denom_r > 0 else 0.0

    return categories


def format_category_changes(
    before: BenchmarkSummary | dict[str, Any],
    after: BenchmarkSummary,
) -> str:
    """Format a detailed table of per-category precision and recall changes."""
    if isinstance(before, BenchmarkSummary):
        before_cats = compute_category_breakdown(before)
        b_prec = before.precision
        b_rec = before.recall
    else:
        # Reconstruct category breakdown from baseline JSON if available
        pages_dict = before.get("pages", {})
        temp_results = [
            PageBenchmarkResult(
                test_page=v.get("test_page", k),
                url=v.get("url", ""),
                slug=v.get("slug", ""),
                category=v.get("category", "Unknown"),
                expected_criterion=v.get("expected_criterion", ""),
                expected_rules=v.get("expected_rules", []),
                is_wcag_a_aa=v.get("is_wcag_a_aa", True),
                status=v.get("status", ""),
                found_findings=v.get("found_findings", []),
                is_tp=v.get("is_tp", False),
                is_missed=v.get("is_missed", False),
                is_unexpected=v.get("is_unexpected", v.get("is_extra", False)),
            )
            for k, v in pages_dict.items()
        ]
        temp_sum = BenchmarkSummary(
            total_pages=len(temp_results),
            true_positives=before.get("true_positives", 0),
            missed=before.get("missed", 0),
            unexpected=before.get("unexpected", before.get("extra", 0)),
            precision=float(before.get("precision", 0.0)),
            recall=float(before.get("recall", 0.0)),
            page_results=temp_results,
        )
        before_cats = compute_category_breakdown(temp_sum)
        b_prec = temp_sum.precision
        b_rec = temp_sum.recall

    after_cats = compute_category_breakdown(after)
    all_cats = sorted(set(list(before_cats.keys()) + list(after_cats.keys())))

    lines = []
    lines.append("=" * 88)
    lines.append("PER-CATEGORY RECALL & PRECISION BREAKDOWN")
    lines.append("=" * 88)
    lines.append(
        f"{'Category':<24} | {'Before (P / R)':<20} | {'After (P / R)':<20} | {'Delta (P / R)':<18}"
    )
    lines.append("-" * 88)

    for cat in all_cats:
        b = before_cats.get(cat, {"precision": 0.0, "recall": 0.0})
        a = after_cats.get(cat, {"precision": 0.0, "recall": 0.0})

        b_str = f"{b['precision']:.1%} / {b['recall']:.1%}"
        a_str = f"{a['precision']:.1%} / {a['recall']:.1%}"
        d_p = a["precision"] - b["precision"]
        d_r = a["recall"] - b["recall"]
        d_str = f"{d_p:+.1%} / {d_r:+.1%}"
        lines.append(f"{cat:<24} | {b_str:<20} | {a_str:<20} | {d_str:<18}")

    lines.append("-" * 88)
    total_b = f"{b_prec:.1%} / {b_rec:.1%}"
    total_a = f"{after.precision:.1%} / {after.recall:.1%}"
    total_d = f"{(after.precision - b_prec):+.1%} / {(after.recall - b_rec):+.1%}"
    lines.append(f"{'OVERALL TOTAL':<24} | {total_b:<20} | {total_a:<20} | {total_d:<18}")
    lines.append("=" * 88)
    return "\n".join(lines)


def format_page_level_diffs(
    baseline_data: dict[str, Any],
    current: BenchmarkSummary,
) -> str:
    """Format page-level differences comparing baseline against current run."""
    base_pages = baseline_data.get("pages", {})
    curr_pages = {p.test_page: p for p in current.page_results}

    diffs = []
    for test_page, curr_p in curr_pages.items():
        base_p = base_pages.get(test_page)
        if not base_p:
            continue
        base_status = base_p.get("status", "")
        curr_status = curr_p.status

        if base_status != curr_status:
            # Categorize the change
            note = ""
            base_was_unexp = bool(base_p.get("is_extra") or base_p.get("is_unexpected"))
            if base_p.get("is_missed") and curr_p.is_tp:
                note = "RESOLVED (+1 TP)"
            elif not base_p.get("is_tp") and curr_p.is_tp:
                note = "NEW TP (+1 TP)"
            elif base_was_unexp and not curr_p.is_unexpected:
                note = "CLEANED (0 unexpected)"
            elif curr_p.is_unexpected and not base_was_unexp:
                note = "NEW UNEXPECTED"
            else:
                note = f"{base_status} -> {curr_status}"

            diffs.append(
                {
                    "slug": curr_p.slug,
                    "criterion": curr_p.expected_criterion,
                    "base_status": base_status,
                    "curr_status": curr_status,
                    "note": note,
                }
            )

    if not diffs:
        return "No page-level status changes compared to baseline."

    lines = []
    lines.append("=" * 86)
    lines.append("PAGE-LEVEL BENCHMARK DIFFS VS BASELINE")
    lines.append("=" * 86)
    hdr = (
        f"{'Test Page / Slug':<38} | {'Crit':<6} | {'Baseline':<12} | "
        f"{'Current':<12} | {'Change':<12}"
    )
    lines.append(hdr)
    lines.append("-" * 86)
    for d in diffs:
        slug_repr = (d["slug"][:36] + "..") if len(d["slug"]) > 38 else d["slug"]
        row = (
            f"{slug_repr:<38} | {d['criterion']:<6} | {d['base_status']:<12} | "
            f"{d['curr_status']:<12} | {d['note']:<12}"
        )
        lines.append(row)
    lines.append("=" * 86)
    return "\n".join(lines)
