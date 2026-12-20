"""Check WCAG 2.2 source anchors against the W3C recommendation."""

from __future__ import annotations

import argparse
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen

import yaml

W3C_URL = "https://www.w3.org/TR/WCAG22/"


class _IdParser(HTMLParser):
    """Collect HTML element IDs from the recommendation."""

    def __init__(self) -> None:
        super().__init__()
        self.ids: set[str] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.ids.update(value for name, value in attrs if name == "id" and value)


class _CriterionParser(HTMLParser):
    """Extract success criterion number, title, and conformance level."""

    def __init__(self) -> None:
        super().__init__()
        self.criteria: dict[str, tuple[str, str]] = {}
        self._current_id: str | None = None
        self._current_number: str | None = None
        self._in_heading = False
        self._in_level = False
        self._heading: list[str] = []
        self._level: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if tag == "h4" and attributes.get("id", "").startswith("x"):
            self._in_heading = True
            self._heading = []
        elif tag == "p" and "conformance-level" in attributes.get("class", "").split():
            self._in_level = True
            self._level = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "h4" and self._in_heading:
            text = " ".join(" ".join(self._heading).split())
            match = re.match(r"Success Criterion ([0-9.]+)\s+(.+)", text)
            if match:
                self._current_number = match.group(1)
                self._current_id = self._current_number
                self._heading = [match.group(2)]
            self._in_heading = False
        elif tag == "p" and self._in_level:
            level = " ".join(" ".join(self._level).split())
            match = re.search(r"Level ([A-Z]+)", level)
            if self._current_id and match:
                self.criteria[self._current_id] = (
                    " ".join(self._heading).strip(),
                    match.group(1),
                )
            self._in_level = False

    def handle_data(self, data: str) -> None:
        if self._in_heading:
            self._heading.append(data)
        elif self._in_level:
            self._level.append(data)


def fetch_ids(url: str = W3C_URL) -> set[str]:
    """Fetch a W3C page and return its element IDs."""
    request = Request(url, headers={"User-Agent": "a11y-audit-anchor-check/1.0"})
    with urlopen(request, timeout=30) as response:
        parser = _IdParser()
        parser.feed(response.read().decode("utf-8"))
    return parser.ids


def fetch_criteria(url: str = W3C_URL) -> dict[str, tuple[str, str]]:
    """Fetch success criterion titles and levels from the W3C page."""
    request = Request(url, headers={"User-Agent": "a11y-audit-anchor-check/1.0"})
    with urlopen(request, timeout=30) as response:
        parser = _CriterionParser()
        parser.feed(response.read().decode("utf-8"))
    return parser.criteria


def configured_anchors(criteria_path: Path) -> list[tuple[str, str]]:
    """Return criterion IDs and configured URL fragments."""
    data = yaml.safe_load(criteria_path.read_text(encoding="utf-8")) or {}
    return [
        (item["id"], item["source_url"].rsplit("#", 1)[-1])
        for item in data.get("criteria", [])
        if isinstance(item.get("source_url"), str)
    ]


def configured_criteria(criteria_path: Path) -> dict[str, tuple[str, str]]:
    """Return configured criterion titles and levels."""
    data = yaml.safe_load(criteria_path.read_text(encoding="utf-8")) or {}
    return {item["id"]: (item["title"], item["level"]) for item in data.get("criteria", [])}


def main() -> int:
    """Print missing configured anchors and return a shell status."""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--level", choices=["AA", "AAA"], default="AA",
        help="Validate A/AA, or include the additional AAA inventory.",
    )
    parser.add_argument(
        "--criteria",
        type=Path,
        default=Path("config/wcag22_criteria.yaml"),
    )
    args = parser.parse_args()
    ids = fetch_ids()
    w3c_criteria = fetch_criteria()
    configured = configured_anchors(args.criteria)
    configured_metadata = configured_criteria(args.criteria)
    if args.level == "AAA":
        aaa_path = Path("config/wcag22_aaa_criteria.yaml")
        configured.extend(configured_anchors(aaa_path))
        configured_metadata.update(configured_criteria(aaa_path))
    missing = [(criterion, anchor) for criterion, anchor in configured if anchor not in ids]
    w3c_a_aa = {
        criterion: metadata
        for criterion, metadata in w3c_criteria.items()
        if metadata[1] in ({"A", "AA", "AAA"} if args.level == "AAA" else {"A", "AA"})
    }
    missing_criteria = sorted(set(w3c_a_aa) - set(configured_metadata))
    extra_criteria = sorted(set(configured_metadata) - set(w3c_a_aa))
    metadata_mismatches = sorted(
        (criterion, configured_metadata[criterion], w3c_a_aa[criterion])
        for criterion in set(configured_metadata) & set(w3c_a_aa)
        if configured_metadata[criterion] != w3c_a_aa[criterion]
    )
    print(f"Fetched {len(ids)} element IDs from {W3C_URL}")
    print(f"Checked {len(configured)} configured source_url anchors")
    if missing:
        print("Missing anchors:")
        for criterion, anchor in missing:
            print(f"- {criterion}: #{anchor}")
    else:
        print("Missing anchors: none")
    print(f"Found {len(w3c_a_aa)} W3C criteria through Level {args.level}")
    print("Missing criteria: " + (", ".join(missing_criteria) if missing_criteria else "none"))
    print("Extra criteria: " + (", ".join(extra_criteria) if extra_criteria else "none"))
    if metadata_mismatches:
        print("Metadata mismatches:")
        for criterion, configured_value, w3c_value in metadata_mismatches:
            print(f"- {criterion}: YAML={configured_value!r}; W3C={w3c_value!r}")
    else:
        print("Metadata mismatches: none")
    return int(bool(missing or missing_criteria or extra_criteria or metadata_mismatches))


if __name__ == "__main__":
    raise SystemExit(main())
