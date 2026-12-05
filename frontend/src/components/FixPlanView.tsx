import { useMemo, useState } from 'react';
import { Eye, Filter, RotateCcw, Search } from 'lucide-react';
import type { AuditFinding, CriterionResult, JourneySummary } from '../types';
import { EvidenceDrawer } from './EvidenceDrawer';
import { StatusBadge } from './StatusBadge';

interface FixPlanViewProps {
  findings: AuditFinding[];
  criteria: CriterionResult[];
  journeys: JourneySummary[];
  loading: boolean;
  filters: {
    criterion: string;
    priority: string;
    journey: string;
    scope: string;
    search: string;
  };
  onFiltersChange: (next: FixPlanViewProps['filters']) => void;
  onAnnounce: (msg: string) => void;
}

const PRIORITY_RANK: Record<string, number> = { P1: 1, P2: 2, P3: 3, P4: 4 };

export function FixPlanView({
  findings,
  criteria,
  journeys,
  loading,
  filters,
  onFiltersChange,
  onAnnounce,
}: FixPlanViewProps) {
  const [activeFinding, setActiveFinding] = useState<AuditFinding | null>(null);

  const sortedFindings = useMemo(() => {
    return [...findings].sort((a, b) => {
      const ra = PRIORITY_RANK[(a.priority || 'P4').toUpperCase()] ?? 9;
      const rb = PRIORITY_RANK[(b.priority || 'P4').toUpperCase()] ?? 9;
      if (ra !== rb) return ra - rb;
      return (b.occurrence_count || 1) - (a.occurrence_count || 1);
    });
  }, [findings]);

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-bold tracking-tight" style={{ color: 'var(--text-primary)' }}>
          Developer Fix Plan &amp; Findings Explorer
        </h1>
        <p className="text-sm mt-1" style={{ color: 'var(--text-secondary)' }}>
          Deduplicated root causes prioritized P1 &rarr; P4 with captured DOM snippets and visual evidence.
        </p>
      </div>

      {/* Filter Bar */}
      <section aria-label="Filter findings" className="card-surface p-4 space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
          <div>
            <label htmlFor="filter-priority" className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
              Priority
            </label>
            <select
              id="filter-priority"
              className="input-control w-full"
              value={filters.priority}
              onChange={(e) => onFiltersChange({ ...filters, priority: e.target.value })}
            >
              <option value="">All Priorities</option>
              <option value="P1">P1 (Blocker)</option>
              <option value="P2">P2 (Critical)</option>
              <option value="P3">P3 (Moderate)</option>
              <option value="P4">P4 (Minor)</option>
            </select>
          </div>

          <div>
            <label htmlFor="filter-criterion" className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
              WCAG Criterion
            </label>
            <select
              id="filter-criterion"
              className="input-control w-full"
              value={filters.criterion}
              onChange={(e) => onFiltersChange({ ...filters, criterion: e.target.value })}
            >
              <option value="">All Criteria</option>
              {criteria.map((c) => (
                <option key={c.sc} value={c.sc}>
                  {c.sc} - {c.title}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="filter-journey" className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
              Journey
            </label>
            <select
              id="filter-journey"
              className="input-control w-full"
              value={filters.journey}
              onChange={(e) => onFiltersChange({ ...filters, journey: e.target.value })}
            >
              <option value="">All Journeys</option>
              {journeys.map((j) => (
                <option key={j.name} value={j.name}>
                  {j.name}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="filter-scope" className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
              Scope
            </label>
            <select
              id="filter-scope"
              className="input-control w-full"
              value={filters.scope}
              onChange={(e) => onFiltersChange({ ...filters, scope: e.target.value })}
            >
              <option value="">Active (In + Out of Scope)</option>
              <option value="in_scope">In Scope Only</option>
              <option value="out_of_scope">Out of Scope</option>
              <option value="quarantined">Quarantined Only</option>
            </select>
          </div>

          <div>
            <label htmlFor="filter-search" className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
              Search Selector or URL
            </label>
            <div className="relative">
              <Search className="w-4 h-4 absolute left-2.5 top-2.5 pointer-events-none" aria-hidden="true" style={{ color: 'var(--text-muted)' }} />
              <input
                id="filter-search"
                type="search"
                className="input-control w-full pl-8"
                placeholder="e.g. button, 1.4.3..."
                value={filters.search}
                onChange={(e) => onFiltersChange({ ...filters, search: e.target.value })}
              />
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-xs" style={{ color: 'var(--text-secondary)' }}>
          <span className="flex items-center gap-1.5">
            <Filter className="w-3.5 h-3.5" aria-hidden="true" />
            Showing <strong>{sortedFindings.length}</strong> findings
          </span>
          {(filters.priority || filters.criterion || filters.journey || filters.scope || filters.search) && (
            <button
              type="button"
              onClick={() =>
                onFiltersChange({ criterion: '', priority: '', journey: '', scope: '', search: '' })
              }
              className="btn-secondary text-xs"
            >
              <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
              Reset Filters
            </button>
          )}
        </div>
      </section>

      {/* Findings Table */}
      <section aria-label="Findings list" className="card-surface overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-sm text-left border-collapse">
            <thead>
              <tr
                className="border-b text-xs uppercase tracking-wider"
                style={{
                  backgroundColor: 'var(--bg-surface-2)',
                  borderColor: 'var(--border-subtle)',
                  color: 'var(--text-muted)',
                }}
              >
                <th scope="col" className="py-3 px-4 font-semibold">Priority</th>
                <th scope="col" className="py-3 px-4 font-semibold">Root Cause &amp; Criterion</th>
                <th scope="col" className="py-3 px-4 font-semibold">Issue &amp; Selector</th>
                <th scope="col" className="py-3 px-4 font-semibold">Occurrences</th>
                <th scope="col" className="py-3 px-4 font-semibold">Status</th>
                <th scope="col" className="py-3 px-4 font-semibold text-right">Evidence</th>
              </tr>
            </thead>
            <tbody>
              {sortedFindings.map((f, idx) => (
                <tr
                  key={`${f.root_cause_id || f.rule_id}-${idx}`}
                  className="border-b last:border-0 hover:opacity-95"
                  style={{ borderColor: 'var(--border-subtle)' }}
                >
                  <td className="py-3 px-4 align-top">
                    <StatusBadge status={f.priority || 'P3'} label={f.priority || 'P3'} />
                  </td>
                  <td className="py-3 px-4 align-top">
                    <div className="font-mono text-xs font-semibold" style={{ color: 'var(--text-primary)' }}>
                      {f.root_cause_id || f.rule_id}
                    </div>
                    <div className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
                      WCAG {f.wcag_criterion || (f.sc || []).join(', ')}
                    </div>
                  </td>
                  <td className="py-3 px-4 align-top max-w-md">
                    <div className="font-medium" style={{ color: 'var(--text-primary)' }}>
                      {f.display_title || f.title}
                    </div>
                    <div className="font-mono text-xs truncate mt-0.5" style={{ color: 'var(--text-muted)' }}>
                      {f.display_selector || f.selector}
                    </div>
                  </td>
                  <td className="py-3 px-4 align-top text-xs" style={{ color: 'var(--text-primary)' }}>
                    {f.occurrence_count || (f.affected_urls_list || []).length || 1}
                  </td>
                  <td className="py-3 px-4 align-top">
                    <StatusBadge
                      status={f.auditor_decision?.decision || f.outcome}
                      label={f.auditor_decision?.decision || f.outcome}
                    />
                  </td>
                  <td className="py-3 px-4 align-top text-right">
                    <button
                      type="button"
                      onClick={() => setActiveFinding(f)}
                      className="btn-secondary text-xs"
                    >
                      <Eye className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>Inspect</span>
                    </button>
                  </td>
                </tr>
              ))}
              {!loading && sortedFindings.length === 0 && (
                <tr>
                  <td colSpan={6} className="py-8 text-center text-sm" style={{ color: 'var(--text-muted)' }}>
                    No findings match the current filter criteria.
                  </td>
                </tr>
              )}
              {loading && (
                <tr>
                  <td colSpan={6} className="py-8 text-center text-sm" style={{ color: 'var(--text-muted)' }}>
                    Loading findings...
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <EvidenceDrawer
        finding={activeFinding}
        onClose={() => setActiveFinding(null)}
        onAnnounce={onAnnounce}
      />
    </div>
  );
}
