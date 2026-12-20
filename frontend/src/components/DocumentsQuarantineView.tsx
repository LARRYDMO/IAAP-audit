import { useState, type KeyboardEvent } from 'react';
import { ChevronDown, ChevronRight, FileText, ShieldAlert } from 'lucide-react';
import type { AuditFinding, DocumentsResponse } from '../types';
import { StatusBadge } from './StatusBadge';

interface DocumentsQuarantineViewProps {
  documentsData: DocumentsResponse | null;
  quarantinedFindings: AuditFinding[];
  loading: boolean;
}

export function DocumentsQuarantineView({
  documentsData,
  quarantinedFindings,
  loading,
}: DocumentsQuarantineViewProps) {
  const [activeTab, setActiveTab] = useState<'docs' | 'quarantine'>('docs');
  const [expandedDomain, setExpandedDomain] = useState<string | null>(null);

  const onTabKeyDown = (e: KeyboardEvent<HTMLButtonElement>) => {
    if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
      e.preventDefault();
      setActiveTab((prev) => (prev === 'docs' ? 'quarantine' : 'docs'));
      document.getElementById(activeTab === 'docs' ? 'tab-quarantine' : 'tab-docs')?.focus();
    } else if (e.key === 'Home' || e.key === 'End') {
      e.preventDefault();
      const next = e.key === 'Home' ? 'docs' : 'quarantine';
      setActiveTab(next);
      document.getElementById(`tab-${next}`)?.focus();
    }
  };

  const docs = documentsData?.documents || [];
  const viewerSkips = documentsData?.viewer_skips || [];

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-bold tracking-tight" style={{ color: 'var(--text-primary)' }}>
          PDF documents
        </h1>
        <p className="text-sm mt-1" style={{ color: 'var(--text-secondary)' }}>
          See which PDFs were retrieved and assessed. An unavailable or unreadable document remains not tested, with its retrieval details available below.
        </p>
      </div>

      {/* Accessible Tablist */}
      <div
        role="tablist"
        aria-label="Document and quarantined finding views"
        className="flex flex-wrap gap-2 border-b pb-2"
        style={{ borderColor: 'var(--border-subtle)' }}
      >
        <button
          id="tab-docs"
          type="button"
          role="tab"
          aria-selected={activeTab === 'docs'}
          tabIndex={activeTab === 'docs' ? 0 : -1}
          aria-controls="panel-docs"
          onClick={() => setActiveTab('docs')}
          onKeyDown={onTabKeyDown}
          className={activeTab === 'docs' ? 'btn-primary' : 'btn-secondary'}
        >
          <FileText className="w-4 h-4" aria-hidden="true" />
          <span>Document Accessibility ({docs.length})</span>
        </button>

        <button
          id="tab-quarantine"
          type="button"
          role="tab"
          aria-selected={activeTab === 'quarantine'}
          tabIndex={activeTab === 'quarantine' ? 0 : -1}
          aria-controls="panel-quarantine"
          onClick={() => setActiveTab('quarantine')}
          onKeyDown={onTabKeyDown}
          className={activeTab === 'quarantine' ? 'btn-primary' : 'btn-secondary'}
        >
          <ShieldAlert className="w-4 h-4" aria-hidden="true" />
          <span>Quarantined Content ({quarantinedFindings.length})</span>
        </button>
      </div>

      {/* Panel A: Document Accessibility */}
      {activeTab === 'docs' && (
        <section
          id="panel-docs"
          role="tabpanel"
          aria-labelledby="tab-docs"
          className="space-y-5"
        >
          <div className="card-surface overflow-hidden">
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
                    <th scope="col" className="py-3 px-4 font-semibold">Document</th>
                    <th scope="col" className="py-3 px-4 font-semibold">Outcome</th>
                    <th scope="col" className="py-3 px-4 font-semibold">Tagged</th>
                    <th scope="col" className="py-3 px-4 font-semibold">Lang</th>
                    <th scope="col" className="py-3 px-4 font-semibold">Content / Forms</th>
                    <th scope="col" className="py-3 px-4 font-semibold">Pages</th>
                    <th scope="col" className="py-3 px-4 font-semibold">Issues</th>
                  </tr>
                </thead>
                <tbody>
                  {docs.map((doc, idx) => {
                    const docUrl = doc.document_url || doc.url || '';
                    return (
                      <tr
                        key={`${docUrl}-${idx}`}
                        className="border-b last:border-0"
                        style={{ borderColor: 'var(--border-subtle)' }}
                      >
                        <td className="py-3 px-4 max-w-md break-all">
                          <div className="font-medium" style={{ color: 'var(--text-primary)' }}>
                            {doc.title || doc.file_name || docUrl}
                          </div>
                          <div className="text-xs mt-0.5" style={{ color: 'var(--accent)' }}>
                            {docUrl}
                          </div>
                        </td>
                        <td className="py-3 px-4 align-top">
                          <StatusBadge status={doc.audit_outcome} />
                        </td>
                        <td className="py-3 px-4 align-top text-xs">
                          {doc.is_tagged === true ? 'Yes' : doc.is_tagged === false ? 'No' : '—'}
                        </td>
                        <td className="py-3 px-4 align-top text-xs">
                            {doc.lang || (doc.page_count ? 'Not declared' : 'Not assessed')}
                        </td>
                        <td className="py-3 px-4 align-top text-xs">
                          {doc.content_type || 'Text'} &bull; {doc.forms_display || '—'}
                        </td>
                        <td className="py-3 px-4 align-top text-xs">{doc.page_count ?? '—'}</td>
                        <td className="py-3 px-4 align-top text-xs max-w-xs" style={{ color: 'var(--text-secondary)' }}>
                          {(doc.issues_list || []).length ? <details><summary className="cursor-pointer min-h-8">{doc.issues_list!.length} recorded issue{doc.issues_list!.length === 1 ? '' : 's'}</summary><ul className="list-disc pl-4 space-y-2 mt-2">{doc.issues_list!.map((issue, i) => <li key={i}>{issue}</li>)}</ul></details> : 'No issues recorded'}
                          {doc.retrieval_status && <p className="mt-2">Retrieval: {doc.retrieval_status}</p>}
                        </td>
                      </tr>
                    );
                  })}
                  {!loading && docs.length === 0 && (
                    <tr>
                      <td colSpan={7} className="py-8 text-center text-sm" style={{ color: 'var(--text-muted)' }}>
                        No downloadable PDFs recorded in this scan.
                      </td>
                    </tr>
                  )}
                  {loading && <tr><td colSpan={7} className="py-8 text-center" role="status">Loading document results...</td></tr>}
                </tbody>
              </table>
            </div>
          </div>

          {viewerSkips.length > 0 && (
            <div className="card-surface p-4 space-y-3">
              <h2 className="text-base font-semibold" style={{ color: 'var(--text-primary)' }}>
                Skipped Third-Party Document Viewers (Grouped by Domain)
              </h2>
              <div className="space-y-2">
                {viewerSkips.map((grp) => {
                  const open = expandedDomain === grp.domain;
                  return (
                    <div
                      key={grp.domain}
                      className="rounded-lg border p-3"
                      style={{
                        backgroundColor: 'var(--bg-surface-2)',
                        borderColor: 'var(--border-subtle)',
                      }}
                    >
                      <button
                        type="button"
                        aria-expanded={open}
                        onClick={() => setExpandedDomain(open ? null : grp.domain)}
                        className="w-full flex items-center justify-between text-sm font-medium text-left cursor-pointer min-h-[32px]"
                      >
                        <span className="flex items-center gap-2">
                          {open ? (
                            <ChevronDown className="w-4 h-4" aria-hidden="true" />
                          ) : (
                            <ChevronRight className="w-4 h-4" aria-hidden="true" />
                          )}
                          <span>{grp.domain}</span>
                        </span>
                        <StatusBadge status="NOT_TESTED" label={`${grp.count} skipped`} />
                      </button>
                      {open && (
                        <ul className="mt-2 pl-6 space-y-1 text-xs break-all" style={{ color: 'var(--text-secondary)' }}>
                          {grp.urls.map((u) => (
                            <li key={u}>{u}</li>
                          ))}
                        </ul>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </section>
      )}

      {/* Panel B: Quarantined Content */}
      {activeTab === 'quarantine' && (
        <section
          id="panel-quarantine"
          role="tabpanel"
          aria-labelledby="tab-quarantine"
          className="card-surface overflow-hidden"
        >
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
                  <th scope="col" className="py-3 px-4 font-semibold">Criterion</th>
                  <th scope="col" className="py-3 px-4 font-semibold">Finding &amp; Selector</th>
                  <th scope="col" className="py-3 px-4 font-semibold">Quarantined URL</th>
                  <th scope="col" className="py-3 px-4 font-semibold">Flags</th>
                </tr>
              </thead>
              <tbody>
                {quarantinedFindings.map((q, idx) => (
                  <tr
                    key={`${q.root_cause_id || q.rule_id}-${idx}`}
                    className="border-b last:border-0"
                    style={{ borderColor: 'var(--border-subtle)' }}
                  >
                    <td className="py-3 px-4 font-mono text-xs">{q.wcag_criterion || 'N/A'}</td>
                    <td className="py-3 px-4">
                      <div className="font-medium">{q.display_title || q.title}</div>
                      <div className="font-mono text-xs mt-0.5" style={{ color: 'var(--text-muted)' }}>
                        {q.display_selector || q.selector}
                      </div>
                    </td>
                    <td className="py-3 px-4 text-xs break-all" style={{ color: 'var(--accent)' }}>
                      {q.url}
                    </td>
                    <td className="py-3 px-4">
                      <StatusBadge status="NEEDS_REVIEW" label={(q.flags || ['SUSPECTED_TEST_CONTENT']).join(', ')} />
                    </td>
                  </tr>
                ))}
                {quarantinedFindings.length === 0 && (
                  <tr>
                    <td colSpan={4} className="py-8 text-center text-sm" style={{ color: 'var(--text-muted)' }}>
                      No quarantined or suspected test-page findings in this scan.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
