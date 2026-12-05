import { useEffect, useRef, useState } from 'react';
import { Check, Copy, ExternalLink, X, ZoomIn, ZoomOut } from 'lucide-react';
import type { AuditFinding } from '../types';
import { StatusBadge } from './StatusBadge';

interface EvidenceDrawerProps {
  finding: AuditFinding | null;
  onClose: () => void;
  onAnnounce: (msg: string) => void;
}

export function EvidenceDrawer({ finding, onClose, onAnnounce }: EvidenceDrawerProps) {
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const prevFocusRef = useRef<HTMLElement | null>(null);
  const [zoomed, setZoomed] = useState(false);
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [showAllOccurrences, setShowAllOccurrences] = useState(false);

  useEffect(() => {
    if (!finding) return;
    prevFocusRef.current = document.activeElement as HTMLElement | null;
    setZoomed(false);
    setShowAllOccurrences(false);
    const id = requestAnimationFrame(() => closeBtnRef.current?.focus());

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
        return;
      }
      if (e.key === 'Tab' && dialogRef.current) {
        const focusables = dialogRef.current.querySelectorAll<HTMLElement>(
          'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
        );
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };

    document.addEventListener('keydown', onKeyDown);
    return () => {
      cancelAnimationFrame(id);
      document.removeEventListener('keydown', onKeyDown);
      prevFocusRef.current?.focus();
    };
  }, [finding, onClose]);

  if (!finding) return null;

  const htmlSnippet =
    finding.before_code ||
    finding.dom_snippet ||
    finding.html_snippet ||
    finding.code_snippet ||
    finding.evidence?.find((ev) => ev.dom_snippet)?.dom_snippet ||
    '<-- No DOM snippet captured -->';
  const fixSnippet =
    finding.after_code ||
    finding.fix_snippet ||
    finding.fix?.code_example ||
    finding.recommended_fix ||
    finding.recommendation ||
    finding.fix?.general ||
    'Apply semantic ARIA / WCAG 2.2 remediation matching criterion.';

  const barrierText = finding.barrier_summary || finding.description || '';
  const expectedText =
    finding.expected_result || finding.expected_behavior || finding.expected_condition || '';
  const actualText =
    finding.actual_result || finding.actual_behavior || finding.observed_condition || '';
  const rawRepro = finding.repro_steps ?? finding.reproduction_steps;
  const reproSteps = Array.isArray(rawRepro)
    ? rawRepro
    : typeof rawRepro === 'string'
      ? rawRepro
          .split(/\r?\n/)
          .map((s) => s.replace(/^\d+\.\s*/, '').trim())
          .filter(Boolean)
      : [];

  const occurrences =
    Array.isArray(finding.occurrences) && finding.occurrences.length > 0
      ? finding.occurrences.map((occ) => ({
          url: occ.url || occ.page_url || finding.url,
          selector: occ.display_selector || occ.selector || finding.display_selector || finding.selector,
        }))
      : (Array.isArray(finding.affected_urls_list)
          ? finding.affected_urls_list
          : [finding.url]
        ).map((u) => ({
          url: u,
          selector: finding.display_selector || finding.selector,
        }));
  const visibleOccurrences = showAllOccurrences ? occurrences : occurrences.slice(0, 5);

  const copyText = async (key: string, text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      onAnnounce(`${label} copied to clipboard`);
      setTimeout(() => setCopiedKey(null), 1800);
    } catch {
      onAnnounce('Unable to copy to clipboard');
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end"
      style={{ backgroundColor: 'rgba(2, 6, 23, 0.72)' }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="evidence-drawer-title"
        className="w-full max-w-2xl h-full overflow-y-auto p-6 space-y-5 shadow-2xl border-l"
        style={{
          backgroundColor: 'var(--bg-surface)',
          borderColor: 'var(--border-subtle)',
          color: 'var(--text-primary)',
        }}
      >
        <div className="flex items-start justify-between gap-4 border-b pb-4" style={{ borderColor: 'var(--border-subtle)' }}>
          <div className="space-y-1.5 min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge status={finding.priority || 'P3'} label={finding.priority || 'P3'} />
              <StatusBadge status={finding.outcome} />
              <span className="font-mono text-xs" style={{ color: 'var(--text-muted)' }}>
                {finding.root_cause_id || finding.rule_id} &bull; WCAG {finding.wcag_criterion}
              </span>
            </div>
            <h2 id="evidence-drawer-title" className="text-lg font-bold leading-snug">
              {finding.display_title || finding.title}
            </h2>
            <p className="font-mono text-xs break-all" style={{ color: 'var(--text-secondary)' }}>
              Selector: {finding.display_selector || finding.selector}
            </p>
          </div>
          <button
            ref={closeBtnRef}
            type="button"
            onClick={onClose}
            aria-label="Close evidence drawer"
            className="btn-secondary shrink-0"
          >
            <X className="w-4 h-4" aria-hidden="true" />
            <span>Close</span>
          </button>
        </div>

        <section aria-labelledby="drawer-screenshot-heading" className="space-y-2">
          <div className="flex items-center justify-between">
            <h3 id="drawer-screenshot-heading" className="text-sm font-semibold">
              Captured Element Evidence
            </h3>
            {finding.screenshot_url && (
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setZoomed((z) => !z)}
                  className="btn-secondary text-xs"
                >
                  {zoomed ? (
                    <>
                      <ZoomOut className="w-3.5 h-3.5" aria-hidden="true" /> Fit View
                    </>
                  ) : (
                    <>
                      <ZoomIn className="w-3.5 h-3.5" aria-hidden="true" /> Zoom 1.5x
                    </>
                  )}
                </button>
                <a
                  href={finding.screenshot_url}
                  target="_blank"
                  rel="noreferrer"
                  className="btn-secondary text-xs"
                >
                  <ExternalLink className="w-3.5 h-3.5" aria-hidden="true" /> Full Image
                </a>
              </div>
            )}
          </div>

          {finding.screenshot_url ? (
            <div
              className="rounded-lg border p-3 overflow-auto max-h-72 flex items-center justify-center"
              style={{
                backgroundColor: 'var(--bg-surface-2)',
                borderColor: 'var(--border-subtle)',
              }}
            >
              <img
                src={finding.screenshot_url}
                alt={`Captured screenshot crop for ${finding.display_title || finding.title}`}
                className="rounded transition-transform origin-top-left"
                style={{
                  transform: zoomed ? 'scale(1.5)' : 'scale(1)',
                  maxHeight: zoomed ? 'none' : '14rem',
                  maxWidth: zoomed ? 'none' : '100%',
                }}
              />
            </div>
          ) : (
            <div
              className="rounded-lg border p-3 text-xs"
              style={{
                backgroundColor: 'var(--bg-surface-2)',
                borderColor: 'var(--border-subtle)',
                color: 'var(--text-secondary)',
              }}
            >
              No raster crop saved for this rule; inspect captured DOM snippet below.
            </div>
          )}
        </section>

        <section aria-labelledby="drawer-barrier-heading" className="space-y-3">
          <h3 id="drawer-barrier-heading" className="text-sm font-semibold">
            Accessibility Impact &amp; Reproduction
          </h3>
          {barrierText && (
            <p className="text-sm" style={{ color: 'var(--text-secondary)' }}>
              {barrierText}
            </p>
          )}
          {(expectedText || actualText) && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
              <div className="p-3 rounded-lg border" style={{ backgroundColor: 'var(--bg-surface-2)', borderColor: 'var(--border-subtle)' }}>
                <strong className="block mb-1" style={{ color: 'var(--pass-text)' }}>
                  Expected Accessible Behavior
                </strong>
                <p style={{ color: 'var(--text-secondary)' }}>{expectedText || 'N/A'}</p>
              </div>
              <div className="p-3 rounded-lg border" style={{ backgroundColor: 'var(--bg-surface-2)', borderColor: 'var(--border-subtle)' }}>
                <strong className="block mb-1" style={{ color: 'var(--fail-text)' }}>
                  Observed Behavior
                </strong>
                <p style={{ color: 'var(--text-secondary)' }}>{actualText || 'N/A'}</p>
              </div>
            </div>
          )}
          {reproSteps.length > 0 && (
            <ol className="list-decimal pl-5 text-xs space-y-1" style={{ color: 'var(--text-secondary)' }}>
              {reproSteps.map((step, i) => (
                <li key={i}>{step}</li>
              ))}
            </ol>
          )}
        </section>

        <section aria-labelledby="drawer-code-heading" className="space-y-3">
          <h3 id="drawer-code-heading" className="text-sm font-semibold">
            Observed HTML vs Recommended Fix
          </h3>
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium" style={{ color: 'var(--text-muted)' }}>
                Observed HTML Snippet
              </span>
              <button
                type="button"
                onClick={() => copyText('html', htmlSnippet, 'Observed HTML')}
                className="btn-secondary text-xs"
              >
                {copiedKey === 'html' ? <Check className="w-3.5 h-3.5" aria-hidden="true" /> : <Copy className="w-3.5 h-3.5" aria-hidden="true" />}
                <span>{copiedKey === 'html' ? 'Copied' : 'Copy HTML'}</span>
              </button>
            </div>
            <pre
              tabIndex={0}
              aria-label="Observed HTML snippet"
              className="p-3 rounded-lg text-xs overflow-x-auto border font-mono"
              style={{
                backgroundColor: 'var(--bg-surface-2)',
                borderColor: 'var(--border-subtle)',
                color: 'var(--text-primary)',
              }}
            >
              <code>{htmlSnippet}</code>
            </pre>
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium" style={{ color: 'var(--pass-text)' }}>
                Recommended Remediation
              </span>
              <button
                type="button"
                onClick={() => copyText('fix', fixSnippet, 'Suggested fix snippet')}
                className="btn-primary text-xs"
              >
                {copiedKey === 'fix' ? <Check className="w-3.5 h-3.5" aria-hidden="true" /> : <Copy className="w-3.5 h-3.5" aria-hidden="true" />}
                <span>{copiedKey === 'fix' ? 'Copied Fix' : 'Copy Fix Snippet'}</span>
              </button>
            </div>
            <pre
              tabIndex={0}
              aria-label="Recommended remediation snippet"
              className="p-3 rounded-lg text-xs overflow-x-auto border font-mono whitespace-pre-wrap"
              style={{
                backgroundColor: 'var(--bg-surface-2)',
                borderColor: 'var(--pass-border)',
                color: 'var(--text-primary)',
              }}
            >
              <code>{fixSnippet}</code>
            </pre>
          </div>
        </section>

        <section aria-labelledby="drawer-occ-heading" className="space-y-2 pb-4">
          <div className="flex items-center justify-between">
            <h3 id="drawer-occ-heading" className="text-sm font-semibold">
              Affected Pages &amp; Occurrences ({occurrences.length})
            </h3>
            {occurrences.length > 5 && (
              <button
                type="button"
                onClick={() => setShowAllOccurrences((v) => !v)}
                className="btn-secondary text-xs"
              >
                {showAllOccurrences ? 'Show Fewer' : `Show All ${occurrences.length}`}
              </button>
            )}
          </div>
          <ul className="space-y-1.5 text-xs">
            {visibleOccurrences.map((occ, idx) => (
              <li
                key={`${occ.url}-${idx}`}
                className="p-2 rounded border"
                style={{
                  backgroundColor: 'var(--bg-surface-2)',
                  borderColor: 'var(--border-subtle)',
                }}
              >
                <div className="font-medium break-all" style={{ color: 'var(--accent)' }}>
                  {occ.url}
                </div>
                <div className="font-mono break-all mt-0.5" style={{ color: 'var(--text-muted)' }}>
                  {occ.selector}
                </div>
              </li>
            ))}
          </ul>
        </section>
      </div>
    </div>
  );
}
