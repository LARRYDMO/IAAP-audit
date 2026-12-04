"""Measured document structure and ARIA gaps from the supplied baseline register."""

from typing import Any

from ._common import persist_result
from .accessible_name import evaluate_with_names


def check_document_structure(page: Any, conn: Any = None,
                             page_id: int | None = None) -> list[dict[str, Any]]:
    """Inspect headings, repeated link purpose, list structure and widget relationships."""
    try:
        observed = evaluate_with_names(page, r"""() => {
          const exposed = el => !a11yHidden(el);
          const result = [];
          const add = (rule, criteria, outcome, el, title, description, extras={}) => {
            result.push({rule,criteria,outcome,selector:a11ySelector(el),
              html:el.outerHTML.slice(0,1600),title,description,...extras});
          };
          const headings = [...document.querySelectorAll(
            'h1,[role="heading"][aria-level="1"]')].filter(exposed);
          if (headings.length > 1) add('multiple-primary-headings',['1.3.1','2.4.6'],
            headings.length > 3 ? 'FAIL':'NEEDS_REVIEW',headings[0],
            'Multiple primary headings observed',
            `${headings.length} level-one headings were found; verify the document hierarchy.`,
            {heading_count:headings.length});
          const interactive = el => el.matches(
            'button,input:not([type="hidden"]),select,textarea,a[href],summary,'+
            '[role="button"],[role="link"],[role="menuitem"],'+
            '[role="menuitemcheckbox"],[role="menuitemradio"]') || el.hasAttribute('tabindex');
          for (const el of document.querySelectorAll(
            '[aria-expanded],[aria-haspopup],[aria-controls]')) {
            if (exposed(el) && !interactive(el)) add('noninteractive-aria-control',['4.1.2'],
              'FAIL',el,'ARIA interaction state on a non-focusable element',
              'The element exposes expansion or popup/control relationships but has no '+
              'native interactive semantics, interactive role or tabindex.');
          }
          const pureLink = el => {
            if (el.matches('a[href]')) return el;
            if (!el.matches('div,p,span') || el.children.length !== 1 ||
                [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) return null;
            return pureLink(el.firstElementChild);
          };
          for (const el of document.querySelectorAll('footer div,footer section,footer p,'+
              'main div,nav div,[role="contentinfo"] div')) {
            if (!exposed(el) || el.closest('ul,ol,[role="list"]') ||
                el.querySelector('ul,ol,[role="list"]') || el.children.length < 3) continue;
            if ([...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
            if ([...el.children].every(child => pureLink(child))) add('likely-missing-list',
              ['1.3.1'],'NEEDS_REVIEW',el,'Related links may need list markup',
              'Three or more sibling links have only div, p or span wrappers; verify that '+
              'their relationship is expressed with appropriate list semantics.');
          }
          const groups = new Map();
          for (const link of document.querySelectorAll('a[href]')) {
            if (!exposed(link)) continue;
            const landmark = link.closest('header,footer,main,nav,aside,[role="banner"],'+
              '[role="contentinfo"],[role="navigation"],[role="main"],[role="region"]')
              || document.body;
            const name = a11yName(link).name.toLowerCase().replace(/\s+/g,' ').trim();
            if (!name) continue;
            let byName = groups.get(landmark);
            if (!byName) { byName = new Map(); groups.set(landmark,byName); }
            const members = byName.get(name) || []; members.push(link); byName.set(name,members);
          }
          for (const byName of groups.values()) for (const [name,links] of byName) {
            const destinations = [...new Set(links.map(link => link.href))];
            if (destinations.length > 1) for (const link of links) add(
              'duplicate-link-purpose',['2.4.4'],'FAIL',link,
              'Identical link names lead to different destinations',
              `Links named "${name}" within the same landmark have different destinations.`,
              {accessible_name:name,destinations});
          }
          for (const menu of document.querySelectorAll('[role="menu"]')) {
            if (!exposed(menu)) continue;
            const children = [...menu.children].filter(exposed);
            const valid = child => child.matches('[role="menuitem"],'+
              '[role="menuitemcheckbox"],[role="menuitemradio"],[role="separator"]') ||
              (child.matches('[role="group"],[role="none"],[role="presentation"]') &&
               [...child.children].filter(exposed).every(valid));
            if (children.some(child => !valid(child))) add('aria-widget-structure',['4.1.2'],
              'NEEDS_REVIEW',menu,'Menu children need role review',
              'The menu has children without menuitem, group, separator '+
              'or presentation semantics.');
          }
          for (const panel of document.querySelectorAll('[role="tabpanel"]')) {
            if (!exposed(panel)) continue;
            const refs = (panel.getAttribute('aria-labelledby') || '').trim().split(/\s+/);
            if (!refs.some(id => document.getElementById(id)?.getAttribute('role') === 'tab'))
              add('aria-widget-structure',['4.1.2'],'NEEDS_REVIEW',panel,
                'Tab panel has no associated tab label',
                'aria-labelledby does not identify an element with role=tab.');
          }
          for (const el of document.querySelectorAll(
            'swiper-container,[class*="carousel" i],[class*="slider" i]')) {
            if (exposed(el) && el.hasAttribute('aria-label') &&
                (!el.getAttribute('aria-roledescription') ||
                 !['region','group'].includes(el.getAttribute('role'))))
              add('carousel-semantics',['1.1.1'],'NEEDS_REVIEW',el,
                'Carousel container semantics need review',
                'A carousel-like container has an aria-label but its region/group role or '+
                'carousel role description was not confirmed.');
          }
          return result;
        }""")
    except Exception as exc:
        return [persist_result(conn, page_id, rule_id="document-structure",
                               criterion="1.3.1", result="NOT_TESTED",
                               detail={"title": "Structure inspection unavailable",
                                       "reason": str(exc)})]
    results = []
    for item in observed:
        for criterion in item["criteria"]:
            results.append(persist_result(
                conn, page_id, rule_id=item["rule"], criterion=criterion,
                result=item["outcome"], selector=item["selector"], dom_snippet=item["html"],
                detail={"title": item["title"], "description": item["description"],
                        "source_criteria": item["criteria"], **{
                            key: value for key, value in item.items() if key in
                            {"heading_count", "accessible_name", "destinations"}}},
            ))
    return results
