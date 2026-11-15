"""One-page live Neo regulatory scan with isolated persistence and all exports."""
import json
import sys
from pathlib import Path
from time import perf_counter

from pypdf import PdfReader
from a11y_audit.config import load_config
from a11y_audit.db.models import get_connection
from a11y_audit.provenance import engine_provenance
from a11y_audit.scan import run_scan

out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('output/preaudit-2026-11-15/live-neo-final')
out.mkdir(parents=True, exist_ok=False)
target = 'https://www.neo.group/nwp_regulatory_notice'
config = load_config('config/neo_preaudit.yaml').model_copy(update={
    'database_path': str(out / 'scan.db'), 'output_dir': str(out / 'raw'),
    'max_pages_per_site': 1, 'max_depth': 0, 'page_delay_seconds': 0,
})
started = perf_counter()
result = run_scan([target], config, authorized={'www.neo.group', 'neo.group'},
                  output_dir=out / 'raw', report_path=out / 'report.pdf',
                  mode='deterministic', exclude_test_urls=False, progress=print)
report = json.loads((out / 'report.json').read_text(encoding='utf8'))
with get_connection(config.database_path) as conn:
    docs = [dict(row) for row in conn.execute('SELECT * FROM document_audits')]
    for doc in docs:
        doc['raw_details'] = json.loads(doc['raw_details'])
    checks = [dict(row) for row in conn.execute(
        'SELECT rule_id,result,count(*) AS count FROM check_results GROUP BY rule_id,result')]
    ai_runs = conn.execute('SELECT count(*) FROM ai_runs').fetchone()[0]
assertions = {
    'one_inspected_page': report['page_execution_summary']['attempted'] == 1,
    'full_page_pipeline': report['page_execution_summary']['fully_audited'] == 1,
    'four_documents_recorded': len(docs) == 4,
    'all_document_stage_statuses_honest': all(
        d['raw_details']['summary'].get('parse_status') == 'NOT_TESTED'
        if d['raw_details']['summary'].get('fetch_status') == 'FAILED'
        else d['raw_details']['summary'].get('parse_status') in {'COMPLETED', 'FAILED'}
        for d in docs),
    'all_exports_exist': all((out / f'report{ext}').is_file()
                             for ext in ('.pdf', '.html', '.json', '.jira.csv')),
    'capture_accounting_reconciles': report['screenshot_accounting']['reconciles'] is True,
    'no_ai_requests_in_deterministic_mode': ai_runs == 0,
    'no_invented_human_decisions': report['ai_advisories']['review_decisions'] == 0,
    'empty_ai_appendix_suppressed': 'Appendix: AI tool health' not in (out / 'report.html').read_text(encoding='utf8'),
}
payload = {
    'target': target, 'purpose': __doc__, 'runtime_seconds': round(perf_counter()-started, 3),
    'engine_provenance': engine_provenance(), 'assertions': assertions,
    'page_execution_summary': report['page_execution_summary'],
    'report_metrics': report['report_metrics'], 'document_audits': docs,
    'checks': checks, 'pdf_pages': len(PdfReader(out / 'report.pdf').pages),
    'timings': result.timings,
}
(out / 'results.json').write_text(json.dumps(payload, indent=2, default=str), encoding='utf8')
print(json.dumps({'assertions': assertions, 'runtime_seconds': payload['runtime_seconds']}))
raise SystemExit(int(not all(assertions.values())))
