"""Site defects and content hygiene are tool warnings, not invented WCAG criteria."""

from __future__ import annotations

import json
import sqlite3
from typing import Any
from urllib.parse import urldefrag

from ..safety import is_test_staging_url
from ..url_utils import sanitize_url
from .execution import load_page_execution


def record_scan_warnings(conn: sqlite3.Connection, scan_id: int,
                         page_shapes: list[dict[str, Any]], ledger: list[dict[str, Any]]) -> None:
    """Persist measured navigation failures and suspicious URLs without hiding findings."""
    records = load_page_execution(conn, scan_id)
    attempted = sum(bool(value.get('navigation_attempted')) for value in records.values())
    warnings = []
    for value in records.values():
        status = value.get('http_status')
        if value.get('coverage') != 'FAILED' or type(status) is not int or status < 400:
            continue
        target = urldefrag(value['requested_url'])[0].rstrip('/')
        referring = [shape['url'] for shape in page_shapes if target in {
            urldefrag(link)[0].rstrip('/') for link in shape.get('header_links', [])
        }]
        if attempted and len(referring) / attempted >= .5:
            warnings.append({'type': 'SITE_DEFECT', 'url': sanitize_url(target),
                             'message': f'Page in primary navigation returns HTTP {status}',
                             'details': {'linked_from_sampled_pages': len(referring),
                                         'sampled_pages': attempted,
                                         'source_pages': [sanitize_url(url) for url in referring]}})
    suspected = sorted({str(item.get('url') or '') for item in ledger
                        if is_test_staging_url(str(item.get('url') or ''))})
    if suspected:
        sanitized_urls = [sanitize_url(url) for url in suspected]
        preview = ", ".join(sanitized_urls[:8])
        suffix = f" (+{len(sanitized_urls) - 8} more)" if len(sanitized_urls) > 8 else ""
        warnings.append({
            'type': 'CONTENT_HYGIENE',
            'url': sanitized_urls[0],
            'urls': sanitized_urls,
            'message': (
                f'Likely non-production content ({len(sanitized_urls)} URL(s)) — '
                f'confirm with site owner before counting findings: {preview}{suffix}'
            ),
            'details': {'flag': 'SUSPECTED_TEST_CONTENT', 'urls': sanitized_urls},
        })
    row = conn.execute('SELECT config_json FROM scans WHERE id=?', (scan_id,)).fetchone()
    config = json.loads(row[0] or '{}')
    config['tool_warnings'] = warnings
    config['suspected_test_content_urls'] = [sanitize_url(url) for url in suspected]
    conn.execute('UPDATE scans SET config_json=? WHERE id=?', (json.dumps(config), scan_id))
    conn.commit()
