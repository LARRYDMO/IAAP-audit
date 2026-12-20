import { useCallback, useMemo, useState } from 'react';
import { ArrowUpRight, ImageOff, ListFilter, MapPin, RotateCcw, Search } from 'lucide-react';
import type { AuditFinding, CriterionResult, JourneySummary } from '../types';
import { findingLocations, locationImages } from '../findingEvidence';
import { EvidenceDrawer } from './EvidenceDrawer';
import { StatusBadge } from './StatusBadge';

interface FixPlanViewProps {
  findings: AuditFinding[];
  criteria: CriterionResult[];
  journeys: JourneySummary[];
  loading: boolean;
  filters: { criterion: string; priority: string; journey: string; scope: string; search: string };
  onFiltersChange: (next: FixPlanViewProps['filters']) => void;
  onAnnounce: (msg: string) => void;
}

const PRIORITY_RANK: Record<string, number> = { P1: 1, P2: 2, P3: 3, P4: 4 };

export function FixPlanView({ findings, criteria, journeys, loading, filters, onFiltersChange, onAnnounce }: FixPlanViewProps) {
  const [activeFinding, setActiveFinding] = useState<AuditFinding | null>(null);
  const closeFinding = useCallback(() => setActiveFinding(null), []);
  const sortedFindings = useMemo(() => [...findings].sort((a, b) => {
    const rank = (PRIORITY_RANK[(a.priority || 'P4').toUpperCase()] ?? 9) - (PRIORITY_RANK[(b.priority || 'P4').toUpperCase()] ?? 9);
    return rank || (b.occurrence_count || 1) - (a.occurrence_count || 1);
  }), [findings]);
  const hasFilters = Object.values(filters).some(Boolean);
  const withEvidence = findings.filter((finding) => locationImages(findingLocations(finding)[0]).length > 0).length;

  return <div className="finding-workspace">
    <div className="page-heading"><div><span className="eyebrow">Evidence & remediation</span><h1>Findings &amp; fixes</h1><p>Locate the barrier, inspect the captured evidence, and make a source change you can verify.</p></div><div className="list-summary"><strong>{sortedFindings.length}</strong><span>{sortedFindings.length === 1 ? 'finding' : 'findings'} in this view</span></div></div>

    <section aria-label="Filter findings" className="card-surface finding-filters">
      <div className="filter-heading"><span><ListFilter size={16} aria-hidden="true" /> Refine findings</span>{hasFilters && <button type="button" className="filter-reset" onClick={() => onFiltersChange({ criterion: '', priority: '', journey: '', scope: '', search: '' })}><RotateCcw size={14} aria-hidden="true" /> Reset filters</button>}</div>
      <div className="finding-filter-grid">
        <div className="finding-search"><label htmlFor="filter-search">Search selector or URL</label><div className="search-input"><Search size={17} aria-hidden="true" /><input id="filter-search" type="search" className="input-control" placeholder="Search a page or element…" value={filters.search} onChange={(e) => onFiltersChange({ ...filters, search: e.target.value })} /></div></div>
        <div><label htmlFor="filter-priority">Priority</label><select id="filter-priority" className="input-control" value={filters.priority} onChange={(e) => onFiltersChange({ ...filters, priority: e.target.value })}><option value="">All priorities</option><option value="P1">P1 · Blocker</option><option value="P2">P2 · Critical</option><option value="P3">P3 · Moderate</option><option value="P4">P4 · Minor</option></select></div>
        <div><label htmlFor="filter-criterion">WCAG criterion</label><select id="filter-criterion" className="input-control" value={filters.criterion} onChange={(e) => onFiltersChange({ ...filters, criterion: e.target.value })}><option value="">All criteria</option>{criteria.map((c) => <option key={c.sc} value={c.sc}>{c.sc} · {c.title}</option>)}</select></div>
        <div><label htmlFor="filter-journey">Journey</label><select id="filter-journey" className="input-control" value={filters.journey} onChange={(e) => onFiltersChange({ ...filters, journey: e.target.value })}><option value="">All journeys</option>{journeys.map((j) => <option key={j.name} value={j.name}>{j.name}</option>)}</select></div>
        <div><label htmlFor="filter-scope">Scope</label><select id="filter-scope" className="input-control" value={filters.scope} onChange={(e) => onFiltersChange({ ...filters, scope: e.target.value })}><option value="">All active findings</option><option value="in_scope">In scope only</option><option value="out_of_scope">Out of scope</option><option value="quarantined">Quarantined only</option></select></div>
      </div>
    </section>

    <div className="finding-list-meta"><span>{loading ? 'Loading saved findings…' : `${sortedFindings.length} ${sortedFindings.length === 1 ? 'finding' : 'findings'} · ordered by priority`}</span>{!loading && <span>{withEvidence} with a captured screenshot</span>}</div>
    <section aria-label="Findings list" aria-busy={loading} className="finding-list">
      {loading ? <div className="card-surface finding-list-empty" role="status">Loading findings and their saved evidence…</div> : sortedFindings.length ? sortedFindings.map((finding, index) => {
        const title = finding.display_title || finding.title;
        const locations = findingLocations(finding);
        const count = Math.max(finding.occurrence_count || 0, locations.length);
        const primaryLocation = locations[0];
        const thumbnail = locationImages(primaryLocation)[0]?.url;
        const unavailableReason = !thumbnail ? primaryLocation?.unavailable_reason || (locations.length ? 'No screenshot was stored for this recorded location.' : 'No recorded location was provided.') : undefined;
        return <article className="card-surface finding-row" key={`${finding.root_cause_id || finding.rule_id}-${index}`} aria-labelledby={`finding-row-${index}`}>
          <div className="finding-thumbnail" aria-hidden="true">{thumbnail ? <img src={thumbnail} alt="" loading="lazy" /> : <><ImageOff size={23} /><span>No screenshot stored</span></>}</div>
          <div className="finding-row-content"><div className="finding-row-meta"><StatusBadge status={finding.priority || 'P3'} /><StatusBadge status={finding.outcome} /><span>WCAG {finding.wcag_criterion || finding.sc?.join(', ')} {finding.wcag_level && `· ${finding.wcag_level}`}</span></div><h2 id={`finding-row-${index}`}>{title}</h2><p className="finding-rule-name">{finding.wcag_title || criteria.find((c) => c.sc === finding.wcag_criterion)?.title || finding.rule_id}</p><div className="finding-row-location"><MapPin size={14} aria-hidden="true" /><span>{primaryLocation?.url || 'Page URL not recorded'}</span></div><code className="finding-row-selector">{primaryLocation?.selector || 'Exact selector not recorded'}</code>{unavailableReason && <p className="finding-capture-note">Screenshot unavailable. {unavailableReason}</p>}<div className="finding-row-bottom"><span>{count} recorded {count === 1 ? 'occurrence' : 'occurrences'}{count > 1 && locations.length > 0 ? ' · showing location 1' : ''}{finding.owner ? ` · ${finding.owner}` : ''}</span><button type="button" className="btn-secondary" onClick={() => setActiveFinding(finding)} aria-label={`View details for ${title}`}>Inspect &amp; fix <ArrowUpRight size={16} aria-hidden="true" /></button></div></div>
        </article>;
      }) : <div className="card-surface finding-list-empty"><ListFilter size={28} aria-hidden="true" /><h2>No findings in this view</h2><p>{hasFilters ? 'Adjust the filters to see other recorded findings.' : 'Check the review queue and untested criteria before drawing conclusions about accessibility.'}</p>{hasFilters && <button type="button" className="btn-secondary" onClick={() => onFiltersChange({ criterion: '', priority: '', journey: '', scope: '', search: '' })}>Clear filters</button>}</div>}
    </section>
    <EvidenceDrawer finding={activeFinding} onClose={closeFinding} onAnnounce={onAnnounce} />
  </div>;
}
