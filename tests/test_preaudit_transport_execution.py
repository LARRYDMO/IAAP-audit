"""Reproductions for the pre-audit remediation transport and coverage contract."""

import pytest

from a11y_audit.crawler.clustering import cluster_discovered_urls, compute_template_id
from a11y_audit.crawler.execution import execution_coverage
from a11y_audit.safety import is_test_staging_url
from a11y_audit.scope import Journey, ScopeProfile


def _completed(**changes):
    value = {"status": "completed", "loaded": True, "navigation_attempted": True,
             "audit_mode": "deterministic", "render_quality": "OK",
             "required_stages": ["checks"], "completed_stages": ["checks"]}
    value.update(changes)
    return value


def test_http_failure_never_counts_as_a_full_pipeline():
    assert execution_coverage(_completed(http_status=500)) == "FAILED"


def test_persistent_shell_never_counts_as_a_full_pipeline():
    assert execution_coverage(_completed(page_state="PARTIAL")) == "PARTIAL"


def test_structurally_identical_biographies_share_a_template():
    skeleton = "body(header(nav(a())),main(article(h1(),p(),img())),footer(a()))"
    assert compute_template_id("/people/alice", skeleton) == compute_template_id(
        "/people/bob", skeleton
    )


def test_unobserved_skeleton_is_not_silently_discarded():
    urls = ["https://public.example/alice", "https://public.example/bob"]
    sampled, clusters = cluster_discovered_urls(urls, skeletons={urls[0]: "body(main(h1()))"})
    assert set(sampled) == set(urls)
    assert sum(cluster.cluster_size for cluster in clusters.values()) == 2


def test_grievance_journey_matches_document_content_not_just_slug():
    scope = ScopeProfile(journeys=[Journey(
        "Grievance redressal", priority="critical", url_patterns=["/grievance"],
        documents=["complaint", "escalation", "investor charter"],
    )])
    assert scope.match_page("https://public.example/nwp_regulatory_notice", html=(
        '<main><h1>Regulatory notices</h1><a href="/Escalation_Matrix.pdf">'
        'Escalation Matrix</a><a href="mailto:complaints@example.com">Complaints</a></main>'
    )) == ["Grievance redressal"]


@pytest.mark.parametrize("url", [
    "https://public.example/people/dummy-person", "https://public.example/xss-fixture",
    "http://169.254.169.254/latest/meta-data/",
])
def test_suspected_test_content_and_metadata_are_flagged(url):
    assert is_test_staging_url(url)


@pytest.mark.parametrize('status,markup,state', [
    (500, '<main>500 - An unexpected error occurred</main>', 'FAILED'),
    (200, '<main>500 - An unexpected error occurred</main>', 'PARTIAL'),
    (200, '<div id="app"><main aria-busy="true">Loading...</main></div>', 'PARTIAL'),
    (200, '<main>Short page</main>', 'PARTIAL'),
    (200, '<main>' + 'Readable page content. ' * 20 + '</main>', 'OK'),
])
def test_actual_browser_records_final_http_and_rendered_body(monkeypatch, status, markup, state):
    from a11y_audit.config import AppConfig
    from a11y_audit.crawler.browser import chromium_context, load_page

    monkeypatch.setattr('a11y_audit.crawler.browser.validate_url', lambda *args: None)
    config = AppConfig()
    with chromium_context(config) as context:
        context.route('**/*', lambda route: route.fulfill(
            status=status, content_type='text/html', body=markup))
        page = load_page(context, 'https://public.example/page', config, {'public.example'})
        metadata = page.audit_navigation
        assert metadata['http_status'] == status
        assert metadata['body_length'] == len(page.inner_text('body').strip())
        assert metadata['page_state'] == state
        assert metadata['redirect_chain'] == [
            {'url': 'https://public.example/page', 'status': status}]
        page.close()


def test_discovery_http_failure_survives_into_report_and_navigation_warning(tmp_path, monkeypatch):
    import json
    from contextlib import contextmanager

    from a11y_audit.checks._common import persist_result
    from a11y_audit.config import AppConfig
    from a11y_audit.crawler.browser import chromium_context
    from a11y_audit.crawler.execution import mark_execution_stage
    from a11y_audit.db.models import get_connection
    from a11y_audit.report.builder import render_report_html
    from a11y_audit.scan import run_scan

    error = '500- An unexpected error occurred'
    assert len(error.encode()) == 33
    good = ('<title>Readiness fixture</title><header><nav><a href="/error">Investments</a>'
            '</nav></header><main><h1>Real page</h1><p>' + 'Meaningful content. ' * 30
            + '</p></main>')

    @contextmanager
    def routed(config):
        with chromium_context(config) as context:
            context.route('**/*', lambda route: route.fulfill(
                status=500 if route.request.url.endswith('/error') else 200,
                content_type='text/html',
                body=error if route.request.url.endswith('/error') else good,
            ))
            yield context

    def observed_check(page, conn, page_id, *args, execution=None, **kwargs):
        persist_result(conn, page_id, rule_id='landmark-one-main', criterion='1.3.1',
                       result='PASS', selector='main', detail={'description': 'Main observed'})
        execution['render_quality'] = 'OK'
        mark_execution_stage(execution, 'deterministic_pipeline')
        conn.execute("UPDATE pages SET render_quality='OK' WHERE id=?", (page_id,))

    monkeypatch.setattr('a11y_audit.safety.resolve_and_check_host', lambda host: True)
    monkeypatch.setattr('a11y_audit.scan.chromium_context', routed)
    monkeypatch.setattr('a11y_audit.crawler.discovery.chromium_context', routed)
    monkeypatch.setattr('a11y_audit.scan._run_deterministic', observed_check)
    config = AppConfig(database_path=str(tmp_path / 'audit.db'), page_delay_seconds=0,
                       max_pages_per_site=2, max_depth=1)
    result = run_scan(['https://public.example/ok'], config, authorized={'public.example'},
                      output_dir=tmp_path / 'out', mode='deterministic')
    with get_connection(config.database_path) as conn:
        records = conn.execute('SELECT content FROM evidence WHERE evidence_type=?',
                               ('page_execution',)).fetchall()
        executions = [json.loads(row[0]) for row in records]
        assert len(executions) == 2
        failed = next(value for value in executions if value.get('http_status') == 500)
        assert failed['body_length'] == 33
        assert execution_coverage(failed) == 'FAILED'
        assert not conn.execute('SELECT 1 FROM check_results WHERE page_id=?',
                                (failed['page_id'],)).fetchone()
        saved = json.loads(conn.execute('SELECT config_json FROM scans WHERE id=?',
                                        (result.scan_id,)).fetchone()[0])
        assert any(item['type'] == 'SITE_DEFECT' and '500' in item['message']
                   for item in saved['tool_warnings'])
        html = render_report_html(conn, result.scan_id)
        assert 'Pages that could not be evaluated' in html
        assert 'HTTP 500' in html


