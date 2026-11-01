"""Deterministic WCAG 2.2 checks for Accessible Authentication, Dragging, and Redundant Entry."""

from __future__ import annotations

import sqlite3
from typing import Any

from ._common import persist_result
from .rules import ACCESSIBLE_AUTHENTICATION, DRAGGING_MOVEMENTS, REDUNDANT_ENTRY

AUTH_INPUT_SELECTORS = [
    'input[type="password"]',
    'input[autocomplete*="password"]',
    'input[autocomplete="username"]',
    'input[autocomplete*="webauthn"]',
]

DRAGGABLE_SELECTORS = [
    '[draggable="true"]',
    '[role="slider"]',
    'input[type="range"]',
    ".draggable",
    '[class*="drag"]',
]

REDUNDANT_ENTRY_SELECTORS = [
    "form",
    '[role="form"]',
    ".step",
    ".wizard",
    '[class*="multistep"]',
]


def check_accessible_authentication(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Check that credential fields do not block copy-paste (WCAG 2.2 3.3.8)."""
    payload = page.evaluate(
        """() => {
          const authInputs = [
            ...document.querySelectorAll(
              'input[type="password"], input[autocomplete*="password"], ' +
              'input[autocomplete="username"]'
            )
          ];

          if (authInputs.length === 0) {
            return {applicable: false, blockedCount: 0, selectors: []};
          }
          const blocked = [];
          for (const input of authInputs) {
            const attr = (input.getAttribute("onpaste") || "").toLowerCase();
            const blocks = attr.includes("return false") || attr.includes("preventdefault");
            if (blocks) {
              const sel = input.id ? `#${CSS.escape(input.id)}` : 'input[type="password"]';
              blocked.push(sel);
            }
          }
          return {applicable: true, blockedCount: blocked.length, selectors: blocked};
        }"""
    )
    if not payload["applicable"]:
        return [
            persist_result(
                conn,
                page_id,
                rule_id=ACCESSIBLE_AUTHENTICATION,
                criterion="3.3.8",
                result="NOT_APPLICABLE",
                detail={
                    "title": "No authentication inputs found on this page.",
                    "proof": "no login or authentication inputs found",
                    "selectors_checked": AUTH_INPUT_SELECTORS,
                },
            )
        ]
    if payload["blockedCount"] > 0:
        selector = payload["selectors"][0]
        return [
            persist_result(
                conn,
                page_id,
                rule_id=ACCESSIBLE_AUTHENTICATION,
                criterion="3.3.8",
                result="FAIL",
                selector=selector,
                detail={
                    "title": "Authentication inputs block credential pasting",
                    "description": (
                        "Password or credential input prevents copy-paste or autofill, "
                        "violating WCAG 2.2 3.3.8 Accessible Authentication (Minimum)."
                    ),
                    "recommendation": (
                        "Remove onpaste prevention handlers and allow users to paste "
                        "passwords or use password managers."
                    ),
                },
            )
        ]
    return [
        persist_result(
            conn,
            page_id,
            rule_id=ACCESSIBLE_AUTHENTICATION,
            criterion="3.3.8",
            result="PASS",
            detail={
                "title": "Authentication inputs permit pasting credentials",
                "description": (
                    "Credential inputs do not block paste operations or password managers."
                ),
            },
        )
    ]


def check_dragging_movements(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Check that dragging interactions provide single-pointer alternatives (WCAG 2.2 2.5.7)."""
    payload = page.evaluate(
        """() => {
          const draggable = [
            ...document.querySelectorAll(
              '[draggable="true"], [role="slider"], input[type="range"], .draggable'
            )
          ];
          if (draggable.length === 0) {
            return {applicable: false, items: []};
          }
          const items = [];
          for (const el of draggable) {
            const tag = el.tagName.toLowerCase();
            const role = el.getAttribute("role") || "";
            const parent = el.parentElement || el;
            const buttons = [
              ...parent.querySelectorAll('button, [role="button"], input[type="file"]')
            ];
            const hasButtonAlternative = buttons.length > 0;
            const sel = el.id ? `#${CSS.escape(el.id)}` : tag;
            items.push({
              selector: sel,
              role: role,
              tag: tag,
              hasAlternative: hasButtonAlternative
            });
          }
          return {applicable: true, items: items};
        }"""
    )
    if not payload["applicable"]:
        return [
            persist_result(
                conn,
                page_id,
                rule_id=DRAGGING_MOVEMENTS,
                criterion="2.5.7",
                result="NOT_APPLICABLE",
                detail={
                    "title": "No draggable components found on this page.",
                    "proof": "no draggable elements found",
                    "selectors_checked": DRAGGABLE_SELECTORS,
                },
            )
        ]
    results = []
    undecided = [it for it in payload["items"] if not it["hasAlternative"]]
    if not undecided:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=DRAGGING_MOVEMENTS,
                criterion="2.5.7",
                result="PASS",
                detail={
                    "title": "Draggable components provide single-pointer alternatives",
                    "description": (
                        "Single-pointer controls were detected alongside draggable elements."
                    ),
                },
            )
        )
    else:
        for it in undecided[:5]:
            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=DRAGGING_MOVEMENTS,
                    criterion="2.5.7",
                    result="INCONCLUSIVE",
                    selector=it["selector"],
                    detail={
                        "title": "Draggable component requires review for pointer alternative",
                        "description": (
                            f"Element '{it['selector']}' supports dragging; verify that "
                            "single-pointer mechanisms (e.g., buttons) are available."
                        ),
                        "recommendation": (
                            "Provide buttons or single-click options to perform the action."
                        ),
                    },
                )
            )
    return results


