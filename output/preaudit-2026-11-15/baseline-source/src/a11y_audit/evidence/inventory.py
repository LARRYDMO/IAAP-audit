"""Reconciled image-item inventory, separate from accessibility judgments."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..url_utils import sanitize_url

CAPTURE_STATES = ("CAPTURED", "FAILED", "NOT_APPLICABLE", "SKIPPED", "TIMEOUT", "UNSUPPORTED")

INVENTORY_SCRIPT = r"""() => {
  const items = [];
  const selector = (el, kind, index) => {
    const id = el.id;
    if (id && document.querySelectorAll('#' + CSS.escape(id)).length === 1)
      return '#' + CSS.escape(id);
    el.setAttribute('data-a11y-capture-key', kind + index);
    return '[data-a11y-capture-key="' + kind + index + '"]';
  };
  const hidden = el => {
    for (let p = el; p; p = p.parentElement) {
      const s = getComputedStyle(p);
      if (p.hidden || s.display === 'none' || s.visibility === 'hidden' ||
          parseFloat(s.opacity || '1') === 0) return true;
    }
    return !el.getClientRects().length;
  };
  [...document.images].forEach((el, i) => items.push({
    selector: selector(el, 'img', i), image_index: i,
    source: el.currentSrc || el.src || '', image_type: 'img',
    hidden: hidden(el), alt: el.getAttribute('alt'),
    decorative: ['none', 'presentation'].includes(el.getAttribute('role')) ||
      el.getAttribute('aria-hidden') === 'true',
    width: el.naturalWidth || el.width, height: el.naturalHeight || el.height,
    aliases: [el.id ? '#' + CSS.escape(el.id) : '',
      'img[data-a11y-image-index="' + i + '"]',
      'img[data-a11y-imgtext-index="' + i + '"]'].filter(Boolean)
  }));
  [...document.querySelectorAll('*')].forEach((el, i) => {
    const image = getComputedStyle(el).backgroundImage;
    if (image && image !== 'none' && /url\(/i.test(image)) items.push({
      selector: selector(el, 'bg', i), source: image, image_type: 'css-background',
      hidden: hidden(el), aliases: []
    });
  });
  return items;
}"""


def init_capture_inventory(conn: sqlite3.Connection) -> None:
    """Add an inventory table without changing any historical scan rows."""
    conn.execute("""CREATE TABLE IF NOT EXISTS image_capture_records (
        id INTEGER PRIMARY KEY, scan_id INTEGER NOT NULL REFERENCES scans(id),
        page_id INTEGER NOT NULL REFERENCES pages(id), item_key TEXT NOT NULL,
        url TEXT NOT NULL, selector TEXT NOT NULL, image_source TEXT,
        image_type TEXT NOT NULL, capture_status TEXT NOT NULL,
        failure_reason TEXT, screenshot_location TEXT, evaluated_successfully INTEGER NOT NULL,
        attempts_json TEXT NOT NULL, observed_at TEXT NOT NULL,
        UNIQUE(scan_id, page_id, item_key)
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS image_capture_scan ON image_capture_records(scan_id)")


def _attempt(detail: dict[str, Any], row: Any) -> dict[str, Any] | None:
    if "pixels_captured" not in detail:
        return None
    captured = detail.get("pixels_captured") is True
    reason = str(detail.get("capture_failure_reason") or "")
    status = (
        "CAPTURED"
        if captured
        else ("TIMEOUT" if re.search(r"time.?out|timed out", reason, re.I) else "FAILED")
    )
    return {
        "check_id": row["id"],
        "rule_id": row["rule_id"],
        "selector": detail.get("stable_locator") or detail.get("selector"),
        "status": status,
        "method": detail.get("capture_method"),
        "methods_tried": detail.get("capture_methods_tried", []),
        "failure_reason": reason or None,
        "timestamp": row["created_at"],
    }


def record_page_image_inventory(
    page: Any,
    conn: sqlite3.Connection,
    page_id: int,
    scan_id: int,
    output_dir: str | Path,
) -> None:
    """Account for each DOM image/background, retaining all existing capture attempts.

    Valid text alternatives need no image-model call. Such items are SKIPPED,
    rather than silently missing from the denominator. Cross-origin frame images
    cannot be enumerated here; frame coverage remains an explicit limitation.
    """
    init_capture_inventory(conn)
    items = page.evaluate(INVENTORY_SCRIPT)
    if not isinstance(items, list):
        return
    rows = conn.execute(
        "SELECT id, rule_id, result, detail, created_at FROM check_results WHERE page_id = ?",
        (page_id,),
    ).fetchall()
    observations: list[tuple[dict[str, Any], Any]] = []
    for row in rows:
        try:
            detail = json.loads(row["detail"] or "{}")
        except (ValueError, TypeError):
            continue
        if isinstance(detail, dict):
            observations.append((detail, row))
    image_dir = Path(output_dir) / str(scan_id) / "image-captures"
    observed_at = datetime.now(UTC).isoformat()
    url = sanitize_url(str(getattr(page, "url", "")))
    for item in items:
        if not isinstance(item, dict) or not item.get("selector"):
            continue
        selector = str(item["selector"])
        aliases = set(item.get("aliases") or []) | {selector}
        matches = [
            (d, r)
            for d, r in observations
            if str(d.get("stable_locator") or d.get("selector") or "") in aliases
        ]
        attempts = [a for d, r in matches if (a := _attempt(d, r)) is not None]
        status = "SKIPPED"
        reason: str | None = "Pixel analysis was not needed or not implemented for this item."
        location: str | None = None
        captured_detail = next((d for d, _ in matches if d.get("pixels_captured") is True), None)
        if captured_detail:
            status, reason = "CAPTURED", None
            crop = captured_detail.get("screenshot_crop_b64")
            if not crop:
                status, reason = (
                    "FAILED",
                    "Capture was reported but no stored pixel evidence is available.",
                )
            if crop:
                try:
                    image_dir.mkdir(parents=True, exist_ok=True)
                    data = base64.b64decode(str(crop).split(",")[-1], validate=True)
                    from .image import decode_image_bytes

                    decode_image_bytes(data)
                    target = image_dir / (hashlib.sha256(data).hexdigest()[:20] + ".png")
                    target.write_bytes(data)
                    location = str(target.relative_to(Path(output_dir)))
                except (ValueError, OSError):
                    status, reason = "FAILED", "Stored capture could not be decoded or saved."
        elif attempts:
            status = "TIMEOUT" if any(a["status"] == "TIMEOUT" for a in attempts) else "FAILED"
            reason = (
                "; ".join(
                    dict.fromkeys(
                        str(a["failure_reason"]) for a in attempts if a.get("failure_reason")
                    )
                )
                or "Capture did not produce usable pixels."
            )
        elif item.get("hidden") or item.get("decorative"):
            status, reason = "NOT_APPLICABLE", "Hidden or explicitly decorative item."
        elif item.get("image_type") == "css-background":
            status, reason = "UNSUPPORTED", "CSS background meaning/pixel capture requires review."
        elif not item.get("source"):
            status, reason = "NOT_APPLICABLE", "No image source is present."
        key = hashlib.sha256(selector.encode()).hexdigest()
        existing = conn.execute(
            "SELECT attempts_json FROM image_capture_records "
            "WHERE scan_id = ? AND page_id = ? AND item_key = ?",
            (scan_id, page_id, key),
        ).fetchone()
        if existing:
            previous = json.loads(existing["attempts_json"] or "[]")
            attempts = list(
                {json.dumps(a, sort_keys=True): a for a in previous + attempts}.values()
            )
        conn.execute(
            """INSERT INTO image_capture_records
            (scan_id, page_id, item_key, url, selector, image_source, image_type,
             capture_status, failure_reason, screenshot_location, evaluated_successfully,
             attempts_json, observed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(scan_id, page_id, item_key) DO UPDATE SET
                capture_status=excluded.capture_status, failure_reason=excluded.failure_reason,
                screenshot_location=excluded.screenshot_location,
                evaluated_successfully=excluded.evaluated_successfully,
                attempts_json=excluded.attempts_json, observed_at=excluded.observed_at""",
            (
                scan_id,
                page_id,
                key,
                url,
                selector,
                sanitize_url(str(item.get("source") or "")),
                item.get("image_type", "img"),
                status,
                reason,
                location,
                int(any(r["result"] in {"PASS", "FAIL"} for _, r in matches)),
                json.dumps(attempts),
                observed_at,
            ),
        )


def image_inventory_summary(conn: sqlite3.Connection, scan_id: int) -> dict[str, Any] | None:
    """Return one reconciled denominator and the complete occurrence inventory."""
    try:
        rows = conn.execute(
            "SELECT * FROM image_capture_records WHERE scan_id = ? ORDER BY page_id, id",
            (scan_id,),
        ).fetchall()
    except sqlite3.OperationalError:
        return None
    if not rows:
        return None
    items = [dict(row) for row in rows]
    counts = Counter(item["capture_status"] for item in items)
    for item in items:
        item["attempts"] = json.loads(item.pop("attempts_json"))
    outcomes = {state: counts[state] for state in CAPTURE_STATES}
    assert sum(outcomes.values()) == len(items)
    return {
        "total": len(items),
        "status_counts": outcomes,
        "pixels_captured": counts["CAPTURED"],
        "no_pixels_captured": counts["FAILED"] + counts["TIMEOUT"],
        "not_attempted": sum(counts[s] for s in ("SKIPPED", "NOT_APPLICABLE", "UNSUPPORTED")),
        "items": items,
        "accounting_basis": "Unique DOM image/background items on inspected pages",
        "limitations": "Cross-origin frame contents and unrendered dynamic states require review.",
    }
