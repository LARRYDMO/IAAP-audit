"""Template clustering and sampling based on path patterns and DOM skeleton signatures."""

from __future__ import annotations

import hashlib
import re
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


def cluster_by_skeleton(
    page_skeletons: dict[str, str],
    max_per_cluster: int = 3,
) -> tuple[list[str], dict[str, TemplateCluster]]:
    """Cluster already-rendered pages by DOM skeleton hash and sample each cluster."""
    clusters: dict[str, TemplateCluster] = {}
    for url, skeleton in page_skeletons.items():
        skeleton_hash = compute_dom_skeleton_hash(skeleton)
        template_id = f"tmpl_{skeleton_hash[:12]}"
        cluster = clusters.setdefault(
            template_id,
            TemplateCluster(
                template_id=template_id,
                path_pattern="DOM skeleton",
                skeleton_hash=skeleton_hash,
            ),
        )
        cluster.cluster_size += 1
        cluster.all_urls.append(url)
        if len(cluster.sampled_urls) < max_per_cluster:
            cluster.sampled_urls.append(url)
    return [url for cluster in clusters.values() for url in cluster.sampled_urls], clusters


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
    """Extract semantic tag/role skeleton hierarchy from rendered DOM."""
    try:
        skeleton = page.evaluate(
            """() => {
              function getSkeleton(node, depth) {
                if (!node || depth > 7) return "";
                if (node.nodeType !== 1) return "";
                const tag = node.tagName.toLowerCase();
                if (["script", "style", "noscript", "svg"].includes(tag)) return "";
                const role = node.getAttribute("role") || "";
                const idAttr = node.id && !/\\d{4,}/.test(node.id) ? '#' + node.id : '';
                const item = role ? `${tag}[role=${role}]` : (idAttr ? `${tag}${idAttr}` : tag);

                const children = Array.from(node.children || [])
                  .map(c => getSkeleton(c, depth + 1))
                  .filter(Boolean);
                return `${item}(${children.join(",")})`;
              }
              return getSkeleton(document.body, 0) || "body()";
            }"""
        )
        return str(skeleton or "body()")
    except Exception:
        return "body()"


def compute_template_id(path_pattern: str, dom_skeleton: str) -> str:
    """Compute stable 16-character template ID from path pattern and DOM structure skeleton."""
    skeleton_hash = hashlib.sha256(dom_skeleton.encode("utf-8")).hexdigest()[:16]
    combined = f"{path_pattern}::{skeleton_hash}"
    template_hash = hashlib.sha256(combined.encode("utf-8")).hexdigest()[:12]
    return f"tmpl_{template_hash}"


def cluster_discovered_urls(
    urls: list[str],
    max_per_cluster: int = 3,
    skeletons: dict[str, str] | None = None,
) -> tuple[list[str], dict[str, TemplateCluster]]:
    """Cluster URLs, preferring rendered DOM skeletons when supplied."""
    if skeletons:
        return cluster_by_skeleton(
            {url: skeletons[url] for url in urls if url in skeletons},
            max_per_cluster=max_per_cluster,
        )
    clusters: dict[str, TemplateCluster] = {}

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
        if len(cluster.sampled_urls) < max_per_cluster:
            cluster.sampled_urls.append(url)

    sampled: list[str] = []
    for c in clusters.values():
        sampled.extend(c.sampled_urls)

    return sorted(sampled), clusters
