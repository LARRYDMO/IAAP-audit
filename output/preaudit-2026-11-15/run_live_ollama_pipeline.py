"""Real browser -> deterministic semantic finding -> bounded local AI -> all exports.

Loopback authorization is confined to this fixture. No production policy changes.
This is a synthetic integration test, not an accuracy evaluation.
"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from time import perf_counter

from pypdf import PdfReader

from a11y_audit import safety
from a11y_audit.ai.call_wrapper import summarize_persisted_calls
from a11y_audit.config import AppConfig
from a11y_audit.db.models import get_connection
from a11y_audit.provenance import engine_provenance
from a11y_audit.scan import run_scan

OUTPUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('output/preaudit-2026-11-15/live-ollama-pipeline')
OUTPUT.mkdir(parents=True, exist_ok=False)
MARKUP = b'''<!doctype html><html lang="en"><head><title>Semantic fixture</title></head>
<body><main><h1>Resource catalog</h1><p>The fixture records an ambiguous resource link.
Its meaning requires contextual review; this text is synthetic test evidence.
This deliberately ambiguous link belongs to an engineering test fixture. The paragraph
provides enough rendered content for readiness assessment while leaving the link
wording ambiguous for the semantic detector. No production content is being judged.</p>
<a id="ambiguous" href="/resource" style="display:inline-block;padding:16px">Click here</a>
</main></body></html>'''


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == '/semantic-fixture' else 404)
        self.send_header('Content-Type', 'text/html')
        self.end_headers()
        self.wfile.write(MARKUP)

    def log_message(self, *args):
        pass


server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
thread = Thread(target=server.serve_forever, daemon=True)
thread.start()
url = f'http://localhost:{server.server_port}/semantic-fixture'
original_resolver = safety.resolve_and_check_host
safety.resolve_and_check_host = lambda host: host == 'localhost'
config = AppConfig(
    database_path=str(OUTPUT / 'scan.db'), model='qwen2.5:7b', vision_model='',
    max_pages_per_site=1, max_depth=0, page_delay_seconds=0,
    ai_max_inference_calls=1, ai_budget_seconds=180, ai_wall_budget_fraction=None,
    ai_enabled_rules=["link-button-clarity"], ai_max_output_tokens=700,
    ollama_timeout_seconds=60, ollama_cold_start_timeout_seconds=150,
)
started = perf_counter()
try:
    result = run_scan([url], config, authorized={'localhost'}, output_dir=OUTPUT / 'raw',
                      report_path=OUTPUT / 'report.pdf', mode='full',
                      exclude_test_urls=False, progress=print)
finally:
    safety.resolve_and_check_host = original_resolver
    server.shutdown()
    server.server_close()
    thread.join()
report = json.loads((OUTPUT / 'report.json').read_text(encoding='utf-8'))
with get_connection(config.database_path) as conn:
    telemetry = summarize_persisted_calls(conn, result.scan_id)
    observation = [dict(row) for row in conn.execute(
        "SELECT f.finding_status,cr.result,f.rule_id FROM findings f "
        "JOIN check_results cr ON cr.id=f.check_result_id WHERE f.rule_id='link-button-clarity'"
    )]
assertions = {
    'actual_successful_provider_response': telemetry['successful_responses'] >= 1,
    'one_request_budget_respected': telemetry['requests_sent_to_provider'] == 1,
    'original_failure_remains_open': bool(observation) and all(
        row['finding_status'] == 'OPEN' and row['result'] == 'FAIL' for row in observation),
    'zero_invented_human_reviews': report['ai_advisories']['review_decisions'] == 0,
    'all_exports_exist': all((OUTPUT / f'report{ext}').is_file()
                             for ext in ('.pdf', '.html', '.json', '.jira.csv')),
    'page_pipeline_completed': report['page_execution_summary']['fully_audited'] == 1,
    'captures_reconcile': report['screenshot_accounting']['reconciles'] is True,
}
payload = {
    'purpose': __doc__, 'runtime_seconds': round(perf_counter() - started, 3),
    'engine_provenance': engine_provenance(), 'model': config.model,
    'telemetry': telemetry, 'assertions': assertions,
    'advisory_states': report['ai_advisories']['state_counts'],
    'observations': observation, 'pdf_pages': len(PdfReader(OUTPUT / 'report.pdf').pages),
    'timings': result.timings,
}
(OUTPUT / 'results.json').write_text(json.dumps(payload, indent=2), encoding='utf-8')
print(json.dumps({key: payload[key] for key in ('runtime_seconds', 'telemetry', 'assertions')}))
raise SystemExit(int(not all(assertions.values())))



