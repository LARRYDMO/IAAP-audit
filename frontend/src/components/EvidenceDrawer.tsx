import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronLeft, ChevronRight, Code2, Copy, ExternalLink, ImageOff, MapPin, ScanLine, X } from 'lucide-react';
import type { ActionMeasurement, AuditFinding, ContrastRecommendation } from '../types';
import { findingLocations, locationImages, locationCloseUp } from '../findingEvidence';
import { StatusBadge } from './StatusBadge';
import { TargetCloseUp } from './TargetCloseUp';

interface EvidenceDrawerProps { finding: AuditFinding | null; onClose: () => void; onAnnounce: (msg: string) => void; }

function recordedValue(value: string | number | null | undefined, unit?: string): string {
  if (value === null || value === undefined || value === '') return 'Not recorded';
  return `${value}${unit ? ` ${unit}` : ''}`;
}

function safeColor(value?: string): string | undefined {
  return value && /^#(?:[a-f\d]{3}|[a-f\d]{6})$/i.test(value) ? value : undefined;
}

function thresholdBasisLabel(value?: string): string {
  const labels: Record<string, string> = {
    conservative_normal_text_unknown_size: 'Normal-text threshold used; font classification unavailable.',
    recorded_text_classification: 'Threshold based on the recorded text classification.',
    recorded_font_size_and_weight: 'Threshold based on the recorded font size and weight.',
    recorded_rule: 'Threshold based on the recorded rule measurement.',
  };
  return value ? labels[value] || (value.includes('_') ? 'Confirm the applicable threshold using the captured evidence.' : value) : '';
}

function evidenceViewLabel(kind: string | undefined, index: number): string {
  const labels: Record<string, string> = {
    viewport_highlight_screenshot: 'Page context',
    viewport_screenshot: 'Unmarked page context',
    element_screenshot: 'Element close-up',
    screenshot_crop: 'Target crop',
    full_page_screenshot: 'Full page',
  };
  return kind && labels[kind] ? labels[kind] : `Evidence image ${index + 1}`;
}

function MeasurementTable({ measurements }: { measurements: ActionMeasurement[] }) {
  return <div className="measurement-scroll" tabIndex={0} role="region" aria-label="Recorded and proposed measurements"><table className="measurement-table"><thead><tr><th scope="col">Measurement</th><th scope="col">Recorded</th><th scope="col">WCAG requirement</th><th scope="col">Proposed change</th></tr></thead><tbody>{measurements.map((measurement, index) => <tr key={`${measurement.label}-${index}`}><th scope="row">{measurement.label}{measurement.provenance && <small>{measurement.provenance}</small>}</th><td>{recordedValue(measurement.current, measurement.unit)}</td><td>{recordedValue(measurement.required, measurement.unit)}</td><td>{recordedValue(measurement.recommended, measurement.unit)}</td></tr>)}</tbody></table></div>;
}

function ContrastPreview({ contrast }: { contrast: ContrastRecommendation }) {
  const currentFg = safeColor(contrast.foreground), currentBg = safeColor(contrast.background);
  const proposedFg = safeColor(contrast.recommended_foreground), proposedBg = safeColor(contrast.recommended_background);
  const showRatio = (ratio: number | string | null | undefined) => {
    if (ratio === undefined || ratio === null || ratio === '') return 'Ratio not recorded';
    const value = Number(ratio);
    return Number.isFinite(value) ? `${(Math.floor(value * 1000) / 1000).toFixed(3)}:1` : 'Ratio not recorded';
  };
  return <div className="contrast-comparison" role="group" aria-label="Recorded and proposed colours">
    <div className="contrast-sample"><div className={`contrast-preview ${currentFg && currentBg ? '' : 'preview-unavailable'}`} style={currentFg && currentBg ? { color: currentFg, backgroundColor: currentBg } : undefined} aria-hidden="true">{currentFg && currentBg ? 'Aa' : 'Colour preview unavailable'}</div><div><span className="eyebrow">Recorded colours</span><strong>{showRatio(contrast.observed_ratio)}</strong><p>Text <code>{contrast.foreground || 'not recorded'}</code><br />Background <code>{contrast.background || 'not recorded'}</code></p></div></div>
    <div className="contrast-sample proposed"><div className={`contrast-preview ${proposedFg && proposedBg ? '' : 'preview-unavailable'}`} style={proposedFg && proposedBg ? { color: proposedFg, backgroundColor: proposedBg } : undefined} aria-hidden="true">{proposedFg && proposedBg ? 'Aa' : 'Colour preview unavailable'}</div><div><span className="eyebrow">Proposed colours</span><strong>{showRatio(contrast.recommended_ratio)}</strong><p>Text <code>{contrast.recommended_foreground || 'not proposed'}</code><br />Background <code>{contrast.recommended_background || 'not proposed'}</code></p></div></div>
    {contrast.threshold_basis && <p className="contrast-threshold">{thresholdBasisLabel(contrast.threshold_basis)}</p>}
  </div>;
}