def test_twenty_five_full_and_one_failed_pipeline_reconcile():
    from a11y_audit.crawler.execution import summarize_page_execution

    records = {index: _completed(page_state='OK') for index in range(25)}
    records[25] = _completed(http_status=500, body_length=33, page_state='FAILED')
    summary = summarize_page_execution(records, 26)
    assert summary['fully_audited'] == 25
    assert summary['failed'] == 1
    assert summary['partially_audited'] == 0


def test_discovered_content_keeps_template_skipped_grievance_page_in_scope(tmp_path):
    import json

    from a11y_audit.db import repo
    from a11y_audit.db.models import init_db
    from a11y_audit.scope import apply_scope_to_scan

    url = 'https://public.example/nwp_regulatory_notice'
    config = {'discovered_page_content': {url: {'title': 'Regulatory notices',
              'content_signals': [{'kind': 'link_destination',
                                   'value': '/Escalation_Matrix.pdf'}]}}}
    with init_db(tmp_path / 'audit.db') as conn:
        scan = repo.create_scan(conn, [url], config, str(tmp_path))
        page = repo.create_page(conn, scan, url)
        conn.execute("UPDATE pages SET status='skipped_template_cluster' WHERE id=?", (page,))
        apply_scope_to_scan(conn, scan, ScopeProfile(journeys=[Journey('Grievance redressal')]))
        row = conn.execute('SELECT in_scope,journeys FROM pages WHERE id=?', (page,)).fetchone()
        assert row['in_scope'] == 1 and json.loads(row['journeys']) == ['Grievance redressal']
        matches = json.loads(conn.execute(
            "SELECT content FROM evidence WHERE page_id=? AND evidence_type='journey_matches'",
            (page,)).fetchone()[0])
        assert matches[0]['signal'] == 'link_destination'


def test_eight_actual_biographies_share_one_observed_template():
    from pathlib import Path

    from playwright.sync_api import sync_playwright

    from a11y_audit.crawler.clustering import cluster_by_skeleton, extract_dom_skeleton

    markup = (Path(__file__).resolve().parents[1] / 'fixtures/people-template.html').read_text()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        skeletons = {}
        for index in range(8):
            page.set_content(markup.replace('Person', f'Person {index}'))
            skeletons[f'https://public.example/people/person-{index}'] = extract_dom_skeleton(page)
        browser.close()
    sampled, clusters = cluster_by_skeleton(skeletons, max_per_cluster=3)
    assert len(clusters) == 1 and len(sampled) == 3
    assert next(iter(clusters.values())).cluster_size == 8


def test_different_measured_contrast_pairs_cannot_share_a_fix_group():
    from a11y_audit.decision.fingerprint import group_findings_by_root_cause

    first = {'id': 'first', 'rule_id': 'color-contrast', 'selector': '#hero',
             'url': 'https://public.example/a', 'detail': {
                 'fg_color': '#ffffff', 'bg_color': '#eeeeee', 'required_ratio': 4.5}}
    second = {**first, 'id': 'second', 'url': 'https://public.example/b', 'detail': {
        'fg_color': '#777777', 'bg_color': '#ffffff', 'required_ratio': 4.5}}
    assert len(group_findings_by_root_cause([first, second])) == 2
    assert len(group_findings_by_root_cause([first, {**first, 'id': 'third',
               'url': 'https://public.example/c'}])) == 1


def test_failed_render_does_not_invent_an_http_200_site_defect(tmp_path, monkeypatch):
    import json

    from a11y_audit.crawler.scan_warnings import record_scan_warnings
    from a11y_audit.db import repo
    from a11y_audit.db.models import init_db

    url = 'https://public.example/blank'
    monkeypatch.setattr('a11y_audit.crawler.scan_warnings.load_page_execution', lambda *args: {
        1: {'requested_url': url, 'coverage': 'FAILED', 'http_status': 200,
            'navigation_attempted': True}})
    with init_db(tmp_path / 'audit.db') as conn:
        scan = repo.create_scan(conn, [url], {}, str(tmp_path))
        record_scan_warnings(conn, scan, [{'url': url, 'header_links': [url]}], [])
        config = json.loads(conn.execute('SELECT config_json FROM scans WHERE id=?',
                                         (scan,)).fetchone()[0])
        assert not any(item['type'] == 'SITE_DEFECT' for item in config['tool_warnings'])
