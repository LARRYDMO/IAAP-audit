export type DashboardView = 'overview' | 'fix-plan' | 'triage' | 'documents' | 'launcher';

export interface ScanSummary {
  scan_id: number;
  id: number;
  target_url: string;
  urls: string;
  created_at: string;
  status: string;
  pass_count: number;
  fail_count: number;
  review_count: number;
  open_root_causes: number;
  model_used: string;
  wcag_level?: 'AA' | 'AAA';
  enable_ai?: boolean;
  compliance_profile?: string;
  runtime_seconds?: number | null;
}

export interface CriterionResult {
  id: string;
  sc: string;
  title: string;
  level: string;
  principle: string;
  outcome: string;
  verdict: string;
  verdict_label: string;
  pages_flagged: number;
  fail_count: number;
  review_count: number;
  quarantined_note: string;
  auditor_decision?: Record<string, unknown> | null;
}

export interface JourneySummary {
  id: string;
  name: string;
  priority: string;
  page_count: number;
  finding_count: number;
  sample_urls?: string[];
}

export interface TopFixRow {
  priority: string;
  root_cause_id: string;
  title: string;
  criteria: string;
  owner: string;
  effort: string;
  where: string;
  recommended_fix: string;
  primary_finding_id?: string;
  status?: string;
  screenshot_url?: string;
}

export interface ScanOverviewResponse {
  scan: {
    scan_id: number;
    target_url: string;
    created_at: string;
    status: string;
    auditor_verification?: {
      status?: string;
      auditor_name?: string;
      iaap_id?: string;
    } | null;
    compliance_profile?: Record<string, unknown> | null;
    model_used: string;
    wcag_level?: 'AA' | 'AAA';
  };
  kpis: {
    open_fail_root_causes: number;
    pending_review_tasks: number;
    journeys_impacted: number;
    pdfs_audited: number;
    pdfs_total: number;
    pages_inspected: number;
    pages_total: number;
  };
  verdict_grid_counts?: Record<string, number> | null;
  criteria: CriterionResult[];
  journeys: JourneySummary[];
  top_5_fixes: TopFixRow[];
  summary?: Record<string, unknown>;
  scope_summary?: Record<string, unknown>;
  ai_health: {
    ai_enabled: boolean;
    ai_metrics?: Record<string, unknown>;
    ai_triage_summary?: Record<string, unknown>;
    image_pixel_summary?: Record<string, unknown>;
  };
}

export interface FindingOccurrence {
  url?: string;
  page_url?: string;
  selector?: string;
  display_selector?: string;
  page_title?: string;
}

export interface ActionMeasurement {
  label: string;
  current?: string | number | null;
  required?: string | number | null;
  recommended?: string | number | null;
  unit?: string;
  provenance?: string;
}

export interface ContrastRecommendation {
  foreground?: string;
  background?: string;
  recommended_foreground?: string;
  recommended_background?: string;
  observed_ratio?: number | string | null;
  required_ratio?: number | string | null;
  recommended_ratio?: number | string | null;
  threshold_basis?: string;
}

export interface ActionLocation {
  url?: string;
  selector?: string;
  screenshot_url?: string;
  screenshot_kind?: string;
  images?: Array<{ url: string; kind?: string; caption?: string; view_label?: string; capture?: { evidence_scope?: string; capture?: { evidence_scope?: string } } }>;
  viewport?: { width: number; height: number };
  bounds?: { x: number; y: number; width: number; height: number };
  coordinate_space?: string;
  scroll?: { x?: number; y?: number };
  device_pixel_ratio?: number;
  unavailable_reason?: string;
  observation?: string;
  measurements?: ActionMeasurement[];
  contrast?: ContrastRecommendation;
  source_change?: string;
  source_html?: string;
  repair_steps?: string[];
  verification_steps?: string[];
  limitations?: string[];
}

export interface FindingActionGuide {
  requirement?: string;
  observed?: string;
  repair_steps?: string[];
  verification_steps?: string[];
  source_change?: string;
  measurements?: ActionMeasurement[];
  contrast?: ContrastRecommendation;
  locations?: ActionLocation[];
  limitations?: string[];
  source_applied?: false;
  verification_status?: 'UNVERIFIED';
}

