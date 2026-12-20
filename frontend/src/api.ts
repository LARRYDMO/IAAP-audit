import type {
  DocumentsResponse,
  FindingsResponse,
  ReviewQueueResponse,
  ScanDiffResponse,
  ScanOverviewResponse,
  ScanSummary,
} from './types';

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    try {
      const errBody = (await res.json()) as { detail?: unknown };
      if (typeof errBody.detail === 'string') msg = errBody.detail;
      else if (Array.isArray(errBody.detail)) {
        msg = errBody.detail.map((item) => {
          const error = item as { loc?: string[]; msg?: string };
          return `${error.loc?.filter((part) => part !== 'body').join('.') || 'Request'}: ${error.msg || 'Invalid value'}`;
        }).join('; ');
      }
    } catch {
      // ignore non-json body
    }
    throw new Error(msg);
  }
  return (await res.json()) as T;
}

export const api = {
  listScans: () => fetchJson<{ scans: ScanSummary[] }>('/api/scans'),

  getOverview: (scanId: number, complianceProfile?: string) => {
    const qs = complianceProfile
      ? `?compliance_profile=${encodeURIComponent(complianceProfile)}`
      : '';
    return fetchJson<ScanOverviewResponse>(`/api/scans/${scanId}/overview${qs}`);
  },

  getFindings: (
    scanId: number,
    filters: {
      criterion?: string;
      priority?: string;
      journey?: string;
      scope?: string;
      search?: string;
    } = {},
  ) => {
    const params = new URLSearchParams();
    if (filters.criterion) params.set('criterion', filters.criterion);
    if (filters.priority) params.set('priority', filters.priority);
    if (filters.journey) params.set('journey', filters.journey);
    if (filters.scope) params.set('scope', filters.scope);
    if (filters.search) params.set('search', filters.search);
    const qs = params.toString();
    return fetchJson<FindingsResponse>(`/api/scans/${scanId}/findings${qs ? `?${qs}` : ''}`, {
      headers: { 'X-Findings-View': 'dashboard' },
    });
  },

  getDocuments: (scanId: number) => fetchJson<DocumentsResponse>(`/api/scans/${scanId}/documents`),

  getDiff: (scanId: number, otherScanId: number) =>
    fetchJson<ScanDiffResponse>(`/api/scans/${scanId}/diff/${otherScanId}`),

  getReviewQueue: (
    scanId: number,
    filters: {
      criterion?: string;
      risk?: string;
      decision_status?: string;
    } = {},
  ) => {
    const params = new URLSearchParams();
    if (filters.criterion) params.set('criterion', filters.criterion);
    if (filters.risk) params.set('risk', filters.risk);
    if (filters.decision_status) params.set('decision_status', filters.decision_status);
    const qs = params.toString();
    return fetchJson<ReviewQueueResponse>(
      `/api/scans/${scanId}/review-queue${qs ? `?${qs}` : ''}`,
    );
  },

  saveReviewDecision: (
    scanId: number,
    payload: {
      target_type: 'finding' | 'review_task';
      target_id: string;
      decision: string;
      auditor_name: string;
      iaap_id: string;
      notes: string;
    },
  ) =>
    fetchJson<{
      decision: Record<string, unknown>;
      verdict_grid_counts: Record<string, number>;
      open_fail_root_causes: number;
    }>(`/api/scans/${scanId}/review-decisions`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  recalculateScan: (scanId: number) =>
    fetchJson<Record<string, unknown>>(`/api/scans/${scanId}/recalculate`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    }),

  startScan: (payload: {
    target_url: string;
    authorize_target: boolean;
    compliance_profile: string;
    enable_ai: boolean;
    wcag_level: 'AA' | 'AAA';
  }) =>
    fetchJson<{ scan_id: number; status: string }>('/api/scans/start', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
};
