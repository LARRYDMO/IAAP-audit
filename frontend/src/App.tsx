import { useCallback, useEffect, useRef, useState } from 'react';
import { ArrowRight, CheckSquare, Download, FileText, GitCompare, LayoutGrid, ListChecks, Menu, Moon, RefreshCw, ShieldCheck, Sun } from 'lucide-react';
import { api } from './api';
import { DocumentsQuarantineView } from './components/DocumentsQuarantineView';
import { FixPlanView } from './components/FixPlanView';
import { LauncherDiffView } from './components/LauncherDiffView';
import { OverviewView } from './components/OverviewView';
import { StatusBadge } from './components/StatusBadge';
import { TriageWorkbenchView } from './components/TriageWorkbenchView';
import type { AuditFinding, DashboardView, DocumentsResponse, ReviewQueueResponse, ScanOverviewResponse, ScanStreamEvent, ScanSummary } from './types';
import { useScanProgress } from './useScanProgress';

const NAV_ITEMS: Array<{ id: DashboardView; label: string; icon: typeof LayoutGrid }> = [
  { id: 'overview', label: 'Overview', icon: LayoutGrid },
  { id: 'fix-plan', label: 'Findings & fixes', icon: ListChecks },
  { id: 'documents', label: 'PDF documents', icon: FileText },
  { id: 'triage', label: 'Review queue', icon: CheckSquare },
  { id: 'launcher', label: 'New scan & compare', icon: GitCompare },
];