export interface AuditFinding {
  id?: number | string;
  root_cause_id: string;
  public_id?: string;
  rule_id: string;
  title: string;
  wcag_criterion: string;
  sc?: string[];
  outcome: string;
  priority: string;
  severity?: string;
  owner?: string;
  effort?: string;
  url: string;
  selector: string;
  display_selector?: string;
  display_title?: string;
  description?: string;
  wcag_requirement?: string;
  wcag_title?: string;
  wcag_understanding_url?: string;
  wcag_level?: string;
  barrier_summary?: string;
  expected_result?: string;
  expected_behavior?: string;
  expected_condition?: string;
  actual_result?: string;
  actual_behavior?: string;
  observed_condition?: string;
  repro_steps?: string[] | string;
  reproduction_steps?: string[] | string;
  recommended_fix?: string;
  recommendation?: string;
  fix?: {
    title?: string;
    general?: string;
    code_example?: string;
  } | null;
  before_code?: string;
  after_code?: string;
  dom_snippet?: string;
  code_snippet?: string;
  fix_snippet?: string;
  html_snippet?: string;
  affected_urls_list?: string[];
  occurrences?: FindingOccurrence[];
  occurrence_count?: number;
  journeys?: string[];
  in_scope?: boolean;
  is_quarantined?: boolean;
  flags?: string[];
  screenshot_url?: string;
  finding_status?: string;
  action_guide?: FindingActionGuide;
  auditor_decision?: {
    decision?: string;
    auditor_name?: string;
    auditor_certification_id?: string;
    auditor_notes?: string;
  } | null;
  evidence?: Array<{
    evidence_type?: string;
    file_path?: string;
    dom_snippet?: string;
    data_uri?: string;
  }>;
}

export interface FindingsResponse {
  scan_id: number;
  total: number;
  quarantined_count: number;
  findings: AuditFinding[];
  fix_plan: TopFixRow[];
}

export interface ReviewQueueItem {
  target_type: 'finding' | 'review_task';
  target_id: string;
  criterion: string;
  rule_id: string;
  title: string;
  risk: string;
  priority?: string;
  outcome: string;
  selector: string;
  dom_snippet?: string;
  journeys: string[];
  affected_urls: string[];
  decision: string;
  auditor_name: string;
  auditor_certification_id: string;
  auditor_notes: string;
  screenshot_uri?: string;
  model_name?: string;
  ai_classification?: string;
  surrounding_context?: string;
  ai_rationale?: string;
  wcag_requirement?: string;
  updated_at?: string;
}

export interface ReviewQueueResponse {
  scan_id: number;
  progress: {
    resolved: number;
    total: number;
  };
  items: ReviewQueueItem[];
}

export interface DocumentAuditRow {
  url: string;
  document_url?: string;
  file_name?: string;
  title?: string;
  audit_outcome: string;
  retrieval_status?: string;
  is_tagged?: boolean;
  lang?: string;
  page_count?: number;
  bookmarks_display?: string;
  forms_display?: string;
  content_type?: string;
  issues_list?: string[];
}

export interface DocumentsResponse {
  scan_id: number;
  documents: DocumentAuditRow[];
  viewer_skips: Array<{
    domain: string;
    count: number;
    urls: string[];
  }>;
  viewer_skip_summaries: Array<Record<string, unknown>>;
}

export interface ScanDiffResponse {
  baseline_scan_id: number;
  target_scan_id: number;
  summary: {
    fixed: number;
    new: number;
    remaining: number;
  };
  resolved_findings: AuditFinding[];
  new_findings: AuditFinding[];
  persisting_findings: AuditFinding[];
  criterion_deltas: Array<{
    sc: string;
    title: string;
    before: string;
    after: string;
  }>;
}

export interface ScanStreamEvent {
  event_id?: number;
  scan_id: number;
  stage: string;
  status: string;
  message: string;
  pages_done: number;
  pages_total: number;
  elapsed_seconds: number;
}
