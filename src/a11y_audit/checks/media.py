"""One observed media inventory for all media criteria; unknown audio stays unknown."""

from typing import Any

from .visual import VISUAL_HELPERS_JS

# Install before navigation. Events/calls are evidence of early playback, not proof
# that a media file contains an audio track or that its contents are accessible.
MEDIA_PLAYBACK_INIT_SCRIPT = r"""(() => {
  const started = new WeakMap();
  const record = el => {
    if (performance.now() <= 2000 && !started.has(el)) started.set(el, performance.now());
  };
  const original = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function(...args) {
    record(this); return original.apply(this, args);
  };
  document.addEventListener('play', event => record(event.target), true);
  window.__a11yEarlyMediaPlayback = started;
})();"""

MEDIA_INVENTORY_SCRIPT = r"""() => {
  const all = [];
  const visit = root => {
    for (const el of root.querySelectorAll('*')) {
      all.push(el); if (el.shadowRoot) visit(el.shadowRoot);
    }
  };
  visit(document);
  const visible = el => !isVisuallyHidden(el);
  const selector = el => {
    if (el.id && document.querySelectorAll('#' + CSS.escape(el.id)).length === 1)
      return '#' + CSS.escape(el.id);
    const path = [];
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
      const tag = n.localName;
      const siblings = n.parentElement
        ? [...n.parentElement.children].filter(x => x.localName === tag) : [n];
      path.unshift(tag + (siblings.length > 1 ? ':nth-of-type(' +
        (siblings.indexOf(n) + 1) + ')' : ''));
    }
    return path.join(' > ');
  };
  const items = all.filter(el => el.matches('video,audio')).map(el => {
    const parent = el.parentElement;
    const scope = el.closest('section,article,figure,[role="region"]') ||
      (parent && !parent.matches('body,html,main') ? parent : null);
    const controls = scope ? [...scope.querySelectorAll(
      'button,[role="button"],a[href],input[type="button"],[tabindex]')]: [];
    const controlName = control => [
      (control.getAttribute('aria-labelledby') || '').split(/\s+/).map(id =>
        control.getRootNode().getElementById(id)?.textContent || '').join(' '),
      control.getAttribute('aria-label'), control.textContent,
      control.getAttribute('title'), control.value
    ].filter(Boolean).join(' ');
    const customPause = controls.some(control => visible(control) && control.tabIndex >= 0
      && !control.matches(':disabled') && /\b(pause|stop|play)\b/i.test(controlName(control)));
    const globalPauseRe = new RegExp(
      '(\\b(pause|stop|play)\\b.*\\b(video|videos|background|motion|animation|media|all)\\b|' +
      '\\b(reduce|toggle)\\s+motion\\b)', 'i'
    );
    const globalPause = [...document.querySelectorAll(
      'button,[role="button"],input[type="button"]'
    )].some(control => visible(control) && control.tabIndex >= 0
      && !control.matches(':disabled') && globalPauseRe.test(controlName(control)));
    let audio = null, audioEvidence = 'audio track metadata unavailable';
    if (el.localName === 'audio') { audio = true; audioEvidence = 'audio element'; }
    else if (typeof el.mozHasAudio === 'boolean' && el.readyState >= 1) {
      audio = el.mozHasAudio; audioEvidence = 'mozHasAudio';
    } else if (el.audioTracks && el.readyState >= 1) {
      audio = el.audioTracks.length > 0; audioEvidence = 'audioTracks inventory';
    } else if (Number(el.webkitAudioDecodedByteCount) > 0) {
      audio = true; audioEvidence = 'decoded audio bytes';
    } else if (!el.currentSrc && !el.getAttribute('src') &&
        !el.querySelector('source[src]') && !el.srcObject) {
      audio = false; audioEvidence = 'no media source attached';
    }
    const muted = el.muted || el.hasAttribute('muted') || el.volume === 0;
    const early = window.__a11yEarlyMediaPlayback;
    const observedEarly = early instanceof WeakMap && early.has(el);
    const style = getComputedStyle(el);
    const nativeControls = el.controls && visible(el);
    return {kind: el.localName, selector: selector(el), html: el.outerHTML.slice(0,1200),
      has_audio_track: audio, audio_track_evidence: audioEvidence, muted,
      autoplay: el.autoplay || el.hasAttribute('autoplay') || observedEarly,
      autoplay_evidence: observedEarly ? 'play within first 2 seconds' :
        (el.hasAttribute('autoplay') ? 'autoplay attribute' : null),
      loop: el.loop || el.hasAttribute('loop'),
      duration: Number.isFinite(el.duration) ? el.duration : null,
      has_captions_track: [...el.querySelectorAll('track')].some(t =>
        ['captions','subtitles'].includes((t.getAttribute('kind') || '').toLowerCase())),
      native_controls: nativeControls, custom_pause_control: customPause,
      global_pause_control: globalPause,
      has_pause_control: nativeControls || customPause,
      is_decorative_background: el.localName === 'video' && muted && !el.controls
        && style.objectFit === 'cover', visible: visible(el)};
  });
  const embeds = all.filter(el => el.matches(
    'iframe[src*="youtube" i],iframe[src*="vimeo" i],iframe[src*="twitch" i],'+
    'embed[type*="video" i],embed[type*="audio" i],object[type*="video" i]'))
    .map(el => ({kind:'embedded',selector:selector(el),html:el.outerHTML.slice(0,1200),
      has_audio_track:null,audio_track_evidence:'third-party player not inspected'}));
  const animations = all.filter(el => {
    const s=getComputedStyle(el), r=el.getBoundingClientRect();
    return visible(el) && s.animationName !== 'none' &&
      s.animationIterationCount.split(',').some(v => v.trim() === 'infinite') &&
      r.width*r.height > innerWidth*innerHeight*.1;
  }).map(el => ({selector:selector(el),html:el.outerHTML.slice(0,1200)}));
  const live = all.some(el => el.matches('[data-livestream],[class*="livestream" i],'+
    '[class*="live-stream" i],[aria-label*="live stream" i]'));
  const refresh = document.querySelector('meta[http-equiv="refresh" i]');
  const match = refresh && (refresh.content || '').match(/^\s*(\d+)/);
  return {inventory_version:1,items:[...items,...embeds],animations,hasLiveStream:live,
    hasRefresh:!!refresh,refreshSec:match ? Number(match[1]):null,
    hasMarquee:all.some(el => el.matches('marquee,blink'))};
}"""


def media_inventory(page: Any) -> dict[str, Any]:
    """Read the same item records once for caption, alternatives, sound and motion rules."""
    payload = page.evaluate(MEDIA_INVENTORY_SCRIPT.replace(
        "() => {", "() => {\n" + VISUAL_HELPERS_JS, 1,
    ))
    if not isinstance(payload, dict):
        raise ValueError("Media inventory did not return an object")
    return payload
