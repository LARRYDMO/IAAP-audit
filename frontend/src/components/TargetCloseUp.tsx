import { useState } from 'react';
import { ExternalLink, ImageOff } from 'lucide-react';
import type { ActionLocation } from '../types';

type EvidenceImage = NonNullable<ActionLocation['images']>[number];

/** Show this location's stored close-up alongside its page context. */
export function TargetCloseUp({ image, selector }: { image: EvidenceImage; selector?: string }) {
  const [failedUrl, setFailedUrl] = useState('');
  const label = image.view_label || (
    image.kind === 'focused_state_screenshot' ? 'Recorded focus state' : 'Target close-up'
  );
  return (
    <figure className="evidence-close-up">
      <div className="close-up-heading">
        <strong>{label}</strong>
        <a href={image.url} target="_blank" rel="noreferrer">
          Open original <ExternalLink size={13} aria-hidden="true" />
        </a>
      </div>
      {failedUrl === image.url ? (
        <div className="close-up-unavailable">
          <ImageOff size={20} aria-hidden="true" />
          <p>This target's close-up could not be loaded. Use the recorded source and
            re-capture this target before relying on visual evidence.</p>
        </div>
      ) : (
        <div
          className="close-up-image-frame"
          role="region"
          aria-label="Recorded target close-up image; scroll to inspect the original pixels"
          tabIndex={0}
        >
          <img
            src={image.url}
            alt={`Close-up of recorded target ${selector || '(selector not recorded)'}`}
            onError={() => setFailedUrl(image.url)}
          />
        </div>
      )}
      <figcaption>
        {image.caption || 'Stored capture of this recorded target. Use the source and measurements below to assess the requirement.'}
      </figcaption>
    </figure>
  );
}
