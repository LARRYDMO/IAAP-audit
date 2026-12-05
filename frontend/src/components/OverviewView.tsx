import { AlertCircle, CheckCircle2, FileText, Layers, Route } from 'lucide-react';
import type { CriterionResult, ScanOverviewResponse } from '../types';
import { StatusBadge } from './StatusBadge';

interface OverviewViewProps {
  overview: ScanOverviewResponse;
  onSelectCriterion: (criterionSc: string) => void;
  onSelectJourney: (journeyName: string) => void;
  onOpenTriage: () => void;
  onOpenDocuments: () => void;
}

const PRINCIPLES = ['Perceivable', 'Operable', 'Understandable', 'Robust'] as const;

export function OverviewView({
  overview,
  onSelectCriterion,
  onSelectJourney,
  onOpenTriage,
  onOpenDocuments,
}: OverviewViewProps) {
  const { scan, kpis, criteria, journeys, top_5_fixes, verdict_grid_counts, ai_health } = overview;

  const groupedCriteria = PRINCIPLES.map((principle) => ({
    principle,
    items: criteria.filter(
      (c) => c.principle.toLowerCase() === principle.toLowerCase(),
    ),
  }));

  const passTotal =
    (verdict_grid_counts?.NO_ISSUES_FOUND ?? 0) + (verdict_grid_counts?.MET_CONFIRMED ?? 0);
  const failTotal = verdict_grid_counts?.NOT_MET ?? 0;
  const reviewTotal = verdict_grid_counts?.NEEDS_VERIFICATION ?? 0;
  const naTotal =
    (verdict_grid_counts?.NOT_APPLICABLE ?? 0) + (verdict_grid_counts?.NOT_TESTED ?? 0);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight" style={{ color: 'var(--text-primary)' }}>
            Executive Overview &amp; WCAG 2.2 AA Coverage
          </h1>
          <p className="text-sm mt-1" style={{ color: 'var(--text-secondary)' }}>
            Automated pre-audit coverage across {kpis.pages_inspected} inspected pages
            {scan.auditor_verification?.status === 'AUDITOR_VERIFIED'
              ? ` • Auditor verified (${scan.auditor_verification.auditor_name || 'IAAP Auditor'})`
              : ' • Automated Pre-Audit (Human verification required for NEEDS REVIEW items)'}
          </p>
        </div>
      </div>

      {/* KPI Strip */}
      <section aria-label="Key audit metrics" className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        <div className="card-surface p-4">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
              Open FAIL Root Causes
            </span>
            <AlertCircle className="w-4 h-4" aria-hidden="true" style={{ color: 'var(--fail-text)' }} />
          </div>
          <p className="text-3xl font-bold mt-2" style={{ color: 'var(--text-primary)' }}>
            {kpis.open_fail_root_causes}
          </p>
          <p className="text-xs mt-1" style={{ color: 'var(--text-secondary)' }}>
            {failTotal} failed criteria &bull; {passTotal} passing &bull; {naTotal} N/A
          </p>
        </div>

        <button
          type="button"
          onClick={onOpenTriage}
          className="card-surface p-4 text-left hover:border-sky-400 transition-colors cursor-pointer"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
              Pending Review Tasks
            </span>
            <CheckCircle2 className="w-4 h-4" aria-hidden="true" style={{ color: 'var(--warn-text)' }} />
          </div>
          <p className="text-3xl font-bold mt-2" style={{ color: 'var(--text-primary)' }}>
            {kpis.pending_review_tasks}
          </p>
          <p className="text-xs mt-1" style={{ color: 'var(--accent)' }}>
            {reviewTotal} criteria awaiting HITL triage &rarr; Open Workbench
          </p>
        </button>

        <div className="card-surface p-4">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
              Journeys Impacted
            </span>
            <Route className="w-4 h-4" aria-hidden="true" style={{ color: 'var(--accent)' }} />
          </div>
          <p className="text-3xl font-bold mt-2" style={{ color: 'var(--text-primary)' }}>
            {kpis.journeys_impacted} / {journeys.length}
          </p>
          <p className="text-xs mt-1" style={{ color: 'var(--text-secondary)' }}>
            {kpis.pages_inspected} / {kpis.pages_total} pages inspected
          </p>
        </div>

        <button
          type="button"
          onClick={onOpenDocuments}
          className="card-surface p-4 text-left hover:border-sky-400 transition-colors cursor-pointer"
        >
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wider" style={{ color: 'var(--text-muted)' }}>
              PDFs Audited
            </span>
            <FileText className="w-4 h-4" aria-hidden="true" style={{ color: 'var(--accent)' }} />
          </div>
          <p className="text-3xl font-bold mt-2" style={{ color: 'var(--text-primary)' }}>
            {kpis.pdfs_audited} / {kpis.pdfs_total}
          </p>
          <p className="text-xs mt-1" style={{ color: 'var(--accent)' }}>
            Inspect PDF checks &amp; viewer skips &rarr;
          </p>
        </button>
      </section>

      {/* 55-Criterion Interactive Verdict Grid */}
      <section aria-labelledby="verdict-grid-heading" className="card-surface p-5 space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 id="verdict-grid-heading" className="text-lg font-semibold" style={{ color: 'var(--text-primary)' }}>
              Interactive {criteria.length}-Criterion Verdict Grid (WCAG 2.2 A + AA)
            </h2>
            <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
              Select any criterion tile to filter Developer Fix Plan findings for that rule.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <StatusBadge status="FAIL" label={`NOT MET (${failTotal})`} />
            <StatusBadge status="NEEDS_REVIEW" label={`NEEDS REVIEW (${reviewTotal})`} />
            <StatusBadge status="PASS" label={`PASS (${passTotal})`} />
            <StatusBadge status="NOT_APPLICABLE" label={`N/A / UNTESTED (${naTotal})`} />
          </div>
        </div>

        <div className="space-y-5">
          {groupedCriteria.map(({ principle, items }) => (
            <div key={principle} className="space-y-2">
              <h3 className="text-sm font-semibold flex items-center gap-2" style={{ color: 'var(--text-secondary)' }}>
                <Layers className="w-4 h-4" aria-hidden="true" />
                {principle} ({items.length})
              </h3>
              <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-2.5">
                {items.map((c: CriterionResult) => (
                  <button
                    key={c.sc}
                    type="button"
                    onClick={() => onSelectCriterion(c.sc)}
                    aria-label={`Criterion ${c.sc} ${c.title}, Level ${c.level}, Verdict ${c.verdict_label}`}
                    className="text-left p-3 rounded-lg border transition-colors cursor-pointer flex flex-col justify-between min-h-[78px]"
                    style={{
                      backgroundColor: 'var(--bg-surface-2)',
                      borderColor: 'var(--border-subtle)',
                    }}
                  >
                    <div className="flex items-center justify-between gap-2 w-full">
                      <span className="font-mono text-xs font-bold" style={{ color: 'var(--text-primary)' }}>
                        {c.sc} ({c.level})
                      </span>
                      <StatusBadge status={c.verdict} label={c.verdict_label} />
                    </div>
                    <span className="text-xs font-medium mt-1.5 line-clamp-2" style={{ color: 'var(--text-secondary)' }}>
                      {c.title}
                    </span>
                    <span className="text-[11px] mt-1" style={{ color: 'var(--text-muted)' }}>
                      {c.fail_count > 0 ? `${c.fail_count} failed` : c.review_count > 0 ? `${c.review_count} review` : `${c.pages_flagged} pages flagged`}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* Bottom 2-column grid: Journeys & Top 5 Fixes / AI Health */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <section aria-labelledby="journey-coverage-heading" className="card-surface p-5">
          <h2 id="journey-coverage-heading" className="text-base font-semibold mb-3" style={{ color: 'var(--text-primary)' }}>
            User Journey Coverage
          </h2>
          <div className="overflow-x-auto">
            <table className="w-full text-sm text-left border-collapse">
              <thead>
                <tr className="border-b" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                  <th scope="col" className="py-2 pr-3 font-semibold">Journey</th>
                  <th scope="col" className="py-2 px-3 font-semibold">Priority</th>
                  <th scope="col" className="py-2 px-3 font-semibold">Pages</th>
                  <th scope="col" className="py-2 pl-3 font-semibold">Findings</th>
                </tr>
              </thead>
              <tbody>
                {journeys.map((j) => (
                  <tr
                    key={j.id || j.name}
                    className="border-b last:border-0"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <td className="py-2.5 pr-3">
                      <button
                        type="button"
                        onClick={() => onSelectJourney(j.name)}
                        className="font-medium underline-offset-2 hover:underline text-left cursor-pointer min-h-[32px]"
                        style={{ color: 'var(--accent)' }}
                      >
                        {j.name}
                      </button>
                    </td>
                    <td className="py-2.5 px-3 uppercase text-xs" style={{ color: 'var(--text-secondary)' }}>
                      {j.priority || 'standard'}
                    </td>
                    <td className="py-2.5 px-3" style={{ color: 'var(--text-primary)' }}>
                      {j.page_count}
                    </td>
                    <td className="py-2.5 pl-3 font-semibold" style={{ color: 'var(--text-primary)' }}>
                      {j.finding_count}
                    </td>
                  </tr>
                ))}
                {journeys.length === 0 && (
                  <tr>
                    <td colSpan={4} className="py-4 text-sm" style={{ color: 'var(--text-muted)' }}>
                      No user journey profile attached to this scan.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>

        <section aria-labelledby="ai-top-fixes-heading" className="card-surface p-5 space-y-4">
          <div>
            <h2 id="ai-top-fixes-heading" className="text-base font-semibold" style={{ color: 'var(--text-primary)' }}>
              AI Pipeline Health &amp; Top Priority Fixes
            </h2>
            <p className="text-xs mt-1" style={{ color: 'var(--text-secondary)' }}>
              Local inference: <strong>{ai_health.ai_enabled ? scan.model_used : 'Deterministic Only'}</strong>
              {ai_health.ai_enabled && typeof ai_health.ai_metrics?.llm_calls === 'number'
                ? ` • ${String(ai_health.ai_metrics.llm_calls)} calls`
                : ''}
              {ai_health.image_pixel_summary &&
              typeof ai_health.image_pixel_summary.unique_visuals === 'number'
                ? ` • ${String(ai_health.image_pixel_summary.unique_visuals)} unique visuals`
                : ''}
            </p>
          </div>

          <ul className="space-y-2.5">
            {top_5_fixes.map((fix) => (
              <li
                key={fix.root_cause_id + fix.title}
                className="p-3 rounded-lg border flex items-start justify-between gap-3"
                style={{
                  backgroundColor: 'var(--bg-surface-2)',
                  borderColor: 'var(--border-subtle)',
                }}
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <StatusBadge status={fix.priority} label={fix.priority} />
                    <span className="font-mono text-xs" style={{ color: 'var(--text-muted)' }}>
                      {fix.criteria}
                    </span>
                  </div>
                  <p className="text-sm font-medium mt-1" style={{ color: 'var(--text-primary)' }}>
                    {fix.title}
                  </p>
                  <p className="text-xs mt-0.5 truncate" style={{ color: 'var(--text-secondary)' }}>
                    {fix.where}
                  </p>
                </div>
                <span className="text-xs font-semibold shrink-0" style={{ color: 'var(--text-muted)' }}>
                  Effort: {fix.effort || 'S'}
                </span>
              </li>
            ))}
            {top_5_fixes.length === 0 && (
              <li className="text-sm py-2" style={{ color: 'var(--text-muted)' }}>
                No prioritized top remediations for this scan.
              </li>
            )}
          </ul>
        </section>
      </div>
    </div>
  );
}
