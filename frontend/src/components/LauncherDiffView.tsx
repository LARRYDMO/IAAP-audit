import { useEffect, useRef, useState, type FormEvent } from 'react';
import { GitCompare, Play, RefreshCw } from 'lucide-react';
import { api } from '../api';
import type { ScanDiffResponse, ScanStreamEvent, ScanSummary } from '../types';
import { StatusBadge } from './StatusBadge';

interface LauncherDiffViewProps {
  scans: ScanSummary[];
  currentScanId: number | null;
  onScanStartedOrCompleted: (newScanId: number) => Promise<void>;
  onSelectScan: (scanId: number) => void;
  onAnnounce: (msg: string) => void;
}

const PIPELINE_STAGES = [
  'queued',
  'crawl',
  'axe',
  'heuristics',
  'documents',
  'ai_triage',
  'ai_vision',
  'report_export',
  'completed',
];

export function LauncherDiffView({
  scans,
  currentScanId,
  onScanStartedOrCompleted,
  onSelectScan,
  onAnnounce,
}: LauncherDiffViewProps) {
  const [targetUrl, setTargetUrl] = useState('');
  const [maxPages, setMaxPages] = useState(25);
  const [complianceProfile, setComplianceProfile] = useState('global_full');
  const [enableAi, setEnableAi] = useState(false);
  const [wcagLevel, setWcagLevel] = useState<'AA' | 'AAA'>('AA');
  const [submitting, setSubmitting] = useState(false);
  const [launchError, setLaunchError] = useState('');
  const [activeJobId, setActiveJobId] = useState<number | null>(null);
  const [latestEvent, setLatestEvent] = useState<ScanStreamEvent | null>(null);
  const [logs, setLogs] = useState<ScanStreamEvent[]>([]);
  const eventSourceRef = useRef<EventSource | null>(null);

  const [baseScanId, setBaseScanId] = useState<number | null>(
    () => scans[1]?.scan_id ?? currentScanId,
  );
  const [compareScanId, setCompareScanId] = useState<number | null>(() => currentScanId);
  const [diffData, setDiffData] = useState<ScanDiffResponse | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [diffError, setDiffError] = useState('');

  useEffect(() => {
    setBaseScanId((id) => id ?? scans[1]?.scan_id ?? currentScanId);
    setCompareScanId((id) => id ?? currentScanId);
  }, [scans, currentScanId]);

  useEffect(() => {
    return () => {
      eventSourceRef.current?.close();
    };
  }, []);

  const handleLaunch = async (e: FormEvent) => {
    e.preventDefault();
    setLaunchError('');
    setSubmitting(true);
    setLogs([]);
    setLatestEvent(null);
    eventSourceRef.current?.close();

    try {
      const started = await api.startScan({
        target_url: targetUrl,
        max_pages: maxPages,
        compliance_profile: complianceProfile,
        enable_ai: enableAi,
        wcag_level: wcagLevel,
      });
      setActiveJobId(started.scan_id);
      onAnnounce(`Started scan #${started.scan_id} for ${targetUrl}`);

      const es = new EventSource(`/api/scans/${started.scan_id}/stream`);
      eventSourceRef.current = es;
      es.onmessage = (ev) => {
        try {
          const parsed = JSON.parse(ev.data) as ScanStreamEvent;
          setLatestEvent(parsed);
          setLogs((prev) => [...prev.slice(-149), parsed]);
          if (parsed.status === 'completed' || parsed.status === 'error') {
            es.close();
            void onScanStartedOrCompleted(started.scan_id);
          }
        } catch {
          // ignore unparseable SSE chunk
        }
      };
      es.onerror = () => {
        es.close();
        setLaunchError('The live connection was interrupted. The scan may still be running. Refresh the scan list to check its status before starting another scan.');
      };
    } catch (err) {
      setLaunchError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  const handleCompare = async () => {
    if (!baseScanId || !compareScanId) return;
    setDiffLoading(true);
    setDiffError('');
    try {
      const res = await api.getDiff(baseScanId, compareScanId);
      setDiffData(res);
      onAnnounce(
        `Compared scan #${baseScanId} with #${compareScanId}: ${res.summary.fixed} fixed, ${res.summary.new} new.`,
      );
    } catch (err) {
      setDiffError(err instanceof Error ? err.message : String(err));
    } finally {
      setDiffLoading(false);
    }
  };

  const currentStageIdx = PIPELINE_STAGES.indexOf(latestEvent?.stage || 'queued');
  const scanRunning = activeJobId !== null && !['completed', 'error'].includes(latestEvent?.status || '') && !launchError;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold tracking-tight" style={{ color: 'var(--text-primary)' }}>
          New scan &amp; compare
        </h1>
        <p className="text-sm mt-1" style={{ color: 'var(--text-secondary)' }}>
          Choose a WCAG target, scan an authorized website, then review the findings and practical fixes.
        </p>
      </div>

      {/* Scan Launcher */}
      <section aria-labelledby="launcher-heading" className="card-surface p-5 space-y-4">
        <h2 id="launcher-heading" className="text-base font-semibold" style={{ color: 'var(--text-primary)' }}>
          Start a website pre-audit
        </h2>

        <form onSubmit={(e) => void handleLaunch(e)} className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 items-end">
          <div className="sm:col-span-2">
            <label htmlFor="launch-target-url" className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
              Authorized Target URL
            </label>
            <input
              id="launch-target-url"
              type="url"
              required
              className="input-control w-full"
              value={targetUrl}
              placeholder="https://example.com"
              autoComplete="url"
              aria-describedby="launch-scope-note"
              onChange={(e) => setTargetUrl(e.target.value)}
            />
          </div>

          <div>
            <label htmlFor="launch-max-pages" className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
              Max Pages
            </label>
            <input
              id="launch-max-pages"
              type="number"
              min={1}
              max={500}
              className="input-control w-full"
              value={maxPages}
              onChange={(e) => setMaxPages(Number(e.target.value) || 25)}
            />
          </div>

          <div>
            <label htmlFor="launch-profile" className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
              Regional reference
            </label>
            <select
              id="launch-profile"
              className="input-control w-full"
              value={complianceProfile}
              onChange={(e) => setComplianceProfile(e.target.value)}
            >
              <option value="global_full">WCAG (global)</option>
              <option value="eu_eaa">EU EAA / EN 301 549</option>
              <option value="us_ada_508">US ADA / Section 508</option>
            </select>
          </div>

          <div>
            <label htmlFor="launch-wcag-level" className="block text-xs font-medium mb-1">WCAG 2.2 target</label>
            <select id="launch-wcag-level" className="input-control w-full" value={wcagLevel} onChange={(e) => setWcagLevel(e.target.value as 'AA' | 'AAA')}>
              <option value="AA">Level AA (includes A)</option>
              <option value="AAA">Level AAA (includes A and AA)</option>
            </select>
          </div>
          <p id="launch-scope-note" className="text-sm sm:col-span-3" style={{ color: 'var(--text-secondary)' }}>The target controls the criteria assessed. Some criteria need manual evaluation; an automated scan cannot establish conformance. Domain authorization and download safety rules still apply.</p>
          <div className="sm:col-span-2 flex items-center gap-2 py-2">
            <input
              id="launch-enable-ai"
              type="checkbox"
              checked={enableAi}
              onChange={(e) => setEnableAi(e.target.checked)}
              className="w-6 h-6 accent-sky-500 cursor-pointer shrink-0"
            />
            <label htmlFor="launch-enable-ai" className="text-sm" style={{ color: 'var(--text-primary)' }}>
              Add optional local AI context checks (Ollama)
            </label>
          </div>

          <div className="sm:col-span-2 flex justify-end">
            <button type="submit" disabled={submitting || scanRunning} className="btn-primary">
              <Play className="w-4 h-4" aria-hidden="true" />
              <span>{submitting ? 'Launching...' : scanRunning ? 'Scan in progress...' : 'Start Authorized Scan'}</span>
            </button>
          </div>
        </form>

        {launchError && (
          <div role="alert" className="p-3 rounded-lg border text-sm badge-fail">
            {launchError}
          </div>
        )}

        {activeJobId !== null && (
          <div className="space-y-3 pt-2 border-t" style={{ borderColor: 'var(--border-subtle)' }}>
            <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span>
                Scan <strong>#{activeJobId}</strong> &bull; Stage: <strong>{latestEvent?.stage || 'queued'}</strong>
                {latestEvent?.pages_total ? ` • Pages ${latestEvent.pages_done}/${latestEvent.pages_total}` : ''}
              </span>
              {latestEvent?.status === 'completed' && (
                <button
                  type="button"
                  onClick={() => onSelectScan(activeJobId)}
                  className="btn-primary text-xs"
                >
                  Open Scan #{activeJobId} Overview
                </button>
              )}
            </div>

            <p role="status" className="text-sm" style={{ color: 'var(--text-secondary)' }}>{latestEvent?.message || 'Your scan is queued.'}</p>
            <details className="technical-details"><summary>Technical progress log</summary><div className="flex flex-wrap gap-1.5 mt-3">
              {PIPELINE_STAGES.map((st, idx) => (
                <span
                  key={st}
                  className={`px-2 py-1 rounded text-[11px] font-mono ${
                    idx < currentStageIdx
                      ? 'badge-pass'
                      : idx === currentStageIdx
                        ? 'badge-warn'
                        : 'badge-na'
                  }`}
                >
                  {st}
                </span>
              ))}
            </div>

            <pre
              tabIndex={0}
              aria-label="Live scan progress log"
              className="p-3 rounded-lg border text-xs font-mono max-h-48 overflow-y-auto"
              style={{
                backgroundColor: 'var(--bg-surface-2)',
                borderColor: 'var(--border-subtle)',
                color: 'var(--text-secondary)',
              }}
            >
              {logs.map((l) => `[${l.stage}] ${l.message}`).join('\n') || 'Waiting for worker...'}
            </pre></details>
          </div>
        )}
      </section>

      {/* Side-by-side Scan Diff */}
      <section aria-labelledby="diff-heading" className="card-surface p-5 space-y-4">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 id="diff-heading" className="text-base font-semibold" style={{ color: 'var(--text-primary)' }}>
              Compare two scans
            </h2>
            <p className="text-xs mt-0.5" style={{ color: 'var(--text-secondary)' }}>
              See which findings disappeared, appeared, or remain between two saved scans.
            </p>
          </div>

          <div className="flex flex-wrap items-end gap-3">
            <div>
              <label htmlFor="diff-base-scan" className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
                Baseline Scan
              </label>
              <select
                id="diff-base-scan"
                className="input-control text-xs"
                value={baseScanId ?? ''}
                onChange={(e) => setBaseScanId(Number(e.target.value))}
              >
                {scans.map((s) => (
                  <option key={s.scan_id} value={s.scan_id}>
                    #{s.scan_id} - {s.target_url}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label htmlFor="diff-target-scan" className="block text-xs font-medium mb-1" style={{ color: 'var(--text-secondary)' }}>
                Target Scan
              </label>
              <select
                id="diff-target-scan"
                className="input-control text-xs"
                value={compareScanId ?? ''}
                onChange={(e) => setCompareScanId(Number(e.target.value))}
              >
                {scans.map((s) => (
                  <option key={s.scan_id} value={s.scan_id}>
                    #{s.scan_id} - {s.target_url}
                  </option>
                ))}
              </select>
            </div>

            <button
              type="button"
              onClick={() => void handleCompare()}
              disabled={diffLoading || !baseScanId || !compareScanId || baseScanId === compareScanId}
              className="btn-primary text-xs"
            >
              {diffLoading ? <RefreshCw className="w-3.5 h-3.5 animate-spin" aria-hidden="true" /> : <GitCompare className="w-3.5 h-3.5" aria-hidden="true" />}
              <span>Compare Scans</span>
            </button>
          </div>
        </div>

        {scans.length < 2 && <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>Complete two scans of the same website to compare findings.</p>}
        {diffError && <p role="alert" className="notice notice-error">Could not compare scans: {diffError}</p>}
        {diffData && (
          <div className="space-y-4 pt-2">
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <div className="p-3 rounded-lg border" style={{ backgroundColor: 'var(--bg-surface-2)', borderColor: 'var(--pass-border)' }}>
                <span className="text-xs font-semibold" style={{ color: 'var(--pass-text)' }}>Fixed Issues</span>
                <p className="text-2xl font-bold mt-1">{diffData.summary.fixed}</p>
              </div>
              <div className="p-3 rounded-lg border" style={{ backgroundColor: 'var(--bg-surface-2)', borderColor: 'var(--fail-border)' }}>
                <span className="text-xs font-semibold" style={{ color: 'var(--fail-text)' }}>New Regressions</span>
                <p className="text-2xl font-bold mt-1">{diffData.summary.new}</p>
              </div>
              <div className="p-3 rounded-lg border" style={{ backgroundColor: 'var(--bg-surface-2)', borderColor: 'var(--border-subtle)' }}>
                <span className="text-xs font-semibold" style={{ color: 'var(--text-secondary)' }}>Persisting Issues</span>
                <p className="text-2xl font-bold mt-1">{diffData.summary.remaining}</p>
              </div>
            </div>

            {diffData.criterion_deltas.length > 0 && (
              <div className="overflow-x-auto">
                <table className="w-full text-xs text-left border-collapse">
                  <thead>
                    <tr className="border-b" style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}>
                      <th scope="col" className="py-2 pr-3">Criterion</th>
                      <th scope="col" className="py-2 px-3">Title</th>
                      <th scope="col" className="py-2 px-3">Before (#{diffData.baseline_scan_id})</th>
                      <th scope="col" className="py-2 pl-3">After (#{diffData.target_scan_id})</th>
                    </tr>
                  </thead>
                  <tbody>
                    {diffData.criterion_deltas.map((d) => (
                      <tr key={d.sc} className="border-b last:border-0" style={{ borderColor: 'var(--border-subtle)' }}>
                        <td className="py-2 pr-3 font-mono font-semibold">{d.sc}</td>
                        <td className="py-2 px-3">{d.title}</td>
                        <td className="py-2 px-3"><StatusBadge status={d.before} /></td>
                        <td className="py-2 pl-3"><StatusBadge status={d.after} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  );
}
