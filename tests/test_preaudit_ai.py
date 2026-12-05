"""Stable cross-scan AI reuse, bounded opt-in inference, and actual per-item errors."""

import json
from time import perf_counter

import pytest

from a11y_audit.ai.call_wrapper import AICallWrapper, ai_phase_budget, summarize_persisted_calls
from a11y_audit.ai.decorative import classify_review_queue_images
from a11y_audit.config import AppConfig
from a11y_audit.db.models import init_db
from tests.helpers import png_crop_b64


def make_scan(conn, run, count=20, *, crop=True):
    scan_id = conn.execute(
        "INSERT INTO scans (urls,config_json,output_dir) VALUES (?,?,?)",
        ('["https://fixture.example/page"]', '{}', f'isolated/{run}'),
    ).lastrowid
    page_id = conn.execute("INSERT INTO pages(scan_id,url) VALUES(?,?)",
                           (scan_id, 'https://fixture.example/page')).lastrowid
    for index in range(count):
        detail = {
            "html": f'<img id="chart-{index}" data-a11y-name-index="{run * 100 + index}" '
                    'src="/chart.png" alt="Chart">',
            "screenshot_crop_b64": png_crop_b64() if crop else None,
            "alt": "Chart", "heading_text": f"Metric {index}",
            "surrounding_text": f"Annual comparison for metric {index}",
            "screenshot_capture": {"status": "captured" if crop else "unavailable",
                                   "path": f"output/{run}/crop-{index}.png",
                                   "captured_at": str(run)},
            "scan_id": run, "finding_id": f"A11Y-{run}-{index}",
        }
        conn.execute(
            "INSERT INTO check_results(page_id,rule_id,result,criterion,detail) "
            "VALUES(?,?,?,?,?)", (page_id, 'alt-text-quality', 'NEEDS_REVIEW', '1.1.1',
                                  json.dumps(detail)),
        )
    conn.commit()
    return scan_id


def config(**kwargs):
    return AppConfig(vision_model="fixture-vision", **kwargs)


def provider(*args):
    return json.dumps({"verdict": "informative", "confidence": .91,
                       "reason": "Visible chart bars compare values in the supplied context.",
                       "uses_visible_evidence": True})


def test_two_scans_reuse_at_least_ninety_percent_despite_transient_ids_and_paths(tmp_path):
    database = tmp_path / 'cache.db'
    conn = init_db(database)
    first_scan = make_scan(conn, 1)
    first = AICallWrapper(config(), conn=conn, scan_id=first_scan)
    first.set_custom_caller(provider)
    classify_review_queue_images(conn, first_scan, first)
    assert first.calls_made == 20
    conn.close()

    # New connection and wrapper prove persistent SQLite reuse, rather than a
    # memory dictionary. Cache hits remain usable after both inference budgets expire.
    conn = init_db(database)
    second_scan = make_scan(conn, 2)
    second = AICallWrapper(config(), conn=conn, scan_id=second_scan, max_calls=0,
                           deadline=perf_counter() - 1)
    second.set_custom_caller(lambda *args: pytest.fail('cached fixture made a provider request'))
    classify_review_queue_images(conn, second_scan, second)
    assert second.cache_hit_ratio >= .9
    assert second.cache_hits == 20 and second.calls_made == 0
    details = [json.loads(row[0]) for row in conn.execute(
        "SELECT cr.detail FROM check_results cr JOIN pages p ON p.id=cr.page_id "
        "WHERE p.scan_id=?", (second_scan,))]
    assert all(detail['ai_status'] == 'CACHED' for detail in details)
    conn.close()


def test_no_pixels_never_enters_inference_or_creates_zero_confidence_advisory(tmp_path):
    conn = init_db(tmp_path / 'no-pixels.db')
    scan_id = make_scan(conn, 1, count=1, crop=False)
    caller = AICallWrapper(config(), conn=conn, scan_id=scan_id)
    caller.set_custom_caller(lambda *args: pytest.fail('missing pixels reached provider'))
    result = classify_review_queue_images(conn, scan_id, caller)
    detail_raw, confidence = conn.execute("SELECT detail,confidence FROM check_results").fetchone()
    detail = json.loads(detail_raw)
    assert caller.calls_made == caller.cache_lookups == 0
    assert caller.blocked_reason_distribution == {'missing_pixels': 1}
    assert detail['ai_status'] == 'BLOCKED' and detail['is_ai_draft'] is False
    assert confidence is None and result['vision_advisories_generated'] == 0
    persisted = summarize_persisted_calls(conn, scan_id)
    assert persisted['blocked_reason_distribution'] == {'missing_pixels': 1}
    assert persisted['cache_lookups'] == persisted['requests_sent_to_provider'] == 0
    conn.close()


