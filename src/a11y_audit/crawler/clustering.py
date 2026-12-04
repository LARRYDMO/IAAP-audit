"""Template clustering and sampling based on path patterns and DOM skeleton signatures."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from ..url_utils import sanitize_url

# Regex patterns to normalize dynamic URL path segments (IDs, UUIDs, hashes, dates)
_UUID_PATTERN = re.compile(
    r"/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)
_HEX_PATTERN = re.compile(r"/[0-9a-f]{16,}", re.IGNORECASE)
_NUMERIC_ID_PATTERN = re.compile(r"/\d+(?=/|$)")
_DATE_SEGMENT_PATTERN = re.compile(r"/\d{4}/\d{2}(?:/\d{2})?")


@dataclass
class TemplateCluster:
    """Group of pages sharing the same path pattern and DOM structure skeleton."""

    template_id: str
    path_pattern: str
    skeleton_hash: str = ""
    cluster_size: int = 0
    sampled_urls: list[str] = field(default_factory=list)
    all_urls: list[str] = field(default_factory=list)
    sampled_for: dict[str, list[str]] = field(default_factory=dict)

    def summary_text(self) -> str:
        """User-facing cluster summary e.g. '16 pages share this template'."""
        if self.cluster_size == 1:
            return "1 page on this template"
        return f"{self.cluster_size} pages share this template"


def compute_dom_skeleton_hash(skeleton: str) -> str:
    """Return a stable hash for a rendered DOM skeleton."""
    return hashlib.sha256(skeleton.encode("utf-8")).hexdigest()[:16]


def shared_component_signatures(page: Any) -> dict[str, str]:
    """Hash repeated header, footer, navigation, and form component skeletons."""
    try:
        values = page.evaluate(
            """() => Object.fromEntries(
              ['header','footer','nav','form'].map(tag => {
                const node = document.querySelector(tag);
                return [tag, node ? node.outerHTML.replace(/\\s+/g, ' ')
                  .replace(/\\b(id|data-[\\w-]+|href)=("[^"]*"|'[^']*')/g, '')
                  .slice(0, 12000) : ''];
              })
            )"""
        )
    except Exception:
        return {}
    return {
        name: compute_dom_skeleton_hash(str(value))
        for name, value in (values or {}).items()
        if value
    }


def _derive_cluster_key(
    url: str,
    skeleton_hash: str,
    interactive_types: tuple[str, ...],
) -> str:
    """Return a descriptive cluster key (never the generic 'DOM skeleton' label)."""
    pattern = normalize_path_pattern(url)
    parts = [pattern]
    if interactive_types:
        parts.append(f"[{','.join(interactive_types)}]")
    parts.append(f"({skeleton_hash[:8]})")
    return " ".join(parts)


def cluster_by_skeleton(
    page_skeletons: dict[str, str],
    max_per_cluster: int = 3,
    interactive_counts: dict[str, int] | None = None,
    never_dedupe_urls: set[str] | None = None,
    min_per_cluster: int = 1,
) -> tuple[list[str], dict[str, TemplateCluster]]:
    """Cluster <main> structures at >=0.85 simhash similarity and identical interactive types."""
    clusters: dict[str, TemplateCluster] = {}
    fingerprints: dict[str, tuple[int, tuple[str, ...], tuple[str, ...]]] = {}
    never_set = never_dedupe_urls or set()
    counts = interactive_counts or {}

    for url, skeleton in sorted(page_skeletons.items()):
        skeleton_hash = compute_dom_skeleton_hash(skeleton)
        template_id = f"tmpl_{skeleton_hash[:12]}"
        fingerprint = structural_fingerprint(skeleton)
        if skeleton in {"", "body()", "main()"}:
            template_id = f"tmpl_{hashlib.sha256(url.encode()).hexdigest()[:12]}"
        else:
            for existing, other in fingerprints.items():
                if (
                    fingerprint[1] == other[1]
                    and fingerprint[2] == other[2]
                    and (fingerprint[0] ^ other[0]).bit_count() <= 9
                ):
                    template_id = existing
                    break
            fingerprints.setdefault(template_id, fingerprint)
        cluster = clusters.setdefault(
            template_id,
            TemplateCluster(
                template_id=template_id,
                path_pattern=_derive_cluster_key(url, skeleton_hash, fingerprint[2]),
                skeleton_hash=skeleton_hash,
            ),
        )
        cluster.cluster_size += 1
        cluster.all_urls.append(url)

    for cluster in clusters.values():
        # Prefer members with the most interactive elements when sampling.
        ranked = sorted(
            cluster.all_urls,
            key=lambda u: (-counts.get(u, 0), u),
        )
        cap = max_per_cluster
        if cluster.cluster_size > 1:
            cap = max(cap, min_per_cluster)
        sampled: list[str] = []
        for u in ranked:
            if u in never_set:
                sampled.append(u)
        for u in ranked:
            if u not in sampled and len(sampled) < cap:
                sampled.append(u)
        cluster.sampled_urls = sampled
        skipped = [u for u in cluster.all_urls if u not in set(sampled)]
        if skipped and sampled:
            cluster.sampled_for[sampled[0]] = skipped

    return [url for cluster in clusters.values() for url in cluster.sampled_urls], clusters


def structural_fingerprint(skeleton: str) -> tuple[int, tuple[str, ...], tuple[str, ...]]:
    """64-bit simhash of structural token shingles, landmark sequence, and interactive types."""
    interactive_types: tuple[str, ...] = ()
    base_skeleton = skeleton
    if "|interactive:" in skeleton:
        base_skeleton, raw_types = skeleton.split("|interactive:", 1)
        interactive_types = tuple(t for t in raw_types.split(",") if t)
    tokens = re.findall(r"[\w.#=\[\]-]+|[(),]", base_skeleton)
    features = Counter(" ".join(tokens[i : i + 5]) for i in range(max(1, len(tokens) - 4)))
    weights = [0] * 64
    for feature, count in features.items():
        value = int.from_bytes(hashlib.sha256(feature.encode()).digest()[:8], "big")
        for bit in range(64):
            weights[bit] += count if value & (1 << bit) else -count
    fingerprint = sum(1 << bit for bit, weight in enumerate(weights) if weight >= 0)
    landmarks = tuple(re.findall(r"\b(header|nav|main|footer|aside)\b", base_skeleton))
    return fingerprint, landmarks, interactive_types


def normalize_path_pattern(url: str) -> str:
    """Normalize a URL to its semantic path pattern by replacing dynamic segments."""
    clean = sanitize_url(url)
    parsed = urlparse(clean)
    path = parsed.path.rstrip("/") or "/"

    # Replace dynamic parameters
    norm = _UUID_PATTERN.sub("/:uuid", path)
    norm = _HEX_PATTERN.sub("/:hash", norm)
    norm = _DATE_SEGMENT_PATTERN.sub("/:date", norm)
    norm = _NUMERIC_ID_PATTERN.sub("/:id", norm)

    # If it's a policy viewer or document viewer page
    if "viewer" in norm.lower():
        norm = "/policy-viewer" if "policy" in norm.lower() else "/document-viewer"

    return norm.lower()


def extract_dom_skeleton(page: Any) -> str:
    """Extract semantic skeleton hierarchy from <main> (or body minus header/footer/nav)."""
    try:
        skeleton = page.evaluate(
            """() => {
              const root = document.querySelector('main, [role="main"]') || document.body;
              if (!root) return "body()";
              const isShell = (node) => {
                const tag = node.tagName ? node.tagName.toLowerCase() : "";
                const role = (node.getAttribute && node.getAttribute("role")) || "";
                return (
                  tag === "header" || tag === "footer" || tag === "nav" ||
                  role === "banner" || role === "contentinfo" || role === "navigation"
                );
              };
              function getSkeleton(node, depth) {
                if (!node || depth > 7) return "";
                if (node.nodeType !== 1) return "";
                const tag = node.tagName.toLowerCase();
                if (["script", "style", "noscript", "svg"].includes(tag)) return "";
                if (node !== root && isShell(node)) return "";
                const role = node.getAttribute("role") || "";
                const classes = [...node.classList].filter(c =>
                  !/^(svelte-|css-|sc-|jsx-|a11y-)/.test(c)).sort().join('.');
                const item = tag + (classes ? '.' + classes : '') +
                  (role ? `[role=${role}]` : '');

                const children = Array.from(node.children || [])
                  .map(c => getSkeleton(c, depth + 1))
                  .filter(Boolean);
                return `${item}(${children.join(",")})`;
              }
              const base = getSkeleton(root, 0) || "body()";
              const types = new Set();
              const interactiveSelectors = [
                ['form', 'form'],
                ['select', 'select'],
                ['video', 'video'],
                ['audio', 'audio'],
                ['iframe', 'iframe'],
                ['[role="tablist"]', 'tablist'],
                ['[role="dialog"], [role="alertdialog"]', 'dialog'],
                ['[role="combobox"]', 'combobox'],
                ['swiper-container, .swiper, .swiper-container', 'swiper'],
                ['[class*="carousel" i]', 'carousel'],
                ['[class*="flip-card" i], [class*="flipcard" i]', 'flip-card'],
              ];
              const shellSel = 'header, footer, nav, [role="banner"], ' +
                '[role="contentinfo"], [role="navigation"]';
              for (const [sel, label] of interactiveSelectors) {
                for (const el of root.querySelectorAll(sel)) {
                  if (!el.closest(shellSel)) {
                    types.add(label);
                    break;
                  }
                }
              }
              const sortedTypes = [...types].sort();
              return sortedTypes.length ? `${base}|interactive:${sortedTypes.join(",")}` : base;
            }"""
        )
        return str(skeleton or "body()")
    except Exception:
        return "body()"


def extract_interactive_profile(page: Any) -> dict[str, Any]:
    """Count interactive elements and detect hard never-dedupe widgets & primary nav links."""
    try:
        profile = page.evaluate(
            """() => {
              const root = document.querySelector('main, [role="main"]') || document.body;
              const inShell = (el) => !!el.closest(
                'header, footer, nav, [role="banner"], [role="contentinfo"], [role="navigation"]'
              );
              const intSel = [
                'a[href]', 'button', 'input', 'select', 'textarea',
                'video', 'audio', 'iframe', '[role="tab"]', '[role="tablist"]',
                '[role="dialog"]', '[role="combobox"]', '[role="slider"]',
                '[role="switch"]', '[tabindex]',
              ].join(', ');
              const widSel = [
                'form', 'video', 'audio', 'iframe', '[role="tablist"]',
                '[role="tab"]', '[role="dialog"]', '[role="alertdialog"]',
                '[role="combobox"]', '[role="listbox"]', '[role="menu"]',
                '[role="menubar"]', '[role="slider"]', '[role="spinbutton"]',
                '[role="switch"]', '[role="tree"]', '[role="grid"]',
              ].join(', ');
              const interactiveEls = root
                ? [...root.querySelectorAll(intSel)].filter(el => !inShell(el))
                : [];
              const hasWidget = root
                ? [...root.querySelectorAll(widSel)].some(el => !inShell(el))
                : false;
              const primaryNavLinks = [...document.querySelectorAll(
                'header nav a[href], header a[href], nav a[href], [role="navigation"] a[href]'
              )].map(a => a.href).filter(Boolean);
              return {
                interactive_count: interactiveEls.length,
                has_never_dedupe_widget: hasWidget,
                primary_nav_links: [...new Set(primaryNavLinks)],
              };
            }"""
        )
        if isinstance(profile, dict):
            return profile
    except Exception:
        pass
    return {"interactive_count": 0, "has_never_dedupe_widget": False, "primary_nav_links": []}


def compute_template_id(path_pattern: str, dom_skeleton: str) -> str:
    """Identify an observed structure independently of the content page's URL slug."""
    skeleton_hash = hashlib.sha256(dom_skeleton.encode("utf-8")).hexdigest()[:16]
    # An empty/failed observation cannot justify grouping unrelated pages.
    combined = skeleton_hash if dom_skeleton not in {"", "body()"} else path_pattern
    template_hash = hashlib.sha256(combined.encode("utf-8")).hexdigest()[:12]
    return f"tmpl_{template_hash}"


def cluster_discovered_urls(
    urls: list[str],
    max_per_cluster: int = 3,
    skeletons: dict[str, str] | None = None,
    interactive_counts: dict[str, int] | None = None,
    never_dedupe_urls: set[str] | None = None,
    min_per_cluster: int = 1,
) -> tuple[list[str], dict[str, TemplateCluster]]:
    """Cluster URLs, preferring rendered DOM skeletons when supplied."""
    if skeletons:
        sampled, clusters = cluster_by_skeleton(
            {url: skeletons[url] for url in urls if url in skeletons},
            max_per_cluster=max_per_cluster,
            interactive_counts=interactive_counts,
            never_dedupe_urls=never_dedupe_urls,
            min_per_cluster=min_per_cluster,
        )
        unknown = [url for url in urls if url not in skeletons]
        extra_sampled, extra_clusters = cluster_discovered_urls(
            unknown,
            max_per_cluster=max_per_cluster,
            interactive_counts=interactive_counts,
            never_dedupe_urls=never_dedupe_urls,
            min_per_cluster=min_per_cluster,
        )
        clusters.update(extra_clusters)
        return sorted(sampled + extra_sampled), clusters
    clusters: dict[str, TemplateCluster] = {}
    never_set = never_dedupe_urls or set()
    counts = interactive_counts or {}

    for url in urls:
        pattern = normalize_path_pattern(url)
        # Preliminary pattern-based template key
        proto_id = f"tmpl_{hashlib.sha256(pattern.encode('utf-8')).hexdigest()[:12]}"
        if proto_id not in clusters:
            clusters[proto_id] = TemplateCluster(
                template_id=proto_id,
                path_pattern=pattern,
                cluster_size=0,
                sampled_urls=[],
                all_urls=[],
            )

        cluster = clusters[proto_id]
        cluster.cluster_size += 1
        cluster.all_urls.append(url)

    sampled: list[str] = []
    for c in clusters.values():
        ranked = sorted(c.all_urls, key=lambda u: (-counts.get(u, 0), u))
        cap = max_per_cluster
        if c.cluster_size > 1:
            cap = max(cap, min_per_cluster)
        picked: list[str] = [u for u in ranked if u in never_set]
        for u in ranked:
            if u not in picked and len(picked) < cap:
                picked.append(u)
        c.sampled_urls = picked
        skipped = [u for u in c.all_urls if u not in set(picked)]
        if skipped and picked:
            c.sampled_for[picked[0]] = skipped
        sampled.extend(picked)

    return sorted(sampled), clusters
