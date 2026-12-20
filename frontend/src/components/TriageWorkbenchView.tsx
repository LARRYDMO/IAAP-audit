import { useCallback, useEffect, useMemo, useState } from 'react';
import { Bot, CheckCircle2, Download, Keyboard, RefreshCw } from 'lucide-react';
import { api } from '../api';
import type { ReviewQueueItem, ReviewQueueResponse } from '../types';
import { StatusBadge } from './StatusBadge';

interface TriageWorkbenchViewProps {
  scanId: number;
  queueData: ReviewQueueResponse | null;
  loading: boolean;
  onRefresh: () => Promise<void>;
  onAnnounce: (msg: string) => void;
}

const DECISIONS = [
  { key: '1', value: 'CONFIRMED_FAIL', label: 'Confirm Fail' },
  { key: '2', value: 'PASS', label: 'Mark Pass' },
  { key: '3', value: 'FALSE_POSITIVE', label: 'False Positive' },
  { key: '4', value: 'NOT_APPLICABLE', label: 'N/A' },
] as const;

export function TriageWorkbenchView({
  scanId,
  queueData,
  loading,
  onRefresh,
  onAnnounce,
}: TriageWorkbenchViewProps) {
  const [statusFilter, setStatusFilter] = useState<'ALL' | 'PENDING' | 'RESOLVED'>('ALL');
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [decision, setDecision] = useState('CONFIRMED_FAIL');
  const [auditorName, setAuditorName] = useState(
    () => localStorage.getItem('a11y_auditor_name') || '',
  );
  const [iaapId, setIaapId] = useState(() => localStorage.getItem('a11y_iaap_id') || '');
  const [notes, setNotes] = useState('');
  const [saving, setSaving] = useState(false);
  const [recalculating, setRecalculating] = useState(false);
  const [errorMessage, setErrorMessage] = useState('');
  const [reportReady, setReportReady] = useState(false);

  const items = useMemo(() => {
    const raw = queueData?.items || [];
    if (statusFilter === 'ALL') return raw;
    if (statusFilter === 'PENDING') return raw.filter((item) => item.decision === 'PENDING');
    return raw.filter((item) => item.decision !== 'PENDING');
  }, [queueData, statusFilter]);

  useEffect(() => {
    if (selectedIndex >= items.length) {
      setSelectedIndex(0);
    }
  }, [items.length, selectedIndex]);

  const currentItem: ReviewQueueItem | undefined = items[selectedIndex];

  useEffect(() => {
    if (!currentItem) return;
    setDecision(
      currentItem.decision && currentItem.decision !== 'PENDING'
        ? currentItem.decision
        : 'CONFIRMED_FAIL',
    );
    setNotes(currentItem.auditor_notes || '');
    if (currentItem.auditor_name) setAuditorName(currentItem.auditor_name);
    if (currentItem.auditor_certification_id) setIaapId(currentItem.auditor_certification_id);
  }, [currentItem]);

  const handleSave = useCallback(async () => {
    if (!currentItem || saving) return;
    setSaving(true);
    setErrorMessage('');
    try {
      localStorage.setItem('a11y_auditor_name', auditorName);
      localStorage.setItem('a11y_iaap_id', iaapId);
      await api.saveReviewDecision(scanId, {
        target_type: currentItem.target_type,
        target_id: currentItem.target_id,
        decision,
        auditor_name: auditorName,
        iaap_id: iaapId,
        notes,
      });
      await onRefresh();
      onAnnounce(`Saved decision ${decision} for ${currentItem.target_id}`);
      if (selectedIndex + 1 < items.length) {
        setSelectedIndex((i) => i + 1);
      }
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : String(err));
      onAnnounce(`Save error: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setSaving(false);
    }
  }, [
    currentItem,
    saving,
    auditorName,
    iaapId,
    scanId,
    decision,
    notes,
    onRefresh,
    onAnnounce,
    selectedIndex,
    items.length,
  ]);

  const handleRecalculateExport = async () => {
    setRecalculating(true);
    setErrorMessage('');
    setReportReady(false);
    try {
      await api.recalculateScan(scanId);
      await onRefresh();
      onAnnounce('Review decisions saved. The updated PDF report is ready to download.');
      setReportReady(true);
    } catch (err) {
      setErrorMessage(err instanceof Error ? err.message : String(err));
    } finally {
      setRecalculating(false);
    }
  };

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault();
        void handleSave();
        return;
      }
      const tag = (document.activeElement?.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
      if (!e.altKey) return;

      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setSelectedIndex((i) => Math.min(Math.max(items.length - 1, 0), i + 1));
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setSelectedIndex((i) => Math.max(0, i - 1));
      } else if (e.key === '1') {
        setDecision('CONFIRMED_FAIL');
      } else if (e.key === '2') {
        setDecision('PASS');
      } else if (e.key === '3') {
        setDecision('FALSE_POSITIVE');
      } else if (e.key === '4') {
        setDecision('NOT_APPLICABLE');
      }
    };

    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [handleSave, items.length]);

  const total = queueData?.progress?.total ?? 0;
  const resolvedCount = queueData?.progress?.resolved ?? 0;
  const pendingCount = Math.max(0, total - resolvedCount);
  const pct = total > 0 ? Math.round((resolvedCount / total) * 100) : 0;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight" style={{ color: 'var(--text-primary)' }}>
            Review queue
          </h1>
          <p className="text-sm mt-1 flex flex-wrap items-center gap-2" style={{ color: 'var(--text-secondary)' }}>
            <span>Inspect uncertain observations and record an evidence-based review decision.</span>
            <span className="inline-flex items-center gap-1 text-xs font-mono" style={{ color: 'var(--text-muted)' }}>
              <Keyboard className="w-3.5 h-3.5" aria-hidden="true" />
              Alt+Up/Down navigate &bull; Alt+1-4 choose &bull; Ctrl+Enter save
            </span>
          </p>
        </div>

        <button
          type="button"
          onClick={handleRecalculateExport}
          disabled={recalculating}
          className="btn-primary"
        >
          {recalculating ? (
            <RefreshCw className="w-4 h-4 animate-spin" aria-hidden="true" />
          ) : (
            <Download className="w-4 h-4" aria-hidden="true" />
          )}
          <span>Update report</span>
        </button>
      </div>

      {errorMessage && <div role="alert" className="notice notice-error">The action could not be completed: {errorMessage}</div>}
      {reportReady && <div className="notice" role="status"><span>The report reflects the latest recorded review decisions.</span><a className="btn-primary" href={`/api/scans/${scanId}/export/full-pdf`} target="_blank" rel="noreferrer">Download updated PDF</a></div>}

      {/* Progress Strip */}
      <section aria-label="Triage progress" className="card-surface p-4 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
          <span>
            Reviewed <strong>{resolvedCount}</strong> / <strong>{total}</strong> items ({pct}%)
          </span>
          <div className="flex items-center gap-2">
            <label htmlFor="triage-status-filter" className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
              Queue View:
            </label>
            <select
              id="triage-status-filter"
              className="input-control text-xs"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value as 'ALL' | 'PENDING' | 'RESOLVED')}
            >
              <option value="ALL">All ({total})</option>
              <option value="PENDING">Pending ({pendingCount})</option>
              <option value="RESOLVED">Reviewed ({resolvedCount})</option>
            </select>
          </div>
        </div>
        <div
          role="progressbar"
          aria-valuenow={resolvedCount}
          aria-valuemin={0}
          aria-valuemax={Math.max(total, 1)}
          aria-label="Resolved HITL triage items"
          className="w-full h-2.5 rounded-full overflow-hidden"
          style={{ backgroundColor: 'var(--bg-surface-2)' }}
        >
          <div
            className="h-full transition-all"
            style={{ width: `${pct}%`, backgroundColor: 'var(--pass-border)' }}
          />
        </div>
      </section>

      {/* Split Pane */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <section aria-label="Review queue list" className="lg:col-span-5 card-surface p-3 max-h-[680px] overflow-y-auto space-y-2">
          {items.map((item, idx) => {
            const active = idx === selectedIndex;
            const resolved = item.decision && item.decision !== 'PENDING';
            return (
              <button
                key={`${item.target_type}-${item.target_id}`}
                type="button"
                onClick={() => setSelectedIndex(idx)}
                aria-current={active ? 'true' : undefined}
                className="w-full text-left p-3 rounded-lg border transition-colors cursor-pointer space-y-1.5"
                style={{
                  backgroundColor: active ? 'var(--bg-surface-3)' : 'var(--bg-surface-2)',
                  borderColor: active ? 'var(--accent)' : 'var(--border-subtle)',
                }}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs font-bold" style={{ color: 'var(--text-primary)' }}>
                    {item.criterion || 'N/A'} &bull; {item.target_id}
                  </span>
                  <StatusBadge
                    status={resolved ? item.decision : 'PENDING'}
                    label={resolved ? item.decision : 'PENDING'}
                  />
                </div>
                <div className="text-sm font-medium line-clamp-2" style={{ color: 'var(--text-primary)' }}>
                  {item.title}
                </div>
                <div className="text-xs truncate" style={{ color: 'var(--text-muted)' }}>
                  {item.affected_urls?.[0] || item.selector}
                </div>
              </button>
            );
          })}
          {!loading && items.length === 0 && (
            <div className="p-6 text-center text-sm" style={{ color: 'var(--text-muted)' }}>
              No items in this review queue filter.
            </div>
          )}
        </section>

        <section aria-label="Inspection and decision panel" className="lg:col-span-7 card-surface p-5 space-y-5">
          {currentItem ? (
            <>
              <div className="border-b pb-3 space-y-1" style={{ borderColor: 'var(--border-subtle)' }}>
                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge status={currentItem.risk || 'MEDIUM'} />
                  <span className="font-mono text-xs" style={{ color: 'var(--text-muted)' }}>
                    {currentItem.target_type} &bull; {currentItem.target_id} &bull; WCAG {currentItem.criterion}
                  </span>
                </div>
                <h2 className="text-lg font-bold" style={{ color: 'var(--text-primary)' }}>
                  {currentItem.title}
                </h2>
                {currentItem.affected_urls?.[0] && (
                  <p className="text-xs break-all" style={{ color: 'var(--accent)' }}>
                    {currentItem.affected_urls[0]}
                  </p>
                )}
                {currentItem.selector && (
                  <p className="font-mono text-xs break-all" style={{ color: 'var(--text-muted)' }}>
                    {currentItem.selector}
                  </p>
                )}
              </div>

              {currentItem.screenshot_uri && (
                <div className="space-y-1.5">
                  <span className="text-xs font-semibold" style={{ color: 'var(--text-secondary)' }}>
                    Captured Visual Crop
                  </span>
                  <div
                    className="rounded-lg border p-3 flex items-center justify-center max-h-60 overflow-auto"
                    style={{
                      backgroundColor: 'var(--bg-surface-2)',
                      borderColor: 'var(--border-subtle)',
                    }}
                  >
                    <img
                      src={currentItem.screenshot_uri}
                      alt={`Element crop for ${currentItem.title}`}
                      className="max-h-52 max-w-full rounded"
                    />
                  </div>
                </div>
              )}

              <div
                className="rounded-lg border p-3.5 space-y-2 text-xs"
                style={{
                  backgroundColor: 'var(--bg-surface-2)',
                  borderColor: 'var(--border-subtle)',
                }}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold flex items-center gap-1.5" style={{ color: 'var(--accent)' }}>
                    <Bot className="w-4 h-4" aria-hidden="true" />
                    AI / Heuristic Advisory ({currentItem.model_name || 'heuristic'})
                  </span>
                  {currentItem.ai_classification && (
                    <StatusBadge status="NOT_APPLICABLE" label={currentItem.ai_classification} />
                  )}
                </div>
                <p style={{ color: 'var(--text-secondary)' }}>
                  {currentItem.ai_rationale ||
                    currentItem.wcag_requirement ||
                    'Requires human verification of semantic meaning or visual focus.'}
                </p>
                {(currentItem.surrounding_context || currentItem.dom_snippet) && (
                  <pre tabIndex={0} aria-label="Element DOM context" className="p-2 rounded border font-mono text-[11px] overflow-x-auto whitespace-pre-wrap" style={{ borderColor: 'var(--border-subtle)' }}>
                    <code>{currentItem.surrounding_context || currentItem.dom_snippet}</code>
                  </pre>
                )}
              </div>

              <div className="space-y-3">
                <span className="block text-xs font-semibold" style={{ color: 'var(--text-secondary)' }}>
                  Auditor Decision
                </span>
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                  {DECISIONS.map((d) => {
                    const active = decision === d.value;
                    return (
                      <button
                        key={d.value}
                        type="button"
                        aria-pressed={active}
                        onClick={() => setDecision(d.value)}
                        className="btn-secondary text-xs justify-start"
                        style={{
                          borderColor: active ? 'var(--accent)' : 'var(--border-subtle)',
                          backgroundColor: active ? 'var(--accent-btn-bg)' : 'var(--bg-surface-2)',
                          color: active ? 'var(--accent-btn-text)' : 'var(--text-primary)',
                        }}
                      >
                        <span className="font-mono">[Alt+{d.key}]</span>
                        <span>{d.label}</span>
                      </button>
                    );
                  })}
                </div>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
                  <div>
                    <label htmlFor="triage-auditor-name" className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
                      Auditor Name
                    </label>
                    <input
                      id="triage-auditor-name"
                      type="text"
                      className="input-control w-full"
                      placeholder="e.g. Jane Doe"
                      value={auditorName}
                      onChange={(e) => setAuditorName(e.target.value)}
                    />
                  </div>
                  <div>
                    <label htmlFor="triage-iaap-id" className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
                      IAAP Certification ID
                    </label>
                    <input
                      id="triage-iaap-id"
                      type="text"
                      className="input-control w-full"
                      placeholder="e.g. CPACC-2026-104"
                      value={iaapId}
                      onChange={(e) => setIaapId(e.target.value)}
                    />
                  </div>
                </div>

                <div>
                  <label htmlFor="triage-notes" className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
                    Verification Notes / Audit Trail
                  </label>
                  <textarea
                    id="triage-notes"
                    rows={3}
                    className="input-control w-full"
                    placeholder="Document manual keyboard / screen reader verification observation..."
                    value={notes}
                    onChange={(e) => setNotes(e.target.value)}
                  />
                </div>

                <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={selectedIndex <= 0}
                      onClick={() => setSelectedIndex((i) => Math.max(0, i - 1))}
                      className="btn-secondary text-xs"
                    >
                      Previous
                    </button>
                    <button
                      type="button"
                      disabled={selectedIndex >= items.length - 1}
                      onClick={() => setSelectedIndex((i) => Math.min(items.length - 1, i + 1))}
                      className="btn-secondary text-xs"
                    >
                      Next
                    </button>
                  </div>

                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => void handleSave()}
                    className="btn-primary"
                  >
                    <CheckCircle2 className="w-4 h-4" aria-hidden="true" />
                    <span>{saving ? 'Saving...' : 'Save Decision (Ctrl+Enter)'}</span>
                  </button>
                </div>
              </div>
            </>
          ) : (
            <p className="text-sm py-8 text-center" style={{ color: 'var(--text-muted)' }}>
              Select an item from the review queue to begin auditing.
            </p>
          )}
        </section>
      </div>
    </div>
  );
}
