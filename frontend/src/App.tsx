import { useCallback, useEffect, useState } from 'react';
import {
  CheckSquare,
  Download,
  FileText,
  GitCompare,
  LayoutGrid,
  ListChecks,
  Menu,
  Moon,
  ShieldCheck,
  Sun,
} from 'lucide-react';
import { api } from './api';
import { DocumentsQuarantineView } from './components/DocumentsQuarantineView';
import { FixPlanView } from './components/FixPlanView';
import { LauncherDiffView } from './components/LauncherDiffView';
import { OverviewView } from './components/OverviewView';
import { StatusBadge } from './components/StatusBadge';
import { TriageWorkbenchView } from './components/TriageWorkbenchView';
import type {
  AuditFinding,
  DashboardView,
  DocumentsResponse,
  ReviewQueueResponse,
  ScanOverviewResponse,
  ScanSummary,
} from './types';

const NAV_ITEMS: Array<{ id: DashboardView; label: string; icon: typeof LayoutGrid }> = [
  { id: 'overview', label: 'Executive Overview', icon: LayoutGrid },
  { id: 'fix-plan', label: 'Developer Fix Plan', icon: ListChecks },
  { id: 'triage', label: 'HITL Triage Workbench', icon: CheckSquare },
  { id: 'documents', label: 'Documents & Quarantine', icon: FileText },
  { id: 'launcher', label: 'Scan Launcher & Diff', icon: GitCompare },
];