def check_redundant_entry(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Check that repeated user input fields provide autocomplete or reuse (WCAG 2.2 3.3.7)."""
    payload = page.evaluate(
        """() => {
          const forms = [...document.querySelectorAll("form")];
          if (forms.length === 0) {
            return {applicable: false, suspects: []};
          }
          const suspects = [];
          for (const form of forms) {
            const inputs = [
              ...form.querySelectorAll(
                'input:not([type="hidden"]):not([type="submit"]):not([type="button"])'
              )
            ];
            const names = inputs.map(i => (i.name || i.id || "").toLowerCase());
            const repeatPairs = [
              ['email', 'confirm_email'],
              ['email', 'email_confirm'],
              ['billing', 'shipping'],
            ];
            for (const [a, b] of repeatPairs) {
              const hasA = names.some(n => n.includes(a));
              const hasB = names.some(n => n.includes(b));
              if (hasA && hasB) {
                const hasSameAs = [
                  ...form.querySelectorAll('input[type="checkbox"], label')
                ].some(
                  el => (
                    el.innerText || el.getAttribute("aria-label") || el.name || ""
                  ).toLowerCase().includes("same as")
                );
                const hasAutocomplete = inputs.some(i => Boolean(i.getAttribute("autocomplete")));
                if (!hasSameAs && !hasAutocomplete) {
                  suspects.push({
                    formSelector: form.id ? `#${CSS.escape(form.id)}` : 'form',
                    pair: `${a} / ${b}`
                  });
                  break;
                }
              }
            }
          }
          return {applicable: true, suspects: suspects};
        }"""
    )
    if not payload["applicable"]:
        return [
            persist_result(
                conn,
                page_id,
                rule_id=REDUNDANT_ENTRY,
                criterion="3.3.7",
                result="NOT_APPLICABLE",
                detail={
                    "title": "No forms found on this page.",
                    "proof": "no multi-step forms found",
                    "selectors_checked": REDUNDANT_ENTRY_SELECTORS,
                },
            )
        ]
    if payload["suspects"]:
        results = []
        for s in payload["suspects"][:3]:
            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=REDUNDANT_ENTRY,
                    criterion="3.3.7",
                    result="INCONCLUSIVE",
                    selector=s["formSelector"],
                    detail={
                        "title": f"Potential redundant entry detected ({s['pair']})",
                        "description": (
                            f"Form '{s['formSelector']}' contains fields requesting similar "
                            f"information ({s['pair']}) without a 'same as' option or autocomplete."
                        ),
                        "recommendation": (
                            "Ensure previously entered info is auto-populated or has autocomplete."
                        ),
                    },
                )
            )
        return results
    return [
        persist_result(
            conn,
            page_id,
            rule_id=REDUNDANT_ENTRY,
            criterion="3.3.7",
            result="PASS",
            detail={
                "title": "No unassisted redundant entry detected",
                "description": (
                    "Forms do not duplicate required fields without autofill or selection."
                ),
            },
        )
    ]
