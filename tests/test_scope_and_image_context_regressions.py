"""Raw reference identities and each image's actual semantic evidence survive reuse."""

import json
from unittest.mock import patch

from a11y_audit.ai.call_wrapper import AICallWrapper
from a11y_audit.ai.decorative import classify_image_purpose, classify_review_queue_images
from a11y_audit.config import AppConfig
from a11y_audit.db.models import init_db
from a11y_audit.report.builder import build_manual_review_queue
from tests.helpers import png_crop_b64


def test_source_scope_can_include_a_real_unsuffixed_third_page():
    urls = ['https://example.test/view?token=one', 'https://example.test/view?token=two',
            'https://example.test/view']
    row = build_manual_review_queue([{
        'id': 1, 'rule_id': 'consistent-help', 'criterion': '3.2.6', 'url': 'Cross-page',
        'detail': 'Compare recorded help', 'raw_detail': {'page_urls': urls},
    }], [])[0]
    assert row['page_reference_count'] == 3
    assert row['unique_display_url_count'] == 1


def test_query_distinct_individual_occurrences_keep_both_actual_page_urls():
    items = [{
        'id': number, 'rule_id': 'consistent-help', 'criterion': '3.2.6', 'url': url,
        'detail': 'Compare this page', 'raw_detail': {'description': 'Actual page check'},
    } for number, url in enumerate([
        'https://example.test/view?token=one', 'https://example.test/view?token=two',
    ], start=1)]
    row = build_manual_review_queue(items, [])[0]
    assert row['page_reference_count'] == 2
    assert row['unique_display_url_count'] == 1


def _add_image(conn, scan_id, page_url, heading):
    page_id = conn.execute('INSERT INTO pages(scan_id,url) VALUES(?,?)',
                           (scan_id, page_url)).lastrowid
    detail = {
        'html': '<img src="/chart.png" alt="">', 'screenshot_crop_b64': png_crop_b64(),
        'heading_text': heading, 'parent_accessible_name': 'Report preview',
        'surrounding_text': 'Review the image next to its section heading.',
    }
    conn.execute('INSERT INTO check_results(page_id,rule_id,criterion,result,detail) '
                 "VALUES(?,'alt-text-quality','1.1.1','NEEDS_REVIEW',?)",
                 (page_id, json.dumps(detail)))


def test_same_pixels_different_headings_reach_model_and_keep_distinct_advisories(tmp_path):
    conn = init_db(tmp_path / 'context.db')
    conn.execute("INSERT INTO scans(id,urls) VALUES(1,'[]')")
    for index, heading in enumerate(['Purchase summary', 'Service availability']):
        _add_image(conn, 1, f'https://example.test/page-{index}', heading)
    requests = []

    def provider(system, prompt, pixels, schema):
        requests.append(prompt)
        heading = next(label for label in ['Purchase summary', 'Service availability']
                       if label in prompt)
        assert 'Report preview' in prompt
        return json.dumps({'verdict': 'informative', 'confidence': .92,
                           'reason': f'The visible image is contextualized by {heading}.',
                           'uses_visible_evidence': True})

    caller = AICallWrapper(AppConfig(vision_model='fixture-vision'), conn=conn, scan_id=1)
    caller.set_custom_caller(provider)
    stats = classify_review_queue_images(conn, 1, caller)
    assert len(requests) == caller.calls_made == 2
    assert caller.cache_hits == caller.grouped_reuse_count == 0
    assert stats['unique_visuals'] == 1 and stats['semantic_contexts'] == 2
    details = [json.loads(row[0]) for row in conn.execute('SELECT detail FROM check_results')]
    assert 'Purchase summary' in details[0]['ai_reason']
    assert 'Service availability' in details[1]['ai_reason']
    conn.close()


def test_provider_cache_reuse_preserves_separate_page_classification_and_evidence(tmp_path):
    conn = init_db(tmp_path / 'shared.db')
    conn.execute("INSERT INTO scans(id,urls) VALUES(1,'[]')")
    urls = ['https://example.test/one', 'https://example.test/two']
    for url in urls:
        _add_image(conn, 1, url, 'Shared brand identity')
    caller = AICallWrapper(AppConfig(vision_model='fixture-vision'), conn=conn, scan_id=1)
    caller.set_custom_caller(lambda *args: json.dumps({
        'verdict': 'informative', 'confidence': .92, 'uses_visible_evidence': True,
        'reason': 'The visible brand image conveys organization identity.',
    }))
    with patch('a11y_audit.ai.decorative.classify_image_purpose',
               wraps=classify_image_purpose) as classify:
        stats = classify_review_queue_images(conn, 1, caller)
    assert classify.call_count == 2
    classified_pages = [call.kwargs['evidence_metadata']['page_url']
                        for call in classify.call_args_list]
    assert classified_pages == urls
    assert caller.calls_made == caller.cache_hits == 1
    assert caller.grouped_reuse_count == 0
    assert stats['unique_visuals'] == 1 and stats['semantic_contexts'] == 2
    details = [json.loads(row[0]) for row in conn.execute('SELECT detail FROM check_results')]
    assert [detail['page_url'] for detail in details] == urls
    assert [detail['ai_status'] for detail in details] == ['COMPLETED', 'CACHED']
    conn.close()


def test_timeout_narrative_uses_actual_failure_without_claiming_invalid_json():
    caller = AICallWrapper(AppConfig(vision_model='fixture-vision'), max_calls=2)

    def timeout(*args):
        raise TimeoutError('fixture provider timed out')

    caller.set_custom_caller(timeout)
    decision = classify_image_purpose(
        caller, '<img src="chart.png" alt="">', png_crop_b64(),
        evidence_metadata={'heading_text': 'Quarterly revenue'},
    )
    assert caller.requests_sent_to_provider == 2
    assert decision.ai_status == 'ERROR' and decision.ai_error['timed_out']
    assert decision.classification == 'needs_human' and decision.confidence is None
    assert 'timed out' in decision.reason
    assert 'invalid JSON' not in decision.reason