export function App() {
  const [theme, setTheme] = useState<'dark' | 'light'>(() => localStorage.getItem('a11y_theme') === 'dark' ? 'dark' : 'light');
  const [sidebarOpen, setSidebarOpen] = useState(() => window.innerWidth >= 768);
  const [activeView, setActiveView] = useState<DashboardView>(() =>
    sessionStorage.getItem('a11y_view') === 'launcher' ? 'launcher' : 'overview'
  );
  const [announcement, setAnnouncement] = useState('');
  const [scans, setScans] = useState<ScanSummary[]>([]);
  const [selectedScanId, setSelectedScanId] = useState<number | null>(null);
  const [overview, setOverview] = useState<ScanOverviewResponse | null>(null);
  const [findings, setFindings] = useState<AuditFinding[]>([]);
  const [quarantined, setQuarantined] = useState<AuditFinding[]>([]);
  const [reviewQueue, setReviewQueue] = useState<ReviewQueueResponse | null>(null);
  const [documentsData, setDocumentsData] = useState<DocumentsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [scansLoading, setScansLoading] = useState(true);
  const [findingsLoading, setFindingsLoading] = useState(false);
  const [listError, setListError] = useState('');
  const [detailError, setDetailError] = useState('');
  const errorMsg = listError || detailError;
  const [findingsError, setFindingsError] = useState('');
  const [refreshKey, setRefreshKey] = useState(0);
  const [historyVersion, setHistoryVersion] = useState(0);
  const [trackedId, setTrackedId] = useState<number | null>(null);
  const detailRequest = useRef(0);
  const [filters, setFilters] = useState({ criterion: '', priority: '', journey: '', scope: '', search: '' });

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('a11y_theme', theme);
  }, [theme]);

  useEffect(() => {
    let cancelled = false;
    void api.listScans().then(({ scans: rows }) => {
      if (cancelled) return;
      const savedId = Number(sessionStorage.getItem('a11y_job'));
      const saved = rows.find((scan) => scan.scan_id === savedId);
      const live = saved?.status === 'running' ? saved : rows.find((scan) => scan.status === 'running');
      setScans(rows);
      setTrackedId((id) => {
        const current = rows.find((scan) => scan.scan_id === id);
        if (current?.status === 'running') return id;
        return live?.scan_id ?? current?.scan_id ?? saved?.scan_id ?? null;
      });
      setSelectedScanId((previous) => rows.some((scan) => scan.scan_id === previous)
        ? previous : live?.scan_id ?? rows[0]?.scan_id ?? null);
      setListError('');
    }).catch((err) => {
      if (!cancelled) setListError(err instanceof Error ? err.message : String(err));
    }).finally(() => { if (!cancelled) setScansLoading(false); });
    return () => { cancelled = true; };
  }, [refreshKey, historyVersion]);

  const trackScan = (id: number) => {
    sessionStorage.setItem('a11y_job', String(id));
    setTrackedId(id);
  };
  const onScanStarted = (id: number) => {
    trackScan(id);
    setSelectedScanId(id);
    setHistoryVersion((v) => v + 1);
  };
  const onScanFinished = useCallback((event: ScanStreamEvent) => {
    setAnnouncement(`Scan #${event.scan_id}. ${event.message}`);
    // Keep the user's selection if they are reviewing another scan.
    setHistoryVersion((v) => v + 1);
  }, []);
  const progress = useScanProgress(trackedId, onScanFinished);
  const currentScan = scans.find((scan) => scan.scan_id === selectedScanId);
  const viewingLive = currentScan?.status === 'running' || (progress.running && trackedId === selectedScanId);
  const detailId = viewingLive ? null : currentScan?.scan_id ?? null;
  const reportReady = detailId !== null && currentScan?.status === 'completed';

  const loadScanDetails = useCallback(async (scanId: number) => {
    const request = ++detailRequest.current;
    setLoading(true); setDetailError(''); setOverview(null); setReviewQueue(null); setDocumentsData(null); setQuarantined([]);
    try {
      const [ov, rq, docs, q] = await Promise.all([api.getOverview(scanId), api.getReviewQueue(scanId), api.getDocuments(scanId), api.getFindings(scanId, { scope: 'quarantined' })]);
      if (request !== detailRequest.current) return;
      setOverview(ov); setReviewQueue(rq); setDocumentsData(docs); setQuarantined(q.findings);
    } catch (err) {
      if (request === detailRequest.current) setDetailError(err instanceof Error ? err.message : String(err));
    } finally {
      if (request === detailRequest.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (detailId !== null) void loadScanDetails(detailId);
    else { setLoading(false); setDetailError(''); }
    return () => { detailRequest.current += 1; };
  }, [detailId, loadScanDetails, refreshKey]);

  useEffect(() => {
    if (detailId === null) return;
    let cancelled = false;
    setFindingsLoading(true); setFindingsError(''); setFindings([]);
    const timer = window.setTimeout(() => {
      void api.getFindings(detailId, filters).then((res) => {
        if (!cancelled) setFindings(res.findings);
      }).catch((err) => {
        if (!cancelled) setFindingsError(err instanceof Error ? err.message : String(err));
      }).finally(() => { if (!cancelled) setFindingsLoading(false); });
    }, filters.search ? 200 : 0);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [detailId, filters, refreshKey]);

  const selectView = (view: DashboardView) => {
    sessionStorage.setItem('a11y_view', view);
    setActiveView(view);
    setAnnouncement(`${NAV_ITEMS.find((n) => n.id === view)?.label} opened`);
    if (window.innerWidth < 768) setSidebarOpen(false);
    requestAnimationFrame(() => document.getElementById('main-content')?.focus());
  };

  return (
    <div className="app-shell">
      <a href="#main-content" className="skip-link">Skip to main content</a>
      <div role="status" aria-live="polite" className="sr-only">{announcement}</div>
      <header className="app-header">
        <div className="brand-group">
          <button type="button" className="btn-secondary icon-button" aria-label={sidebarOpen ? 'Collapse navigation' : 'Open navigation'} aria-expanded={sidebarOpen} aria-controls="dashboard-sidebar" onClick={() => setSidebarOpen(!sidebarOpen)}><Menu size={20} aria-hidden="true" /></button>
          <div className="brand-mark"><ShieldCheck size={24} aria-hidden="true" /></div>
          <div><span className="brand-title">Access Review</span><span className="brand-subtitle">Local accessibility pre-audit</span></div>
        </div>
        <div className="header-actions">
          {scans.length > 0 && <div className="scan-picker"><label htmlFor="scan-selector">Scan</label><select id="scan-selector" className="input-control" value={selectedScanId ?? ''} onChange={(e) => {
            const id = Number(e.target.value);
            setSelectedScanId(id);
            if (scans.some((s) => s.scan_id === id && s.status === 'running')) trackScan(id);
          }}>{scans.map((s) => <option key={s.scan_id} value={s.scan_id}>#{s.scan_id} · {s.target_url}{s.status === 'running' ? ' (in progress)' : ''}</option>)}</select></div>}
          {reportReady && <a href={`/api/scans/${detailId}/export/full-pdf`} target="_blank" rel="noreferrer" className="btn-secondary"><Download size={16} aria-hidden="true" /> Report PDF</a>}
          <button type="button" className="btn-primary" onClick={() => selectView('launcher')}>New scan <ArrowRight size={16} aria-hidden="true" /></button>
          <button type="button" className="btn-secondary icon-button" aria-label="Refresh scan data" onClick={() => setRefreshKey((v) => v + 1)}><RefreshCw size={17} aria-hidden="true" /></button>
          <button type="button" className="btn-secondary icon-button" aria-label={theme === 'light' ? 'Switch to dark theme' : 'Switch to light theme'} onClick={() => setTheme(theme === 'light' ? 'dark' : 'light')}>{theme === 'light' ? <Moon size={18} aria-hidden="true" /> : <Sun size={18} aria-hidden="true" />}</button>
        </div>
      </header>
      <div className="workspace-shell">
        {sidebarOpen && <aside id="dashboard-sidebar" className="workspace-sidebar" aria-label="Workspace navigation"><span className="nav-eyebrow">Workspace</span><nav aria-label="Primary navigation">{NAV_ITEMS.map(({ id, label, icon: Icon }) => <button key={id} type="button" className={`nav-item ${activeView === id ? 'is-active' : ''}`} aria-current={activeView === id ? 'page' : undefined} onClick={() => selectView(id)}><Icon size={19} aria-hidden="true" />{label}</button>)}</nav><div className="sidebar-note"><ShieldCheck size={18} aria-hidden="true" /><p>Automated findings, with evidence.<span>A pre-audit does not certify WCAG or legal conformance.</span></p></div></aside>}
        <main id="main-content" tabIndex={-1} className="workspace-main">
          {currentScan && activeView !== 'launcher' && <div className="scan-context"><span className="truncate">{currentScan.target_url}</span><div className="flex items-center gap-2"><span>Scan #{selectedScanId}</span><StatusBadge status={currentScan.status} /></div></div>}
          {detailId !== null && !reportReady && activeView !== 'launcher' && (
            <div role="status" className="notice">
              Scan #{detailId} did not complete. Saved findings may be partial. Start a new scan to generate a final report.
            </div>
          )}
          {errorMsg && <div role="alert" className="notice notice-error"><div><strong>Could not load scan data</strong><p>{errorMsg}</p></div><button type="button" className="btn-secondary" onClick={() => setRefreshKey((v) => v + 1)}><RefreshCw size={16} aria-hidden="true" /> Try again</button></div>}
          <div hidden={activeView !== 'launcher'}>
            <LauncherDiffView
              scans={scans} currentScanId={selectedScanId} scansLoading={scansLoading}
              progress={progress} onScanStarted={onScanStarted}
              onSelectScan={(id) => { setSelectedScanId(id); selectView('overview'); }}
              onAnnounce={setAnnouncement}
            />
          </div>
          {activeView !== 'launcher' && progress.running && (
            <div className="notice flex-wrap">
              <div className="min-w-0">
                <strong>Scan #{trackedId} in progress</strong>
                <p>{progress.reconnecting ? 'Reconnecting to live progress…' : progress.latest?.message ?? 'Waiting for progress…'}</p>
              </div>
              <button type="button" className="btn-secondary" onClick={() => selectView('launcher')}>View progress</button>
            </div>
          )}
          {activeView !== 'launcher' && !viewingLive && (scansLoading || loading ? <div className="empty-state" role="status"><RefreshCw className="animate-spin" size={28} aria-hidden="true" /><h1>Loading your audit</h1><p>Fetching findings and saved evidence.</p></div> : selectedScanId === null && !errorMsg ? <div className="empty-state card-surface"><div className="empty-icon"><ShieldCheck size={32} aria-hidden="true" /></div><span className="eyebrow">Your workspace is ready</span><h1>Start with a website.</h1><p>Run a local WCAG 2.2 pre-audit, inspect the evidence, and get a practical plan for fixing accessibility barriers.</p><button type="button" className="btn-primary" onClick={() => selectView('launcher')}>Create your first scan <ArrowRight size={17} aria-hidden="true" /></button><small>Only scan domains you are authorized to test.</small></div> : <>
            {activeView === 'overview' && overview && <OverviewView overview={overview} onSelectCriterion={(criterion) => { setFilters({ ...filters, criterion }); selectView('fix-plan'); }} onSelectJourney={(journey) => { setFilters({ ...filters, journey }); selectView('fix-plan'); }} onOpenTriage={() => selectView('triage')} onOpenDocuments={() => selectView('documents')} />}
            {activeView === 'fix-plan' && <>{findingsError && <div role="alert" className="notice notice-error"><p>Findings could not be loaded: {findingsError}</p><button type="button" className="btn-secondary" onClick={() => setRefreshKey((v) => v + 1)}>Retry</button></div>}<FixPlanView findings={findings} criteria={overview?.criteria ?? []} journeys={overview?.journeys ?? []} loading={findingsLoading} filters={filters} onFiltersChange={setFilters} onAnnounce={setAnnouncement} /></>}
            {activeView === 'triage' && selectedScanId !== null && <TriageWorkbenchView scanId={selectedScanId} queueData={reviewQueue} loading={loading} onRefresh={async () => { await loadScanDetails(selectedScanId); setRefreshKey((v) => v + 1); }} onAnnounce={setAnnouncement} />}
            {activeView === 'documents' && <DocumentsQuarantineView documentsData={documentsData} quarantinedFindings={quarantined} loading={loading} />}
          </>)}
          {reportReady && activeView !== 'launcher' && <footer className="workspace-footer"><span>Automated pre-audit · WCAG 2.2</span><div><a href={`/api/scans/${selectedScanId}/export/json`} download>Download JSON</a><a href={`/api/scans/${selectedScanId}/export/csv`} download>Download CSV</a><a href={`/api/scans/${selectedScanId}/export/exec-summary-pdf`} target="_blank" rel="noreferrer">Summary PDF</a></div></footer>}
        </main>
      </div>
    </div>
  );
}
export default App;
