"""Network-isolated form-validation observation and deep control inventory helpers."""

import re
from typing import Any

FORM_ROLES = "combobox,listbox,textbox,searchbox,spinbutton,slider,checkbox,radio,switch"

FORM_INVENTORY_HELPERS = r"""
const roots = [document];
for (let i=0; i<roots.length; i++) for (const el of roots[i].querySelectorAll('*'))
  if (el.shadowRoot) roots.push(el.shadowRoot);
const deep = selector => roots.flatMap(root => [...root.querySelectorAll(selector)]);
const formRoles = ['combobox','listbox','textbox','searchbox','spinbutton','slider',
  'checkbox','radio','switch'];
const nativeInputs = deep('input:not([type="hidden"]),select,textarea').filter(el =>
  !a11yHidden(el) && !(el.localName === 'input' &&
  ['submit','button','reset','image'].includes(el.type)));
const ariaControls = deep(formRoles.map(role => '[role="' + role + '"]').join(','))
  .filter(el => !a11yHidden(el) && !nativeInputs.includes(el));
const customControls = deep('form [tabindex]').filter(el => !a11yHidden(el) &&
  !nativeInputs.includes(el) && !ariaControls.includes(el) && !el.matches('button,a[href]'));
// The shared name helper normally allocates document-level keys. Shadow-root
// controls must have distinct keys too, so Chromium AX confirmation cannot copy
// one control's name onto another control with the same local DOM index.
const usedNameKeys = new Set(deep('[data-a11y-name-index]').map(el =>
  el.getAttribute('data-a11y-name-index')));
let nextShadowKey = 1000000;
for (const el of [...nativeInputs,...ariaControls]) {
  if (el.getRootNode() === document) continue;
  while (usedNameKeys.has(String(nextShadowKey))) nextShadowKey++;
  el.setAttribute('data-a11y-name-index',String(nextShadowKey));
  usedNameKeys.add(String(nextShadowKey));nextShadowKey++;
}
"""

_NETWORK_BLOCK = r"""() => {
  document.addEventListener('submit', event => event.preventDefault(), true);
  window.open = () => null;
  window.fetch = () => Promise.reject(new Error('Audit clone: network disabled'));
  navigator.sendBeacon = () => false;
  window.WebSocket = class { constructor() { throw new Error('Audit clone: sockets disabled'); } };
  window.EventSource = window.WebSocket;
  XMLHttpRequest.prototype.send = function() { throw new Error('Audit clone: network disabled'); };
  HTMLFormElement.prototype.submit = function() {};
}"""


def observe_form_errors(page: Any) -> dict[str, Any]:
    """Trigger empty validation only inside an isolated, cookieless, offline page clone.

    Original application listeners cannot be copied. Inline scripts may establish
    validation in the clone; unavailable external application code remains a review
    limitation. No clone request, including GET navigation, is allowed to leave.
    """
    context = None
    try:
        html = page.content()
        if not isinstance(html, str):
            return {"tested": False, "reason": "Browser clone is unavailable"}
        # External scripts cannot load in the offline clone. Avoid their retries.
        html = re.sub(r"<script\b[^>]*\bsrc\s*=.*?</script\s*>", "", html,
                      flags=re.IGNORECASE | re.DOTALL)
        context = page.context.browser.new_context(
            service_workers="block", offline=True, accept_downloads=False,
        )
        context.route("**/*", lambda route: route.abort())
        context.route_web_socket("**/*", lambda socket: socket.close())
        clone = context.new_page()
        clone.set_default_timeout(5000)
        clone.on("dialog", lambda dialog: dialog.dismiss())
        clone.add_init_script("(" + _NETWORK_BLOCK + ")()")
        # set_content does not run init scripts, so install the guard first.
        clone.evaluate(_NETWORK_BLOCK)
        clone.set_content(html, wait_until="domcontentloaded", timeout=5000)
        clone.evaluate(_NETWORK_BLOCK)
        observed = clone.evaluate(r"""() => {
          const invalid = [];
          document.addEventListener('invalid', e => invalid.push(e.target), true);
          const forms = [...document.forms];
          for (const form of forms) {
            for (const field of form.querySelectorAll('input,select,textarea')) {
              if (['checkbox','radio'].includes(field.type)) field.checked=false;
              else if (!['submit','button','reset','hidden'].includes(field.type)) field.value='';
            }
            try { form.requestSubmit(); } catch { /* continue to collect honest evidence */ }
          }
          window.__a11yInvalidFields = invalid;
          return {forms:forms.length,invalid:invalid.length};
        }""")
        clone.wait_for_timeout(150)
        state = clone.evaluate(r"""() => {
          const visible = el => el && getComputedStyle(el).display !== 'none' &&
            getComputedStyle(el).visibility !== 'hidden' && el.getClientRects().length > 0;
          const invalid = [...new Set([...(window.__a11yInvalidFields || []),
            ...document.querySelectorAll('[aria-invalid="true"]')])];
          const messages = [...document.querySelectorAll(
            '[role="alert"],[aria-live],.error,.field-error,[id*="error" i]')]
            .filter(el => visible(el) && el.textContent.trim());
          const details = invalid.map(field => {
            const refs = (field.getAttribute('aria-describedby') || '').split(/\s+/)
              .map(id => document.getElementById(id)).filter(visible);
            const related = refs.filter(el => el.textContent.trim());
            const hasText = related.length > 0 || messages.length > 0;
            const associated = field.getAttribute('aria-invalid') === 'true' || related.length > 0;
            const announced = [...related,...messages].some(el => el.matches(
              '[role="alert"],[aria-live="polite"],[aria-live="assertive"]') ||
              el.closest('[role="alert"],[aria-live="polite"],[aria-live="assertive"]'));
            return {field:field.id || field.name || field.localName,
              has_text:hasText,associated,announced,
              native_message:field.validationMessage || ''};
          });
          return {invalid_count:invalid.length,fields:details,
            complete:details.length > 0 && details.every(item =>
              item.has_text && item.associated && item.announced)};
        }""")
        return {"tested": True, "method": "offline_network_blocked_clone",
                "forms_tested": observed["forms"], **state,
                "limitation": "External application scripts and original event listeners "
                              "are unavailable in the isolated clone."}
    except Exception as exc:
        return {"tested": False, "reason": str(exc),
                "method": "offline_network_blocked_clone"}
    finally:
        if context is not None:
            context.close()