export function EvidenceDrawer({ finding, onClose, onAnnounce }: EvidenceDrawerProps) {
  const closeBtnRef = useRef<HTMLButtonElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const [copied, setCopied] = useState(false);
  const [locationIndex, setLocationIndex] = useState(0);
  const [imageIndex, setImageIndex] = useState(0);
  const [failedImage, setFailedImage] = useState('');
  const [announcement, setAnnouncement] = useState('');
  useEffect(() => {
    if (!finding) return;
    const previousFocus = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const workspace = document.querySelector('.app-shell');
    const wasInert = workspace?.hasAttribute('inert');
    workspace?.setAttribute('inert', '');
    setCopied(false); setLocationIndex(0); setImageIndex(0); setFailedImage(''); setAnnouncement('');
    closeBtnRef.current?.focus();
    const listener = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { event.preventDefault(); onClose(); }
      if (event.key !== 'Tab' || !dialogRef.current) return;
      const items = [...dialogRef.current.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), input, select, textarea, summary, [tabindex="0"]')].filter((el) => el.getClientRects().length > 0);
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1];
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', listener);
    return () => {
      document.body.style.overflow = previousOverflow;
      if (!wasInert) workspace?.removeAttribute('inert');
      document.removeEventListener('keydown', listener);
      previousFocus?.focus();
    };
  }, [finding, onClose]);
  if (!finding) return null;
  const guide = finding.action_guide;
  const locations = findingLocations(finding);
  const location = locations[Math.min(locationIndex, locations.length - 1)] || {};
  const images = locationImages(location);
  const selectedImage = images[Math.min(imageIndex, images.length - 1)];
  const closeUp = locationCloseUp(location);
  const requirement = guide?.requirement || finding.wcag_requirement || finding.expected_result || finding.expected_behavior || finding.expected_condition;
  const primaryObservation = finding.actual_result || finding.actual_behavior || finding.observed_condition || finding.barrier_summary || finding.description;
  const barrier = guide ? location.observation : locationIndex === 0 ? primaryObservation : undefined;
  const guidance = guide || locations.length !== 1 ? undefined : finding.recommended_fix || finding.recommendation || finding.fix?.general;
  const repairSteps = location.repair_steps ?? (locationIndex === 0 ? guide?.repair_steps : undefined) ?? [];
  const code = guide ? location.source_change ?? (locationIndex === 0 ? guide.source_change : undefined) : locations.length === 1 ? finding.after_code || finding.fix_snippet || finding.fix?.code_example : undefined;
  const html = guide ? location.source_html : locations.length === 1 ? finding.before_code || finding.dom_snippet || finding.html_snippet || finding.code_snippet || finding.evidence?.find((ev) => ev.dom_snippet)?.dom_snippet : undefined;
  const rawSteps = finding.repro_steps ?? finding.reproduction_steps;
  const recordedSteps = Array.isArray(rawSteps) ? rawSteps : typeof rawSteps === 'string' ? rawSteps.split(/\r?\n/).map((s) => s.replace(/^\d+\.\s*/, '').trim()).filter(Boolean) : [];
  const steps = guide ? location.verification_steps ?? (locationIndex === 0 ? guide.verification_steps : undefined) ?? [] : locations.length === 1 ? recordedSteps : [];
  const measurements = location.measurements ?? (locationIndex === 0 ? guide?.measurements : undefined) ?? [];
  const contrast = location.contrast ?? (locationIndex === 0 ? guide?.contrast : undefined);
  const limitations = [...new Set([...(location.limitations || []), ...(guide?.limitations || [])])];
  const announce = (message: string) => { setAnnouncement(message); onAnnounce(message); };
  const selectLocation = (index: number) => { setLocationIndex(index); setImageIndex(0); setFailedImage(''); setCopied(false); announce(`Showing recorded location ${index + 1} of ${locations.length}`); };
  const copyFix = async () => {
    try { await navigator.clipboard.writeText([repairSteps.length ? repairSteps.map((step, index) => `${index + 1}. ${step}`).join('\n') : guidance, code].filter(Boolean).join('\n\n')); setCopied(true); announce('Fix guidance copied'); }
    catch { setCopied(false); announce('Unable to copy the fix. Select and copy the text instead.'); }
  };
  return createPortal(<div className="evidence-overlay" onClick={(event) => { if (event.currentTarget === event.target) onClose(); }}>
    <div ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby="finding-title" className="evidence-dialog">
      <div role="status" aria-live="polite" aria-atomic="true" className="sr-only">{announcement}</div>
      <header className="evidence-dialog-header"><div><span className="eyebrow">Finding details · {finding.public_id || finding.root_cause_id || finding.rule_id}</span><div className="finding-row-meta"><StatusBadge status={finding.priority} /><StatusBadge status={finding.outcome} /><span>WCAG {finding.wcag_criterion || finding.sc?.join(', ')} {finding.wcag_level && `· ${finding.wcag_level}`}</span></div><h2 id="finding-title">{finding.display_title || finding.title}</h2></div><button ref={closeBtnRef} type="button" className="btn-secondary icon-button" onClick={onClose} aria-label="Close finding details"><X size={20} aria-hidden="true" /></button></header>
      <div className="evidence-dialog-body">
        <div className="evidence-primary">
          <section aria-labelledby="location-heading" className="evidence-location-section"><div className="section-heading"><div><span className="eyebrow">01 · Locate the barrier</span><h3 id="location-heading">Where it is missing</h3></div><span className="muted-label">{locations.length ? `Location ${locationIndex + 1} of ${locations.length}` : 'No recorded location'}</span></div>
            {locations.length > 1 && <div className="location-navigation"><button type="button" className="btn-secondary icon-button" disabled={locationIndex === 0} aria-label="Previous recorded location" onClick={() => selectLocation(locationIndex - 1)}><ChevronLeft size={18} aria-hidden="true" /></button><label className="sr-only" htmlFor="finding-location-select">Choose recorded location</label><select id="finding-location-select" className="input-control" value={locationIndex} onChange={(event) => selectLocation(Number(event.target.value))}>{locations.map((item, index) => <option key={index} value={index}>{index + 1}. {item.selector || 'Selector not recorded'} · {item.url || 'URL not recorded'}</option>)}</select><button type="button" className="btn-secondary icon-button" disabled={locationIndex === locations.length - 1} aria-label="Next recorded location" onClick={() => selectLocation(locationIndex + 1)}><ChevronRight size={18} aria-hidden="true" /></button></div>}
            <div className="exact-location"><MapPin size={17} aria-hidden="true" /><div><span>Recorded page</span><strong>{location.url || 'Page URL not recorded'}</strong><span>Affected element</span><code>{location.selector || 'Exact element selector not recorded'}</code></div></div>
            {closeUp && closeUp.url !== selectedImage?.url && <TargetCloseUp image={closeUp} selector={location.selector} />}
            <figure className="evidence-figure">{selectedImage && failedImage !== selectedImage.url ? <><div className="evidence-image-frame"><img src={selectedImage.url} alt={`Captured evidence at ${location.selector || 'the recorded location'}`} onError={() => setFailedImage(selectedImage.url)} /></div><figcaption><span><ScanLine size={15} aria-hidden="true" />{selectedImage.caption || (selectedImage.kind === 'viewport_highlight' ? 'The affected element is highlighted in its captured page context.' : 'Captured evidence for this recorded location.')}</span><a href={selectedImage.url} target="_blank" rel="noreferrer">Open full image <ExternalLink size={13} aria-hidden="true" /></a></figcaption></> : <div className="evidence-unavailable"><ImageOff size={28} aria-hidden="true" /><strong>{selectedImage ? 'Saved screenshot could not be loaded' : 'Screenshot unavailable'}</strong><p>{location.unavailable_reason || (selectedImage ? 'The evidence file was not available at its recorded path. Re-capture this target before relying on visual evidence.' : 'No screenshot was stored for this target. The recorded observation and selector remain available below.')}</p></div>}</figure>
            {images.length > 1 && <div className="evidence-image-choices" role="group" aria-label="Captured evidence views">{images.map((image, index) => <button type="button" key={`${image.url}-${index}`} className="btn-secondary" aria-pressed={imageIndex === index} onClick={() => { setImageIndex(index); setFailedImage(''); }}>{image.view_label || evidenceViewLabel(image.kind, index)}</button>)}</div>}
            {(location.viewport || location.bounds) && <dl className="capture-metadata">{location.viewport && <div><dt>Capture viewport</dt><dd>{location.viewport.width} × {location.viewport.height} CSS px</dd></div>}{location.bounds && <div><dt>Element bounds · {location.coordinate_space ? location.coordinate_space.replaceAll('_', ' ') : 'coordinate space not recorded'}</dt><dd>x {location.bounds.x}, y {location.bounds.y} · {location.bounds.width} × {location.bounds.height} CSS px</dd></div>}{location.scroll && <div><dt>Recorded scroll origin</dt><dd>x {location.scroll.x ?? 'unknown'}, y {location.scroll.y ?? 'unknown'} CSS px</dd></div>}{location.device_pixel_ratio !== undefined && <div><dt>Device pixel ratio</dt><dd>{location.device_pixel_ratio}</dd></div>}</dl>}
          </section>
          <section className="finding-section" aria-labelledby="barrier-heading"><span className="eyebrow">02 · Understand the evidence</span><h3 id="barrier-heading">What was observed</h3><p>{barrier || 'The finding contains no written observation. Inspect the source evidence before choosing a repair.'}</p>{finding.outcome === 'NEEDS_REVIEW' && <p className="review-callout"><strong>Review required.</strong> Confirm the barrier and applicable exceptions before implementing a fix.</p>}{measurements.length > 0 && <MeasurementTable measurements={measurements} />}{contrast && <ContrastPreview contrast={contrast} />}{contrast && <p className="evidence-footnote">Colour samples are illustrative. Use the recorded values and re-test the rendered element in its actual background and states.</p>}</section>
          <details className="technical-details"><summary>Captured HTML &amp; technical reference</summary><dl className="detail-list"><div><dt>Rule</dt><dd>{finding.rule_id}</dd></div><div><dt>Finding lifecycle</dt><dd>{finding.finding_status || 'Not recorded'}</dd></div></dl>{html ? <pre role="region" tabIndex={0} aria-label="Captured HTML" className="source-block"><code>{html}</code></pre> : <p className="mt-3">No HTML snippet was stored.</p>}</details>
        </div>
        <div className="evidence-actions">
          <section className="requirement-card" aria-labelledby="requirement-heading"><span className="eyebrow">The standard</span><h3 id="requirement-heading">What WCAG requires</h3>{finding.wcag_title && <strong>{finding.wcag_criterion} · {finding.wcag_title}</strong>}<p>{requirement || 'A specific requirement summary was not stored with this finding. Confirm the applicable requirement using the recorded criterion and evidence.'}</p><a className="text-link" href={finding.wcag_understanding_url?.startsWith('https://www.w3.org/') ? finding.wcag_understanding_url : 'https://www.w3.org/TR/WCAG22/'} target="_blank" rel="noreferrer">Read WCAG guidance <ExternalLink size={13} aria-hidden="true" /></a></section>
          <section className="finding-section" aria-labelledby="fix-heading"><div className="repair-heading"><div><span className="eyebrow">03 · Make the source change</span><h3 id="fix-heading">How to fix it</h3></div>{(repairSteps.length > 0 || guidance || code) && <button type="button" className="btn-secondary icon-button" onClick={() => void copyFix()} aria-label={copied ? 'Fix copied' : 'Copy fix guidance'}>{copied ? <Check size={16} aria-hidden="true" /> : <Copy size={16} aria-hidden="true" />}</button>}</div>{repairSteps.length > 0 ? <ol className="action-steps">{repairSteps.map((step, index) => <li key={index}>{step}</li>)}</ol> : <p>{guidance || 'No specific repair was supported by the saved evidence. Review the requirement and the affected element to define the source change.'}</p>}{code && <div className="source-change"><div><Code2 size={15} aria-hidden="true" /> Suggested source change <span>Not applied</span></div><pre role="region" tabIndex={0} aria-label="Suggested source change"><code>{code}</code></pre></div>}<p className="evidence-footnote">Proposed repair · not applied or verified. Implement it in the website source, then repeat the check.</p></section>
          <section className="finding-section" aria-labelledby="verify-heading"><span className="eyebrow">04 · Verify the result</span><h3 id="verify-heading">Reproduce &amp; verify</h3>{steps.length > 0 ? <ol className="action-steps">{steps.map((step, index) => <li key={index}>{step}</li>)}</ol> : <p>Open the recorded page and locate this element. Test it against the requirement, apply the source change, and repeat the same check.</p>}<p className="evidence-footnote">Run a fresh scan after the change and complete any relevant keyboard, visual or assistive technology checks.</p></section>
          {limitations.length ? <aside className="evidence-limitations"><strong>Evidence limits</strong><ul>{limitations.map((limitation, index) => <li key={index}>{limitation}</li>)}</ul></aside> : null}
        </div>
      </div>
    </div>
  </div>, document.body);
}
