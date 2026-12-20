import type { ActionLocation, AuditFinding } from './types';

/** Use an authoritative guide even when no qualified location was retained. */
export function findingLocations(finding: AuditFinding): ActionLocation[] {
  if (finding.action_guide) return finding.action_guide.locations || [];
  const occurrences = finding.occurrences?.length ? finding.occurrences.map((item) => ({ url: item.url || item.page_url || finding.url, selector: item.display_selector || item.selector || finding.display_selector || finding.selector })) : (finding.affected_urls_list?.length ? finding.affected_urls_list : [finding.url]).map((url) => ({ url, selector: finding.display_selector || finding.selector }));
  return occurrences.map((item, index) => ({ ...item, screenshot_url: index === 0 ? finding.screenshot_url : undefined, unavailable_reason: index > 0 ? 'No screenshot was stored for this recorded location.' : undefined }));
}

/** Keep card thumbnails and the initially selected drawer view on the same evidence. */
export function locationImages(location?: ActionLocation): NonNullable<ActionLocation['images']> {
  if (location?.images?.length) return [...location.images].sort((a, b) => Number(b.kind === 'viewport_highlight_screenshot') - Number(a.kind === 'viewport_highlight_screenshot'));
  return location?.screenshot_url ? [{ url: location.screenshot_url, kind: location.screenshot_kind, caption: 'Stored screenshot of the affected element.' }] : [];
}

/** A distinct own-target crop; ancestor captures remain context views. */
export function locationCloseUp(location?: ActionLocation): NonNullable<ActionLocation['images']>[number] | undefined {
  const images = locationImages(location);
  for (const kind of ['focused_state_screenshot', 'element_screenshot', 'screenshot_crop']) {
    const image = images.find((item) => item.kind === kind
      && item.view_label !== 'Ancestor context'
      && item.capture?.evidence_scope !== 'ancestor_context'
      && item.capture?.capture?.evidence_scope !== 'ancestor_context');
    if (image) return image;
  }
  return undefined;
}
