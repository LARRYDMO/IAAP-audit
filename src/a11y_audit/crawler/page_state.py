"""Observed HTTP/render readiness; an error shell never establishes a clean audit."""

from __future__ import annotations

import re
from typing import Any

_ERROR_TEXT = re.compile(r"^(?:[45]\d\d\s*[-–:]|page not found\b|an? unexpected error\b|"
                         r"unexpected error\b|internal server error\b)", re.I)


def page_content_signals(page: Any) -> dict[str, Any]:
    """Bounded authored-content signals for scope matching, including skipped templates."""
    try:
        value = page.evaluate("""() => {
          const main=document.querySelector('main,[role=main]') || document.body;
          const elements=[...(main?.querySelectorAll('h1,h2,h3,h4,a[href]') || [])]
            .filter(el=>!el.closest('header,footer,nav'));
          const signals=elements.slice(0,2000).flatMap(el=>[
            {kind:'content_text',value:(el.innerText || '').trim().slice(0,500)},
            {kind:'link_destination',value:el.getAttribute('href') || ''}]);
          signals.push({kind:'main_text',value:(main?.innerText || '').slice(0,4000)});
          return {title:document.title,content_signals:signals.filter(x=>x.value),
            signals_truncated:elements.length>2000};
        }""")
        if isinstance(value, dict) and isinstance(value.get('content_signals'), list):
            return value
    except Exception:
        pass
    return {'title': '', 'content_signals': [], 'inspection_error': True}


def rendered_snapshot(page: Any) -> dict[str, Any]:
    """Read bounded structural readiness facts from the live document."""
    try:
        value = page.evaluate("""() => {
          const main = document.querySelector('main,[role=main]');
          const text = (document.body?.innerText || '').trim();
          const mainText = (main?.innerText || '').trim();
          const shell = document.querySelector('#root,#__next,#app,[data-reactroot]');
          return {body_length:text.length, main_text_length:mainText.length,
            main_present:!!main, text_start:(mainText || text).slice(0,240),
            title:document.title, shell_present:!!shell,
            loading:!!document.querySelector('[aria-busy=true]') ||
              /^(loading|please wait|initializing)[. …!]*$/i.test(mainText || text)};
        }""")
        if isinstance(value, dict) and type(value.get("body_length")) is int:
            return value
    except Exception:
        pass
    return {"body_length": None, "main_text_length": None, "inspection_error": True}


def classify_page_state(metadata: dict[str, Any], minimum_text: int = 200) -> dict[str, Any]:
    """Return OK/PARTIAL/FAILED from measured facts, preserving unknown facts."""
    result = dict(metadata)
    status = metadata.get("http_status")
    text_length = metadata.get("main_text_length") if metadata.get(
        "main_present"
    ) else metadata.get("body_length")
    if type(status) is int and status >= 400:
        state, reason = "FAILED", f"HTTP {status}; page content could not be evaluated"
    elif metadata.get("inspection_error") or type(text_length) is not int:
        state, reason = "PARTIAL", "Rendered content readiness could not be inspected"
    elif _ERROR_TEXT.search(str(metadata.get("text_start") or "")):
        state, reason = "PARTIAL", "Rendered content matches an error-page pattern"
    elif metadata.get("loading"):
        state, reason = "PARTIAL", "Loading shell persists after navigation settled"
    elif text_length < minimum_text:
        state, reason = "PARTIAL", (
            f"Rendered main/body text has {text_length} characters; threshold {minimum_text}"
        )
    else:
        state, reason = "OK", "HTTP and rendered content readiness checks completed"
    result.update(page_state=state, state_reason=reason)
    return result
