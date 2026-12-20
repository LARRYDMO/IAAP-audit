import { useState } from 'react';
import { ArrowRight, AlertCircle, ClipboardCheck, FileText, Globe } from 'lucide-react';
import type { ScanOverviewResponse } from '../types';
import { StatusBadge } from './StatusBadge';

interface OverviewViewProps {
  overview: ScanOverviewResponse;
  onSelectCriterion: (criterionSc: string) => void;
  onSelectJourney: (journeyName: string) => void;
  onOpenTriage: () => void;
  onOpenDocuments: () => void;
}

export function OverviewView({ overview, onSelectCriterion, onSelectJourney, onOpenTriage, onOpenDocuments }: OverviewViewProps) {
  const { scan, kpis, criteria, journeys, top_5_fixes, ai_health } = overview;
  const [criterionFilter, setCriterionFilter] = useState('all');
  const counts = overview.verdict_grid_counts ?? {};
  const failTotal = counts.NOT_MET ?? criteria.filter((c) => c.outcome === 'FAIL').length;
  const passTotal = 'NO_ISSUES_FOUND' in counts || 'MET_CONFIRMED' in counts
    ? (counts.NO_ISSUES_FOUND ?? 0) + (counts.MET_CONFIRMED ?? 0)
    : criteria.filter((c) => c.outcome === 'PASS').length;
  const notTested = counts.NOT_TESTED ?? criteria.filter((c) => c.outcome === 'NOT_TESTED').length;
  const naTotal = counts.NOT_APPLICABLE ?? criteria.filter((c) => c.outcome === 'NOT_APPLICABLE').length;
  const targetLevel = scan.wcag_level ?? (criteria.some((c) => c.level === 'AAA') ? 'AAA' : 'AA');
  const visibleCriteria = criteria.filter((c) => criterionFilter === 'all' || c.level === criterionFilter);

  return <div className="space-y-7">
    <div className="page-heading"><div><span className="eyebrow">Audit overview</span><h1>Know what needs attention.</h1><p>WCAG 2.2 Level {targetLevel} target · {kpis.pages_inspected} {kpis.pages_inspected === 1 ? 'page' : 'pages'} inspected. Findings are automated observations, not a conformance verdict.</p></div><span className="target-pill">WCAG 2.2 · {targetLevel}</span></div>

    <section aria-label="Key audit metrics" className="metric-grid">
      <div className="card-surface metric-card"><div className="metric-label"><span>Issues to fix</span><AlertCircle size={19} aria-hidden="true" /></div><strong className="metric-value">{kpis.open_fail_root_causes}</strong><p>{failTotal} {failTotal === 1 ? 'criterion has' : 'criteria have'} recorded failures</p></div>
      <button type="button" className="card-surface metric-card text-left" onClick={onOpenTriage}><div className="metric-label"><span>Needs review</span><ClipboardCheck size={19} aria-hidden="true" /></div><strong className="metric-value">{kpis.pending_review_tasks}</strong><p>Check evidence and record a decision <ArrowRight size={14} aria-hidden="true" /></p></button>
      <div className="card-surface metric-card"><div className="metric-label"><span>Pages inspected</span><Globe size={19} aria-hidden="true" /></div><strong className="metric-value">{kpis.pages_inspected}<small> / {kpis.pages_total}</small></strong><p>{kpis.journeys_impacted} user journeys affected</p></div>
      <button type="button" className="card-surface metric-card text-left" onClick={onOpenDocuments}><div className="metric-label"><span>PDFs assessed</span><FileText size={19} aria-hidden="true" /></div><strong className="metric-value">{kpis.pdfs_audited}<small> / {kpis.pdfs_total}</small></strong><p>View document results and retrieval gaps <ArrowRight size={14} aria-hidden="true" /></p></button>
    </section>

    <section className="card-surface section-pad" aria-labelledby="priority-fixes-heading">
      <div className="section-heading"><div><h2 id="priority-fixes-heading">Start with these fixes</h2><p>The highest priority root causes, with a clear next step.</p></div><span className="muted-label">{top_5_fixes.length} {top_5_fixes.length === 1 ? 'priority' : 'priorities'}</span></div>
      {top_5_fixes.length ? <ol className="priority-list">{top_5_fixes.map((fix, index) => <li key={`${fix.root_cause_id}-${index}`}><span className="priority-number">{String(index + 1).padStart(2, '0')}</span><div className="min-w-0 flex-1"><div className="flex items-center gap-2 flex-wrap"><StatusBadge status={fix.priority} /><span className="muted-label">WCAG {fix.criteria}</span></div><h3>{fix.title}</h3><p className="break-words">{fix.recommended_fix || 'Open the finding to inspect the recorded evidence and recommended fix.'}</p><span className="muted-label break-all">{fix.where}</span></div><button type="button" className="btn-secondary" onClick={() => onSelectCriterion(fix.criteria.split(',')[0].trim())} aria-label={`View finding: ${fix.title}`}>View fix <ArrowRight size={15} aria-hidden="true" /></button></li>)}</ol> : <div className="inline-empty"><h3>No open priority fixes recorded</h3><p>Review coverage gaps and any unresolved checks before drawing conclusions.</p></div>}
    </section>

    <section aria-labelledby="coverage-heading" className="card-surface section-pad">
      <div className="section-heading"><div><h2 id="coverage-heading">WCAG coverage</h2><p>{criteria.length} criteria in the selected target. A clear automated check is not proof of conformance.</p></div><div><label htmlFor="coverage-level" className="sr-only">Filter criteria by level</label><select id="coverage-level" className="input-control" value={criterionFilter} onChange={(e) => setCriterionFilter(e.target.value)}><option value="all">All included levels</option><option value="A">Level A</option><option value="AA">Level AA</option>{targetLevel === 'AAA' && <option value="AAA">Level AAA</option>}</select></div></div>
      <div className="coverage-legend"><span><i className="legend-dot dot-fail" />{failTotal} with failures</span><span><i className="legend-dot dot-pass" />{passTotal} clear / confirmed</span><span>{notTested} not tested</span><span>{naTotal} not applicable</span></div>
      <div className="table-scroll" tabIndex={0} role="region" aria-label="WCAG criteria results"><table className="data-table"><thead><tr><th scope="col">Criterion</th><th scope="col">Requirement</th><th scope="col">Level</th><th scope="col">Result</th><th scope="col">Flagged pages</th></tr></thead><tbody>{visibleCriteria.map((c) => <tr key={c.sc}><th scope="row"><button type="button" className="text-link" onClick={() => onSelectCriterion(c.sc)} aria-label={`View findings for WCAG ${c.sc}: ${c.title}`}>{c.sc}</button></th><td>{c.title}</td><td><span className="level-label">{c.level}</span></td><td><StatusBadge status={c.verdict || c.outcome} /></td><td>{c.pages_flagged}</td></tr>)}</tbody></table></div>
    </section>

    {journeys.length > 0 && <section aria-labelledby="journey-heading" className="card-surface section-pad"><div className="section-heading"><div><h2 id="journey-heading">Affected user journeys</h2><p>Follow a journey to the findings that can interrupt it.</p></div></div><div className="journey-grid">{journeys.map((j) => <button type="button" className="journey-item" key={j.id || j.name} onClick={() => onSelectJourney(j.name)}><span><strong>{j.name}</strong><small>{j.page_count} pages · {j.finding_count} findings</small></span><ArrowRight size={17} aria-hidden="true" /></button>)}</div></section>}

    <details className="technical-details"><summary>Scan details &amp; optional AI checks</summary><dl className="detail-list"><div><dt>Created</dt><dd>{scan.created_at ? new Date(scan.created_at).toLocaleString() : 'Not recorded'}</dd></div><div><dt>Local AI</dt><dd>{ai_health.ai_enabled ? `Enabled · ${scan.model_used || 'See scan configuration'}` : 'Disabled · deterministic checks only'}</dd></div><div><dt>Auditor review</dt><dd>{scan.auditor_verification?.status === 'AUDITOR_VERIFIED' ? `Recorded by ${scan.auditor_verification.auditor_name || 'an auditor'}` : 'No completed auditor verification recorded'}</dd></div></dl></details>
  </div>;
}
