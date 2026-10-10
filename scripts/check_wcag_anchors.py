"""Check WCAG 2.2 source anchors against the W3C recommendation."""

from __future__ import annotations

import argparse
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


def fetch_ids(url: str = W3C_URL) -> set[str]:
    """Fetch a W3C page and return its element IDs."""
    request = Request(url, headers={"User-Agent": "a11y-audit-anchor-check/1.0"})
    with urlopen(request, timeout=30) as response:
        parser = _IdParser()
        parser.feed(response.read().decode("utf-8"))
    return parser.ids


def configured_anchors(criteria_path: Path) -> list[tuple[str, str]]:
    """Return criterion IDs and configured URL fragments."""
    data = yaml.safe_load(criteria_path.read_text(encoding="utf-8")) or {}
    return [
        (item["id"], item["source_url"].rsplit("#", 1)[-1])
        for item in data.get("criteria", [])
        if isinstance(item.get("source_url"), str)
    ]


def main() -> int:
    """Print missing configured anchors and return a shell status."""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--criteria",
        type=Path,
        default=Path("config/wcag22_criteria.yaml"),
    )
    args = parser.parse_args()
    ids = fetch_ids()
    configured = configured_anchors(args.criteria)
    missing = [(criterion, anchor) for criterion, anchor in configured if anchor not in ids]
    print(f"Fetched {len(ids)} element IDs from {W3C_URL}")
    print(f"Checked {len(configured)} configured source_url anchors")
    if missing:
        print("Missing anchors:")
        for criterion, anchor in missing:
            print(f"- {criterion}: #{anchor}")
        return 1
    print("Missing anchors: none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