def test_rule_opt_out_retains_deterministic_review_without_inference(tmp_path):
    conn = init_db(tmp_path / 'disabled.db')
    scan_id = make_scan(conn, 1, count=1)
    caller = AICallWrapper(config(ai_enabled_rules=[]), conn=conn, scan_id=scan_id)
    caller.set_custom_caller(lambda *args: pytest.fail('disabled rule reached provider'))
    classify_review_queue_images(conn, scan_id, caller)
    assert caller.calls_made == 0
    assert caller.blocked_reason_distribution == {'rule_not_enabled': 1}
    assert conn.execute('SELECT result FROM check_results').fetchone()[0] == 'NEEDS_REVIEW'
    conn.close()


def test_actual_timeout_is_visible_on_the_affected_occurrence(tmp_path):
    conn = init_db(tmp_path / 'timeout.db')
    scan_id = make_scan(conn, 1, count=1)
    caller = AICallWrapper(config(), conn=conn, scan_id=scan_id)

    def timeout(*args):
        raise TimeoutError('fixture response timed out')

    caller.set_custom_caller(timeout)
    classify_review_queue_images(conn, scan_id, caller)
    detail = json.loads(conn.execute('SELECT detail FROM check_results').fetchone()[0])
    assert caller.calls_made == 2 and caller.timeout_count == 2
    assert detail['ai_status'] == 'ERROR'
    assert detail['ai_error'] == {'type': 'TimeoutError', 'reason': 'fixture response timed out',
                                  'timed_out': True, 'request_sent': True}
    conn.close()


def test_default_fraction_and_explicit_live_test_override_keep_absolute_cap():
    assert ai_phase_budget(config(ai_wall_budget_fraction=0.2, ai_budget_seconds=300), 100) == 20
    assert ai_phase_budget(config(ai_wall_budget_fraction=0.2, ai_budget_seconds=300), 5000) == 300
    assert ai_phase_budget(config(ai_wall_budget_fraction=None, ai_budget_seconds=180), 1) == 180
    assert ai_phase_budget(config(ai_wall_budget_fraction=0), 100) == 0


def test_canonical_cache_keeps_authored_routes_and_selectors_but_drops_capture_paths():
    from a11y_audit.ai.cache_context import canonical_evidence

    source = {"path": "/investments", "stable_locator": "#portfolio",
              "screenshot_capture": {"path": "output/1/crop.png", "status": "captured"}}
    assert canonical_evidence(source) == {
        "path": "/investments", "stable_locator": "#portfolio",
        "screenshot_capture": {"status": "captured"},
    }


@pytest.mark.parametrize('change', ['model', 'prompt', 'context', 'pixels', 'rule'])
def test_cache_does_not_reuse_changed_semantic_input(change, tmp_path):
    from a11y_audit.ai.schemas import TriageResult

    caller = AICallWrapper(config(), model='one')
    caller.set_custom_caller(lambda *args: json.dumps({
        'verdict': 'confirmed', 'confidence': .9, 'reason': 'Observed source facts'}))
    base = dict(schema_cls=TriageResult, prompt_version='v1', image_b64=png_crop_b64())
    caller.ask('Rule policy', '{"target_html":"<button>Save</button>"}', **base)
    user = '{"target_html":"<button>Save</button>"}'
    if change == 'model':
        base['model_override'] = 'two'
    elif change == 'prompt':
        base['prompt_version'] = 'v2'
    elif change == 'context':
        user = '{"target_html":"<button>Delete</button>"}'
    elif change == 'pixels':
        base['image_b64'] = png_crop_b64(width=48, height=48)
    else:
        caller.rule_fingerprint = 'changed-rules'
    caller.ask('Rule policy', user, **base)
    assert caller.calls_made == 2 and caller.cache_hits == 0