export function App() {
  const [theme, setTheme] = useState<'dark' | 'light'>(() => {
    const saved = localStorage.getItem('a11y_theme');
    return saved === 'light' ? 'light' : 'dark';
  });
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [activeView, setActiveView] = useState<DashboardView>('overview');
  const [announcement, setAnnouncement] = useState('');

  const [scans, setScans] = useState<ScanSummary[]>([]);
  const [selectedScanId, setSelectedScanId] = useState<number | null>(null);
  const [overview, setOverview] = useState<ScanOverviewResponse | null>(null);
  const [findings, setFindings] = useState<AuditFinding[]>([]);
  const [quarantined, setQuarantined] = useState<AuditFinding[]>([]);
  const [reviewQueue, setReviewQueue] = useState<ReviewQueueResponse | null>(null);
  const [documentsData, setDocumentsData] = useState<DocumentsResponse | null>(null);

  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');

  const [filters, setFilters] = useState({
    criterion: '',
    priority: '',
    journey: '',
    scope: '',
    search: '',
  });

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('a11y_theme', theme);
  }, [theme]);

  const loadScans = useCallback(async (preferredId?: number) => {
    const res = await api.listScans();
    setScans(res.scans);
    if (res.scans.length > 0) {
      setSelectedScanId((prev) => preferredId || prev || res.scans[0].scan_id);
    }
  }, []);

  useEffect(() => {
    void loadScans().catch((err) => {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    });
  }, [loadScans]);

  const loadScanDetails = useCallback(async (scanId: number) => {
    setLoading(true);
    setErrorMsg('');
    try {
      const [ov, rq, docs, qFindings] = await Promise.all([
        api.getOverview(scanId),
        api.getReviewQueue(scanId),
        api.getDocuments(scanId),
        api.getFindings(scanId, { scope: 'quarantined' }),
      ]);
      setOverview(ov);
      setReviewQueue(rq);
      setDocumentsData(docs);
      setQuarantined(qFindings.findings);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (selectedScanId !== null) {
      void loadScanDetails(selectedScanId);
    }
  }, [selectedScanId, loadScanDetails]);

  useEffect(() => {
    if (selectedScanId === null) return;
    let cancelled = false;
    void api
      .getFindings(selectedScanId, filters)
      .then((res) => {
        if (!cancelled) setFindings(res.findings);
      })
      .catch(() => {
        if (!cancelled) setFindings([]);
      });
    return () => {
      cancelled = true;
    };
  }, [selectedScanId, filters]);

  const currentScan = scans.find((s) => s.scan_id === selectedScanId);

  return (
    <div className="min-h-screen flex flex-col" style={{ backgroundColor: 'var(--bg-app)', color: 'var(--text-primary)' }}>
      <a href="#main-content" className="skip-link">
        Skip to main content
      </a>

      <div role="status" aria-live="polite" className="sr-only">
        {announcement}
      </div>

      {/* Top Bar */}
      <header
        className="border-b px-4 py-3 flex flex-wrap items-center justify-between gap-3 sticky top-0 z-30"
        style={{
          backgroundColor: 'var(--bg-surface)',
          borderColor: 'var(--border-subtle)',
        }}
      >
        <div className="flex items-center gap-3">
          <button
            type="button"
            aria-label={sidebarOpen ? 'Collapse navigation sidebar' : 'Expand navigation sidebar'}
            aria-expanded={sidebarOpen}
            aria-controls="dashboard-sidebar"
            onClick={() => setSidebarOpen((v) => !v)}
            className="btn-secondary px-2.5"
          >
            <Menu className="w-4 h-4" aria-hidden="true" />
          </button>

          <div className="flex items-center gap-2">
            <ShieldCheck className="w-6 h-6 shrink-0" aria-hidden="true" style={{ color: 'var(--accent)' }} />
            <div>
              <span className="font-bold text-sm block leading-tight">
                IAAP / WCAG 2.2 AA Audit Workbench
              </span>
              <span className="text-xs block" style={{ color: 'var(--text-muted)' }}>
                {currentScan ? currentScan.target_url : 'Local Pre-Audit Console'}
              </span>
            </div>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <div className="flex items-center gap-2">
            <label htmlFor="scan-selector" className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
              Scan:
            </label>
            <select
              id="scan-selector"
              className="input-control text-xs max-w-[240px]"
              value={selectedScanId ?? ''}
              onChange={(e) => setSelectedScanId(Number(e.target.value))}
            >
              {scans.map((s) => (
                <option key={s.scan_id} value={s.scan_id}>
                  #{s.scan_id} ({s.status}) - {s.target_url}
                </option>
              ))}
            </select>
          </div>

          {overview?.scan.model_used && (
            <StatusBadge status="NOT_APPLICABLE" label={`Model: ${overview.scan.model_used}`} />
          )}

          {selectedScanId !== null && (
            <div className="flex flex-wrap items-center gap-1.5">
              <a
                href={`/api/scans/${selectedScanId}/export/full-pdf`}
                target="_blank"
                rel="noreferrer"
                className="btn-primary text-xs"
              >
                <Download className="w-3.5 h-3.5" aria-hidden="true" />
                <span>Full PDF</span>
              </a>
              <a
                href={`/api/scans/${selectedScanId}/export/exec-summary-pdf`}
                target="_blank"
                rel="noreferrer"
                className="btn-secondary text-xs"
              >
                <span>Exec PDF</span>
              </a>
              <a
                href={`/api/scans/${selectedScanId}/export/json`}
                download={`scan_${selectedScanId}_audit.json`}
                className="btn-secondary text-xs"
              >
                <span>JSON</span>
              </a>
              <a
                href={`/api/scans/${selectedScanId}/export/csv`}
                download={`scan_${selectedScanId}_jira.csv`}
                className="btn-secondary text-xs"
              >
                <span>CSV</span>
              </a>
            </div>
          )}

          <button
            type="button"
            aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
            aria-pressed={theme === 'dark'}
            onClick={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
            className="btn-secondary text-xs"
          >
            {theme === 'dark' ? (
              <>
                <Sun className="w-4 h-4" aria-hidden="true" />
                <span>Light</span>
              </>
            ) : (
              <>
                <Moon className="w-4 h-4" aria-hidden="true" />
                <span>Dark</span>
              </>
            )}
          </button>
        </div>
      </header>

      {/* Shell Body */}
      <div className="flex-1 flex flex-col md:flex-row">
        {sidebarOpen && (
          <aside
            id="dashboard-sidebar"
            aria-label="Dashboard sections"
            className="w-full md:w-64 shrink-0 border-b md:border-b-0 md:border-r p-3"
            style={{
              backgroundColor: 'var(--bg-surface)',
              borderColor: 'var(--border-subtle)',
            }}
          >
            <nav aria-label="Primary dashboard views" className="space-y-1.5">
              {NAV_ITEMS.map((item) => {
                const Icon = item.icon;
                const active = activeView === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    aria-current={active ? 'page' : undefined}
                    onClick={() => {
                      setActiveView(item.id);
                      setAnnouncement(`Switched to ${item.label}`);
                    }}
                    className="w-full flex items-center gap-2.5 px-3 py-2.5 rounded-lg text-sm font-medium text-left transition-colors cursor-pointer min-h-[40px]"
                    style={{
                      backgroundColor: active ? 'var(--accent-btn-bg)' : 'transparent',
                      color: active ? 'var(--accent-btn-text)' : 'var(--text-primary)',
                    }}
                  >
                    <Icon className="w-4 h-4 shrink-0" aria-hidden="true" />
                    <span>{item.label}</span>
                  </button>
                );
              })}
            </nav>

            <div
              className="mt-6 p-3 rounded-lg border text-xs space-y-1"
              style={{
                backgroundColor: 'var(--bg-surface-2)',
                borderColor: 'var(--border-subtle)',
                color: 'var(--text-muted)',
              }}
            >
              <strong className="block" style={{ color: 'var(--text-secondary)' }}>
                Disclosure
              </strong>
              <span>
                Automated pre-audit findings; not a certification of legal conformance.
              </span>
            </div>
          </aside>
        )}

        <main id="main-content" tabIndex={-1} className="flex-1 p-5 md:p-7 max-w-[1440px] w-full mx-auto">
          {errorMsg && (
            <div role="alert" className="mb-4 p-4 rounded-lg border badge-fail text-sm">
              Error loading scan data: {errorMsg}
            </div>
          )}

          {activeView === 'overview' && overview && (
            <OverviewView
              overview={overview}
              onSelectCriterion={(sc) => {
                setFilters((f) => ({ ...f, criterion: sc }));
                setActiveView('fix-plan');
                setAnnouncement(`Filtered Fix Plan to WCAG ${sc}`);
              }}
              onSelectJourney={(journey) => {
                setFilters((f) => ({ ...f, journey }));
                setActiveView('fix-plan');
                setAnnouncement(`Filtered Fix Plan to journey ${journey}`);
              }}
              onOpenTriage={() => setActiveView('triage')}
              onOpenDocuments={() => setActiveView('documents')}
            />
          )}

          {activeView === 'fix-plan' && (
            <FixPlanView
              findings={findings}
              criteria={overview?.criteria || []}
              journeys={overview?.journeys || []}
              loading={loading}
              filters={filters}
              onFiltersChange={setFilters}
              onAnnounce={setAnnouncement}
            />
          )}

          {activeView === 'triage' && selectedScanId !== null && (
            <TriageWorkbenchView
              scanId={selectedScanId}
              queueData={reviewQueue}
              loading={loading}
              onRefresh={async () => {
                await loadScanDetails(selectedScanId);
                const fresh = await api.getFindings(selectedScanId, filters);
                setFindings(fresh.findings);
              }}
              onAnnounce={setAnnouncement}
            />
          )}

          {activeView === 'documents' && (
            <DocumentsQuarantineView
              documentsData={documentsData}
              quarantinedFindings={quarantined}
              loading={loading}
            />
          )}

          {activeView === 'launcher' && selectedScanId !== null && (
            <LauncherDiffView
              scans={scans}
              currentScanId={selectedScanId}
              onScanStartedOrCompleted={async (newId) => {
                await loadScans(newId);
                await loadScanDetails(newId);
              }}
              onSelectScan={(id) => {
                setSelectedScanId(id);
                setActiveView('overview');
              }}
              onAnnounce={setAnnouncement}
            />
          )}

          {!overview && !errorMsg && activeView === 'overview' && (
            <div className="card-surface p-8 text-center">
              <h1 className="text-xl font-bold mb-2">Loading Accessibility Audit Workspace...</h1>
              <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>
                {scans.length === 0 ? 'Waiting for scan records or launch a new scan from Scan Launcher.' : 'Fetching scan data...'}
              </p>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}

export default App;
