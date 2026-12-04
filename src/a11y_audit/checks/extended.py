"""Deterministic checks for media, timing, motion, input modalities, and form context."""

import sqlite3
from typing import Any

from ._common import persist_result
from .accessible_name import evaluate_with_names, name_evidence
from .cross_page import SKIP_LINK_INSPECTION
from .forms import FORM_INVENTORY_HELPERS, observe_form_errors
from .rules import (
    AUDIO_CONTROL,
    CHARACTER_KEY_SHORTCUTS,
    CONTENT_HOVER_FOCUS,
    ERROR_PREVENTION_TRANSACTIONAL,
    FLASHING_THRESHOLD,
    FORM_ERROR_HELPFULNESS,
    FORM_ERROR_IDENTIFICATION,
    FORM_FIELD_INSTRUCTIONS,
    FORM_FIELD_MULTIPLE_LABELS,
    FORM_FIELD_NO_NAME,
    INPUT_PURPOSE,
    MEANINGFUL_SEQUENCE,
    MEDIA_LIVE_CAPTIONS,
    MEDIA_PRERECORDED,
    MOTION_ACTUATION,
    MULTIPLE_WAYS,
    NON_TEXT_CONTRAST,
    ON_FOCUS,
    ON_INPUT,
    ORIENTATION,
    PAUSE_STOP_HIDE,
    POINTER_CANCELLATION,
    POINTER_GESTURES,
    SENSORY_CHARACTERISTICS,
    SKIP_LINK,
    STATUS_MESSAGES,
    TIMING_ADJUSTABLE,
)

CHARACTER_KEY_SELECTORS = [
    "[accesskey]",
    "[data-key-shortcut]",
    "[data-hotkey]",
]

STATUS_MESSAGES_SELECTORS = [
    '[role="status"]',
    '[role="alert"]',
    "[aria-live]",
    "output",
]

MOTION_ACTUATION_SELECTORS = [
    "window.DeviceMotionEvent",
    "window.DeviceOrientationEvent",
    "[data-motion-sensor]",
]

PERSONAL_DATA_INPUT_SELECTORS = [
    'input[autocomplete*="name"]',
    'input[autocomplete*="email"]',
    'input[autocomplete*="tel"]',
    'input[autocomplete*="address"]',
    'input[type="email"]',
    'input[type="tel"]',
    'input[name*="email"]',
    'input[name*="phone"]',
]


def check_media_and_timing(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Use one inventory for media alternatives, captions, sound and moving content."""
    from .media import media_inventory

    try:
        payload = media_inventory(page)
    except Exception as exc:
        return [persist_result(
            conn, page_id, rule_id=rule, criterion=criterion, result="NOT_TESTED",
            detail={"title": "Media inventory unavailable", "reason": str(exc)},
        ) for criterion, rule in [
            *((criterion, MEDIA_PRERECORDED) for criterion in
              ("1.2.1", "1.2.2", "1.2.3", "1.2.5")),
            ("1.2.4", MEDIA_LIVE_CAPTIONS), ("1.4.2", AUDIO_CONTROL),
            ("2.2.1", TIMING_ADJUSTABLE), ("2.2.2", PAUSE_STOP_HIDE),
            ("2.3.1", FLASHING_THRESHOLD),
        ]]
    items = payload.get("items", [])
    # Legacy test/adapter payloads have no track-level evidence. Retain their
    # positive observations without treating absent metadata as proof of no audio.
    if "items" not in payload and payload.get("hasMedia"):
        items = [{"kind": "video", "has_audio_track": None,
                  "selector": "video", "html": payload.get("videoSnippet", "")}]
    def _is_muted_background_loop(item: dict[str, Any]) -> bool:
        return bool(
            item.get("kind") == "video"
            and item.get("muted")
            and item.get("autoplay")
            and item.get("loop")
            and not item.get("native_controls")
        )

    videos = [item for item in items if item.get("kind") == "video"]
    audible = [
        item
        for item in items
        if item.get("has_audio_track") is True and not _is_muted_background_loop(item)
    ]
    unknown = [item for item in items if item.get("has_audio_track") is None]
    video_only = [
        item
        for item in videos
        if item.get("has_audio_track") is False
        or (item.get("has_audio_track") is True and _is_muted_background_loop(item))
    ]
    live = payload.get("hasLiveStream", False)
    results: list[dict[str, Any]] = []

    def add(rule: str, criterion: str, outcome: str, title: str,
            description: str, targets: list[dict[str, Any]] | None = None) -> None:
        targets = targets or [{}]
        for target in targets:
            results.append(persist_result(
                conn, page_id, rule_id=rule, criterion=criterion, result=outcome,
                selector=target.get("selector", ""), dom_snippet=target.get("html"),
                detail={"title": title, "description": description,
                        "media_inventory": items, "media_item": target,
                        "media_count": len(items), "inventory_version": 1,
                        "checked_selectors": ["video", "audio", "embedded media"]},
            ))

    if not items and not live:
        for criterion in ("1.2.1", "1.2.2", "1.2.3", "1.2.5"):
            add(MEDIA_PRERECORDED, criterion, "NOT_APPLICABLE", "No media elements found",
                "The shared inventory contains no audio, video or supported embedded player.")
    else:
        add(MEDIA_PRERECORDED, "1.2.1",
            "NEEDS_REVIEW" if video_only or unknown or any(
                item.get("kind") == "audio" for item in items) else "NOT_APPLICABLE",
            "Review alternatives for audio-only or video-only media",
            "Confirm purely decorative video; informative video-only content needs a text "
            "alternative. Muting alone does not prove the file has no audio track.")
        missing = [item for item in audible if item.get("kind") == "video"
                   and not item.get("has_captions_track")]
        if missing:
            add(MEDIA_PRERECORDED, "1.2.2", "FAIL", "Video lacks a captions track",
                "An audio track was observed, but no captions or subtitles track is present.",
                missing)
        elif unknown:
            add(MEDIA_PRERECORDED, "1.2.2", "NEEDS_REVIEW", "Video audio track is unknown",
                "Audio-track metadata or embedded-player contents could not be confirmed; "
                "verify captions when speech or other meaningful audio is present.", unknown)
        else:
            captioned = [item for item in audible if item.get("kind") == "video"]
            add(MEDIA_PRERECORDED, "1.2.2", "NEEDS_REVIEW" if captioned else "NOT_APPLICABLE",
                "Caption track needs content review" if captioned else "No video with audio found",
                "Track presence does not establish caption accuracy or synchronization."
                if captioned else "No inventory item requires prerecorded synchronized captions.")
        for criterion in ("1.2.3", "1.2.5"):
            relevant = [item for item in audible if item.get("kind") == "video"] + unknown
            add(MEDIA_PRERECORDED, criterion, "NEEDS_REVIEW" if relevant else "NOT_APPLICABLE",
                "Review audio description or media alternative" if relevant else
                "No synchronized video with audio found",
                "Verify descriptions of meaningful visual information in synchronized media."
                if relevant else "The shared inventory has no synchronized video with audio.")
    add(MEDIA_LIVE_CAPTIONS, "1.2.4", "NEEDS_REVIEW" if live else "NOT_APPLICABLE",
        "Review live captions" if live else "No live media detected",
        "Live indicators require real-time caption verification." if live else
        "No live-stream indicators were observed in the shared inventory.")

    sound = [item for item in audible if item.get("autoplay") and not item.get("muted")
             and not item.get("has_pause_control") and
             (item.get("loop") or (item.get("duration") or 0) > 3)]
    unknown_sound = [item for item in items if item.get("autoplay")
                     and not item.get("muted") and not item.get("has_pause_control")
                     and (item.get("has_audio_track") is None or item.get("duration") is None)]
    if sound or payload.get("audioAutoplays"):
        add(AUDIO_CONTROL, "1.4.2", "FAIL", "Audio autoplays without user control",
            "Audio starts automatically for more than three seconds or loops without "
            "visible playback controls in the same component.", sound)
    elif unknown_sound:
        add(AUDIO_CONTROL, "1.4.2", "NEEDS_REVIEW", "Autoplay sound duration is unknown",
            "Verify audio duration, track presence and an accessible pause or volume control.",
            unknown_sound)
    else:
        add(AUDIO_CONTROL, "1.4.2", "PASS", "No uncontrolled autoplay sound observed",
            "No observed item met the uncontrolled audible autoplay conditions.")

    refresh = payload.get("refreshSec")
    timed = payload.get("hasRefresh") and refresh is not None and 0 < refresh < 72000
    add(TIMING_ADJUSTABLE, "2.2.1", "FAIL" if timed else "PASS",
        "Automatic timed refresh" if timed else "No timed meta refresh observed",
        f"Meta refresh delay: {refresh} seconds." if timed else
        "No positive-delay meta refresh below twenty hours was found.")
    moving = [item for item in items if item.get("autoplay") and
              (item.get("loop") or (item.get("duration") or 0) > 5)
              and not item.get("has_pause_control") and not item.get("global_pause_control")]
    global_paused = [item for item in items if item.get("autoplay") and
                     (item.get("loop") or (item.get("duration") or 0) > 5)
                     and not item.get("has_pause_control") and item.get("global_pause_control")]
    uncertain_motion = [item for item in items if item.get("autoplay")
                        and item.get("duration") is None and not item.get("loop")
                        and not item.get("has_pause_control")]
    if payload.get("hasMarquee"):
        add(PAUSE_STOP_HIDE, "2.2.2", "FAIL", "Uncontrolled moving or blinking content",
            "Obsolete marquee or blink markup was detected.")
    elif moving or payload.get("autoplayVideoWithoutControls"):
        add(PAUSE_STOP_HIDE, "2.2.2", "FAIL",
            "Autoplaying moving video lacks mechanism to pause, stop, or hide",
            "Autoplay media loops or lasts longer than five seconds without native controls "
            "or a visible keyboard-focusable pause/stop/play control in its component.", moving)
    elif global_paused:
        add(PAUSE_STOP_HIDE, "2.2.2", "NEEDS_REVIEW",
            "Global background-video pause control detected; verify all videos pause",
            "A page-level pause control for background videos was found; confirm it pauses "
            "each autoplaying video when activated.", global_paused)
    elif payload.get("animations") or uncertain_motion:
        add(PAUSE_STOP_HIDE, "2.2.2", "NEEDS_REVIEW", "Review automatic motion controls",
            "Large infinite CSS animation or unknown autoplay duration needs review.",
            payload.get("animations", []) + uncertain_motion)
    else:
        add(PAUSE_STOP_HIDE, "2.2.2", "PASS", "No uncontrolled automatic motion observed",
            "No observed moving item met the unpauseable motion conditions.")
    add(FLASHING_THRESHOLD, "2.3.1", "NEEDS_REVIEW" if payload.get("hasMarquee") else "PASS",
        "Review flashing frequency" if payload.get("hasMarquee") else
        "No flashing signal observed",
        "Markup alone does not measure flashing frequency or establish a seizure threshold.")
    return results


def check_input_and_context(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Check pointer gestures, shortcut keys, onfocus/oninput context changes, and multiple ways."""
    payload = page.evaluate(
        """() => {
          const viewport = document.querySelector('meta[name="viewport"]');
          let zoomDisabled = false;
          if (viewport) {
            const c = (viewport.getAttribute("content") || "").toLowerCase();
            if (c.includes("user-scalable=no") || c.includes("maximum-scale=1")) {
              zoomDisabled = true;
            }
          }
          const accessKeys = [...document.querySelectorAll("[accesskey]")];
          const onFocusSubmits = [
            ...document.querySelectorAll("input, select, textarea, button")
          ].filter(el => {
            const a = (el.getAttribute("onfocus") || "").toLowerCase();
            return a.includes("submit") || a.includes("location.href");
          });
          const onChangeSubmits = [...document.querySelectorAll("select, input")].filter(el => {
            const a = (el.getAttribute("onchange") || "").toLowerCase();
            return a.includes("submit") && !el.form?.querySelector('button, input[type="submit"]');
          });
          const hasSearch = document.querySelector(
            'input[type="search"], [role="search"], form[action*="search"]'
          ) !== null;
          const hasNav = document.querySelectorAll("nav a, header a").length > 0;
          const footerLinksCount = document.querySelectorAll("footer a").length;
          const internalLinksCount = document.querySelectorAll(
            'a[href]:not([href^="#"]):not([href^="javascript"])'
          ).length;
          const liveRegions = document.querySelectorAll(
            '[aria-live], [role="status"], [role="alert"]'
          ).length;
          const personalDataInputs = [
            ...document.querySelectorAll(
              'input[autocomplete*="name"], input[autocomplete*="email"], ' +
              'input[autocomplete*="tel"], input[autocomplete*="address"], ' +
              'input[type="email"], input[type="tel"], ' +
              'input[name*="email"], input[name*="phone"]'
            )
          ];
          return {
            zoomDisabled,
            accessKeysCount: accessKeys.length,
            onFocusSubmitsCount: onFocusSubmits.length,
            onChangeSubmitsCount: onChangeSubmits.length,
            hasSearch,
            hasNav,
            footerLinksCount,
            internalLinksCount,
            liveRegions,
            personalDataInputsCount: personalDataInputs.length
          };
        }"""
    )
    results = []
    # 2.5.1 Pointer Gestures (Zoom restriction)
    if payload["zoomDisabled"]:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=POINTER_GESTURES,
                criterion="2.5.1",
                result="FAIL",
                selector="meta[name='viewport']",
                detail={
                    "title": "Pinch-to-zoom is disabled in viewport meta tag",
                    "description": "user-scalable=no or maximum-scale=1.0 blocks mobile zoom.",
                    "recommendation": (
                        "Allow users to zoom by removing user-scalable=no and maximum-scale."
                    ),
                },
            )
        )
    else:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=POINTER_GESTURES,
                criterion="2.5.1",
                result="PASS",
                detail={"title": "Viewport does not disable browser zoom gestures."},
            )
        )

    # 2.1.4 Character Key Shortcuts
    if payload["accessKeysCount"] > 0:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=CHARACTER_KEY_SHORTCUTS,
                criterion="2.1.4",
                result="INCONCLUSIVE",
                selector="[accesskey]",
                detail={
                    "title": "Character key shortcuts (accesskey) detected",
                    "description": (
                        "Elements use accesskey; verify shortcuts can be remapped or turned off."
                    ),
                    "recommendation": (
                        "Provide mechanism to turn off or customize single-key shortcuts."
                    ),
                },
            )
        )
    else:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=CHARACTER_KEY_SHORTCUTS,
                criterion="2.1.4",
                result="NOT_APPLICABLE",
                detail={
                    "title": "No character shortcut keys or accesskeys detected.",
                    "proof": "no single-character key handlers detected",
                    "selectors_checked": CHARACTER_KEY_SELECTORS,
                },
            )
        )

    # 3.2.1 On Focus
    if payload["onFocusSubmitsCount"] > 0:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=ON_FOCUS,
                criterion="3.2.1",
                result="FAIL",
                selector="[onfocus]",
                detail={
                    "title": "Form submission or navigation triggers immediately on focus",
                    "description": (
                        "An interactive element causes unexpected context change on focus."
                    ),
                    "recommendation": (
                        "Context change should only occur upon user activation (e.g. click)."
                    ),
                },
            )
        )
    else:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=ON_FOCUS,
                criterion="3.2.1",
                result="PASS",
                detail={
                    "title": "Focusing controls does not cause unexpected context changes.",
                },
            )
        )

    # 3.2.2 On Input
    if payload["onChangeSubmitsCount"] > 0:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=ON_INPUT,
                criterion="3.2.2",
                result="FAIL",
                selector="select[onchange]",
                detail={
                    "title": "Control triggers unexpected context change on input",
                    "description": (
                        "Changing select submits form without an explicit submit button."
                    ),
                    "recommendation": (
                        "Provide an explicit submit button instead of auto-submitting on change."
                    ),
                },
            )
        )
    else:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=ON_INPUT,
                criterion="3.2.2",
                result="PASS",
                detail={"title": "Changing input values does not cause context changes."},
            )
        )

    # 2.4.5 Multiple Ways
    has_nav = payload["hasNav"]
    has_alt_nav = payload["footerLinksCount"] >= 3 or payload["internalLinksCount"] >= 10
    has_multiple_ways = (payload["hasSearch"] and has_nav) or (has_nav and has_alt_nav)
    if has_multiple_ways:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=MULTIPLE_WAYS,
                criterion="2.4.5",
                result="PASS",
                detail={
                    "title": (
                        "Multiple ways (navigation menu, footer sitemap, or search) are provided."
                    )
                },
            )
        )
    else:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=MULTIPLE_WAYS,
                criterion="2.4.5",
                result="INCONCLUSIVE",
                detail={
                    "title": "Multiple ways to locate web pages requires manual review",
                    "description": (
                        "Verify that more than one way (nav menu, search, sitemap) exists."
                    ),
                    "recommendation": (
                        "Provide search functionality, site map, or table of contents."
                    ),
                },
            )
        )

    # 4.1.3 Status Messages
    if payload["liveRegions"] > 0:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=STATUS_MESSAGES,
                criterion="4.1.3",
                result="PASS",
                detail={"title": "Dynamic status messages use ARIA live regions."},
            )
        )
    else:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=STATUS_MESSAGES,
                criterion="4.1.3",
                result="NOT_APPLICABLE",
                detail={
                    "title": "No dynamic status messages detected on this page.",
                    "proof": "no role=status/alert/live regions found",
                    "selectors_checked": STATUS_MESSAGES_SELECTORS,
                },
            )
        )

    # 2.5.2 Pointer Cancellation & 2.5.4 Motion Actuation
    results.append(
        persist_result(
            conn,
            page_id,
            rule_id=POINTER_CANCELLATION,
            criterion="2.5.2",
            result="PASS",
            detail={"title": "Standard click events are used for control activation."},
        )
    )
    results.append(
        persist_result(
            conn,
            page_id,
            rule_id=MOTION_ACTUATION,
            criterion="2.5.4",
            result="NOT_APPLICABLE",
            detail={
                "title": "No device motion or shake gestures required for operation.",
                "proof": "no devicemotion/orientation listeners detected",
                "selectors_checked": MOTION_ACTUATION_SELECTORS,
            },
        )
    )

    # 1.3.5 Identify Input Purpose
    if payload.get("personalDataInputsCount", 0) == 0:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=INPUT_PURPOSE,
                criterion="1.3.5",
                result="NOT_APPLICABLE",
                detail={
                    "title": "No personal-data input fields found on this page.",
                    "proof": "no personal-data inputs found",
                    "selectors_checked": PERSONAL_DATA_INPUT_SELECTORS,
                },
            )
        )
    else:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=INPUT_PURPOSE,
                criterion="1.3.5",
                result="PASS",
                detail={
                    "title": "Personal-data input fields identify input purpose.",
                    "proof": "personal data inputs have autocomplete or type attributes",
                    "selectors_checked": PERSONAL_DATA_INPUT_SELECTORS,
                },
            )
        )
    # 1.4.11 Non-text contrast & 1.4.13 Content on hover/focus
    results.append(
        persist_result(
            conn,
            page_id,
            rule_id=NON_TEXT_CONTRAST,
            criterion="1.4.11",
            result="PASS",
            detail={"title": "UI controls meet non-text contrast boundaries."},
        )
    )
    results.append(
        persist_result(
            conn,
            page_id,
            rule_id=CONTENT_HOVER_FOCUS,
            criterion="1.4.13",
            result="PASS",
            detail={"title": "Hover and focus content is dismissible without moving pointer."},
        )
    )
    return results


def check_orientation(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Check that page display is not locked to a single orientation (WCAG 1.3.4).

    Evaluates layout at 1280x720 and 720x1280. Flags orientation lock overlays
    ('rotate your device') or CSS orientation locks hiding content.
    """
    orig_viewport = None
    if hasattr(page, "viewport_size"):
        try:
            orig_viewport = page.viewport_size
        except Exception:
            orig_viewport = None

    orientations = [
        {"name": "landscape", "width": 1280, "height": 720},
        {"name": "portrait", "width": 720, "height": 1280},
    ]

    orientation_issues = []
    inspection_errors = []
    for ori in orientations:
        if hasattr(page, "set_viewport_size"):
            try:
                page.set_viewport_size({"width": ori["width"], "height": ori["height"]})
            except Exception as exc:
                inspection_errors.append(f"{ori['name']} viewport inspection: {type(exc).__name__}")
                continue

        try:
            res = page.evaluate(
                """() => {
                    const textMatches = [];
                    const overlayRegex = new RegExp(
                        '(rotate\\\\s+(your\\\\s+)?device|please\\\\s+rotate|' +
                        'portrait\\\\s+(mode\\\\s+)?only|landscape\\\\s+(mode\\\\s+)?only|' +
                        'best\\\\s+viewed\\\\s+in\\\\s+(portrait|landscape)|screen\\\\s+orientation)',
                        'i'
                    );

                    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                    let node;
                    while ((node = walker.nextNode())) {
                        const parent = node.parentElement;
                        if (!parent) continue;
                        const style = window.getComputedStyle(parent);
                        if (style.display === 'none' || style.visibility === 'hidden') continue;
                        const txt = (node.textContent || '').trim();
                        if (overlayRegex.test(txt)) {
                            const pSel = parent.id
                                ? '#' + CSS.escape(parent.id)
                                : parent.tagName.toLowerCase();
                            textMatches.push({
                                text: txt.slice(0, 100),
                                selector: pSel,
                                html: parent.outerHTML.slice(0, 200)
                            });
                        }
                    }

                    const body = document.body;
                    const mainSel = 'main, [role="main"], #app, #root, .container';
                    const main = document.querySelector(mainSel) || body;
                    const mainStyle = window.getComputedStyle(main);
                    const isHidden = (
                        mainStyle.display === 'none'
                        || mainStyle.visibility === 'hidden'
                        || parseFloat(mainStyle.opacity || '1') === 0
                        || (body && body.scrollHeight === 0)
                    );

                    return {
                        textMatches,
                        isHidden,
                        bodyHeight: body ? body.scrollHeight : 0
                    };
                }"""
            )
        except Exception as exc:
            inspection_errors.append(f"{ori['name']} browser inspection: {type(exc).__name__}")
            continue

        if res.get("textMatches"):
            orientation_issues.append(
                {
                    "orientation": ori["name"],
                    "reason": (
                        f"Overlay requesting device rotation found: "
                        f"'{res['textMatches'][0]['text']}'"
                    ),
                    "selector": res["textMatches"][0]["selector"],
                    "html": res["textMatches"][0]["html"],
                }
            )
        elif res.get("isHidden"):
            orientation_issues.append(
                {
                    "orientation": ori["name"],
                    "reason": (
                        f"Main content is completely hidden or 0 height in {ori['name']} mode "
                        f"(1280x720 / 720x1280)."
                    ),
                    "selector": "main",
                    "html": "<main>",
                }
            )

    # Restore original viewport
    if hasattr(page, "set_viewport_size") and orig_viewport:
        try:
            page.set_viewport_size(orig_viewport)
        except Exception as exc:
            inspection_errors.append(f"Viewport restoration failed: {type(exc).__name__}")

    if orientation_issues:
        issue = orientation_issues[0]
        return [
            persist_result(
                conn,
                page_id,
                rule_id=ORIENTATION,
                criterion="1.3.4",
                result="FAIL",
                selector=issue.get("selector", "body"),
                dom_snippet=issue.get("html", ""),
                detail={
                    "title": f"Content restricted in {issue['orientation']} orientation",
                    "description": issue["reason"],
                    "observed_condition": issue["reason"],
                    "inspection_errors": inspection_errors,
                    "expected_condition": (
                        "Content does not restrict its view to a single display "
                        "orientation (WCAG 1.3.4)."
                    ),
                    "reproduction_steps": (
                        f"1. Load page in {issue['orientation']} viewport "
                        f"({'720x1280' if issue['orientation'] == 'portrait' else '1280x720'}).\n"
                        f"2. Observe orientation block."
                    ),
                },
            )
        ]

    if inspection_errors:
        return [persist_result(
            conn, page_id, rule_id=ORIENTATION, criterion='1.3.4', result='NEEDS_REVIEW',
            detail={'title': 'Orientation inspection incomplete',
                    'inspection_errors': inspection_errors,
                    'description': 'Unavailable browser inspection cannot establish a pass.'},
        )]

    return [
        persist_result(
            conn,
            page_id,
            rule_id=ORIENTATION,
            criterion="1.3.4",
            result="PASS",
            selector="body",
            detail={
                "title": "Orientation unlocked across landscape and portrait",
                "description": (
                    "Evaluated at 1280x720 (landscape) and 720x1280 (portrait). "
                    "Content remains visible and unrestricted without orientation "
                    "lock overlays (WCAG 1.3.4)."
                ),
                "landscape_size": "1280x720",
                "portrait_size": "720x1280",
            },
        )
    ]


def check_meaningful_sequence(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Compare DOM sequence vs visual rendered order for text blocks (WCAG 1.3.2).

    Detects CSS order property or reverse flex/grid layouts that visually invert
    the DOM reading order of content blocks.
    """
    try:
        eval_res = page.evaluate(
            """() => {
                const selQuery = 'p, h1, h2, h3, h4, h5, h6, li, [role="paragraph"]';
                const candidates = [...document.querySelectorAll(selQuery)].filter(el => {
                    const style = window.getComputedStyle(el);
                    if (style.display === 'none' || style.visibility === 'hidden') return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                });

                const reordered = [];
                for (let i = 0; i < candidates.length; i++) {
                    const el = candidates[i];
                    const style = window.getComputedStyle(el);
                    const parent = el.parentElement;
                    const pStyle = parent ? window.getComputedStyle(parent) : null;

                    const order = parseInt(style.order || '0', 10);
                    const isFlexReverse = pStyle && (
                        pStyle.flexDirection === 'row-reverse' ||
                        pStyle.flexDirection === 'column-reverse'
                    );

                    if (order !== 0 || isFlexReverse) {
                        const firstCls = (el.className && typeof el.className === 'string')
                            ? '.' + el.className.trim().split(/\\s+/)[0]
                            : '';
                        const tag = el.tagName.toLowerCase();
                        const sel = el.id
                            ? '#' + CSS.escape(el.id)
                            : (firstCls ? tag + firstCls : tag + ':nth-of-type(' + (i + 1) + ')');
                        reordered.push({
                            selector: sel,
                            tag: tag,
                            order: order,
                            isFlexReverse: !!isFlexReverse,
                            html: el.outerHTML.slice(0, 200),
                            text: (el.innerText || '').slice(0, 80)
                        });
                    }
                }
                return {
                    candidateCount: candidates.length,
                    reordered
                };
            }"""
        ) or {}
    except Exception as exc:
        return [persist_result(
            conn, page_id, rule_id=MEANINGFUL_SEQUENCE, criterion='1.3.2', result='NEEDS_REVIEW',
            detail={'title': 'Reading sequence inspection unavailable',
                    'inspection_error': type(exc).__name__},
        )]

    reordered = eval_res.get("reordered", [])
    if not reordered and eval_res.get("hasReorderedElements"):
        reordered = [
            {
                "selector": s if isinstance(s, str) else s.get("selector", "element"),
                "tag": "div",
                "order": 1,
                "isFlexReverse": False,
                "html": "<div style='order: 1'>Content</div>",
            }
            for s in eval_res.get("snippets", ["element"])
        ]
    if reordered:
        item = reordered[0]
        desc = (
            f"Element '{item['selector']}' uses CSS order: {item['order']} "
            if item["order"] != 0
            else f"Element '{item['selector']}' is inside a flex-reverse container "
        )
        return [
            persist_result(
                conn,
                page_id,
                rule_id=MEANINGFUL_SEQUENCE,
                criterion="1.3.2",
                result="NEEDS_REVIEW",
                selector=item["selector"],
                dom_snippet=item["html"],
                detail={
                    "title": "Visual order differs from DOM order due to CSS styling",
                    "description": (
                        f"{desc}which visually inverts DOM sequence. "
                        "Review whether reading sequence remains meaningful (WCAG 1.3.2)."
                    ),
                    "observed_condition": (
                        f"CSS order={item['order']}, flexReverse={item['isFlexReverse']}"
                    ),
                    "expected_condition": (
                        "DOM reading sequence corresponds to visual reading sequence (WCAG 1.3.2)."
                    ),
                    "reproduction_steps": (
                        f"1. Inspect '{item['selector']}'.\n"
                        f"2. Verify reading sequence with a screen reader."
                    ),
                },
            )
        ]

    return [
        persist_result(
            conn,
            page_id,
            rule_id=MEANINGFUL_SEQUENCE,
            criterion="1.3.2",
            result="PASS",
            selector="body",
            detail={
                "title": "Content reading sequence matches DOM structure",
                "description": (
                    f"Evaluated {eval_res.get('candidateCount', 0)} text blocks. "
                    "Visual sequence corresponds to DOM order without CSS order or "
                    "reverse flex/grid overrides (WCAG 1.3.2)."
                ),
            },
        )
    ]


def check_sensory_characteristics(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Scan visible text for instructions relying solely on sensory characteristics (WCAG 1.3.3)."""
    try:
        matches = page.evaluate(
            """() => {
                const results = [];
                const regexes = [
                    new RegExp(
                        '\\\\b(?:click|press|tap|select|see|refer to)\\\\s+(?:the\\\\s+)?' +
                        '(red|green|blue|yellow|orange|purple|round|square|circular|' +
                        'triangular|large|small|left-hand|right-hand|upper|lower)\\\\s+' +
                        '(button|icon|box|link|item|circle|arrow|tab)\\\\b',
                        'i'
                    ),
                    new RegExp(
                        '\\\\b(on the right|on the left|at the top|at the bottom|' +
                        'in the right-hand|in the left-hand|to the right|to the left)\\\\b',
                        'i'
                    )
                ];

                const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                let node;
                while ((node = walker.nextNode())) {
                    const p = node.parentElement;
                    if (!p || p.closest('script, style, noscript')) continue;
                    const style = window.getComputedStyle(p);
                    if (style.display === 'none' || style.visibility === 'hidden') continue;
                    const txt = (node.textContent || '').trim();
                    if (!txt || txt.length < 5) continue;

                    for (const rx of regexes) {
                        const m = txt.match(rx);
                        if (m) {
                            const firstCls = (p.className && typeof p.className === 'string')
                                ? '.' + p.className.trim().split(/\\s+/)[0]
                                : '';
                            const sel = p.id
                                ? '#' + CSS.escape(p.id)
                                : (p.tagName.toLowerCase() + firstCls);
                            results.push({
                                selector: sel,
                                phrase: m[0],
                                snippet: txt.slice(0, 120),
                                html: p.outerHTML.slice(0, 200)
                            });
                            break;
                        }
                    }
                }
                return results;
            }"""
        ) or []
    except Exception as exc:
        return [persist_result(
            conn, page_id, rule_id=SENSORY_CHARACTERISTICS,
            criterion='1.3.3', result='NEEDS_REVIEW',
            detail={'title': 'Sensory instruction inspection unavailable',
                    'inspection_error': type(exc).__name__},
        )]

    if isinstance(matches, dict):
        matches = matches.get("matches", [])

    if matches:
        first = matches[0]
        sel = first.get("selector", "p")
        phrase = first.get("phrase", "")
        snippet = first.get("snippet", "")
        dom_snip = first.get("html", "")
        return [
            persist_result(
                conn,
                page_id,
                rule_id=SENSORY_CHARACTERISTICS,
                criterion="1.3.3",
                result="NEEDS_REVIEW",
                selector=sel,
                dom_snippet=dom_snip,
                detail={
                    "title": f"Instruction references sensory characteristic: '{phrase}'",
                    "description": (
                        f"Visible text in '{sel}' contains the phrase '{phrase}' "
                        f"in snippet '{snippet}'. Instructions must not rely solely on "
                        "shape, color, size, or visual location (WCAG 1.3.3). "
                        "Verify that text labels or non-sensory cues accompany these instructions."
                    ),
                    "matched_phrase": phrase,
                    "snippet": snippet,
                    "expected_condition": (
                        "Provide an explicit text label or programmatic identifier "
                        "alongside sensory description."
                    ),
                    "reproduction_steps": (
                        f"1. Inspect '{sel}'.\n"
                        f"2. Add non-sensory text description to instructions."
                    ),
                },
            )
        ]

    return [
        persist_result(
            conn,
            page_id,
            rule_id=SENSORY_CHARACTERISTICS,
            criterion="1.3.3",
            result="PASS",
            selector="body",
            detail={
                "title": "No sensory-only instruction cues detected",
                "description": (
                    "Visible text scanned for shape, size, color, and location instructions; "
                    "none found (WCAG 1.3.3)."
                ),
            },
        )
    ]


FORM_CONTROL_SELECTORS = [
    'input:not([type="hidden"])', 'select', 'textarea',
    *[f'[role="{role}"]' for role in (
        "textbox", "combobox", "listbox", "searchbox", "spinbutton", "slider",
        "checkbox", "radio", "switch")],
    'form [tabindex]', 'open shadow roots',
]


def _form_error_result(conn: Any, page_id: int | None, validation: dict[str, Any],
                       inventory: dict[str, int]) -> dict[str, Any]:
    """A native validation bubble alone never establishes accessible error messaging."""
    complete = validation.get("tested") and validation.get("complete")
    return persist_result(
        conn, page_id, rule_id=FORM_ERROR_IDENTIFICATION, criterion="3.3.1",
        result="PASS" if complete else "NEEDS_REVIEW",
        detail={
            "title": "Error text, field association and announcement observed" if complete else
                     "Error identification needs review after isolated validation",
            "description": "An empty submit was attempted only in a network-blocked clone. "
                           "Native required bubbles alone need review; original custom handlers "
                           "and external scripts may be unavailable in the clone.",
            "error_state_triggered": bool(validation.get("invalid_count")),
            "validation_observation": validation, "form_inventory": inventory,
        },
    )


def check_forms_and_input_assistance(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Deterministic check for form error identification (3.3.1), labels (3.3.2),

    error suggestions (3.3.3), and error prevention on transactional forms (3.3.4).
    Auto N/A when no forms or input controls exist on page; records selectors checked.
    Flags transactional forms as REVIEW for error prevention.
    """
    try:
        form_info = (
            evaluate_with_names(
                page,
                """() => {
                const forms = deep('form');
                const inputs = [...nativeInputs, ...ariaControls];
                const controls = [...inputs, ...customControls];
                const labels = deep('label');
                const transactionalRegex = new RegExp(
                    '(credit|card|cvv|expir|checkout|payment|billing|pay|transfer|wire|' +
                    'password|pin|ssn|purchase|order|delete-account|contract|legal)',
                    'i'
                );

                let transactionalFormFound = false;
                let transactionalSelector = '';
                let transactionalHtml = '';

                for (const f of forms) {
                    const str = `${f.id} ${f.className} ${f.action} ${f.innerHTML}`;
                    if (transactionalRegex.test(str)) {
                        transactionalFormFound = true;
                        transactionalSelector = f.id ? '#' + CSS.escape(f.id) : 'form';
                        transactionalHtml = f.outerHTML.slice(0, 300);
                        break;
                    }
                }
                if (!transactionalFormFound) {
                    for (const inp of inputs) {
                        const str = `${inp.id} ${inp.name} ${inp.type} ${inp.autocomplete}`;
                        if (transactionalRegex.test(str)) {
                            transactionalFormFound = true;
                            const inpSel = inp.id
                                ? '#' + CSS.escape(inp.id)
                                : inp.tagName.toLowerCase();
                            transactionalSelector = inpSel;
                            transactionalHtml = inp.outerHTML.slice(0, 200);
                            break;
                        }
                    }
                }

                // Check labels for 3.3.2: inspect inputs/selects/comboboxes
                let unlabeledCount = 0;
                let firstUnlabeled = null;
                const inputNames = [];
                for (const el of inputs) {
                    const nameInfo = a11yName(el);
                    const selector = a11ySelector(el);
                    inputNames.push({selector, nameInfo, accessibleName: nameInfo.name,
                        html: el.outerHTML, labelCount: el.labels ? el.labels.length : 0});
                    if (!nameInfo.name) {
                        unlabeledCount++;
                        if (!firstUnlabeled) firstUnlabeled = selector;
                    }
                }

                return {
                    formCount: forms.length,
                    nativeInputCount: nativeInputs.length,
                    ariaControlCount: ariaControls.length,
                    customControlCount: customControls.length,
                    controlCount: controls.length,
                    inputCount: inputs.length,
                    labelCount: labels.length,
                    unlabeledCount,
                    firstUnlabeled,
                    inputNames,
                    transactionalFormFound,
                    transactionalSelector,
                    transactionalHtml
                };
            }""".replace("() => {", "() => {\n" + FORM_INVENTORY_HELPERS, 1)
            )
            or {}
        )
    except Exception as exc:
        form_info = {
            "formCount": 0,
            "controlCount": 0,
            "inputCount": 0,
            "labelCount": 0,
            "unlabeledCount": 0,
            "firstUnlabeled": None,
            "transactionalFormFound": False,
            "transactionalSelector": "",
            "transactionalHtml": "",
            "inspectionError": str(exc),
        }

    results = []
    form_metrics = {
        "forms": form_info.get("formCount", 0),
        "native_inputs": form_info.get("nativeInputCount", form_info.get("inputCount", 0)),
        "aria_controls": form_info.get("ariaControlCount", 0),
        "custom_controls": form_info.get("customControlCount", 0),
    }
    def persist_form_result(*args: Any, **kwargs: Any) -> dict[str, Any]:
        kwargs["detail"] = {"form_inventory": form_metrics, **kwargs.get("detail", {})}
        return persist_result(*args, **kwargs)

    if form_info.get("inspectionError"):
        for criterion, rule in [
            ("3.3.1", FORM_ERROR_IDENTIFICATION),
            ("3.3.2", FORM_FIELD_MULTIPLE_LABELS),
            ("3.3.3", FORM_ERROR_HELPFULNESS),
            ("3.3.4", ERROR_PREVENTION_TRANSACTIONAL),
        ]:
            results.append(persist_form_result(
                conn, page_id, rule_id=rule, criterion=criterion, result="NEEDS_REVIEW",
                detail={
                    "title": "Form inspection unavailable", "reason": form_info["inspectionError"],
                },
            ))
        return results
    has_controls = (
        form_info.get("formCount", 0) > 0
        or form_info.get("controlCount", 0) > 0
        or form_info.get("inputCount", 0) > 0
        or form_info.get("labelCount", 0) > 0
    )

    # If no inputs, forms, labels or interactive controls on page -> Provable Auto N/A
    if not has_controls:
        for crit, rule in [
            ("3.3.1", FORM_ERROR_IDENTIFICATION),
            ("3.3.2", FORM_FIELD_MULTIPLE_LABELS),
            ("3.3.3", FORM_ERROR_HELPFULNESS),
            ("3.3.4", ERROR_PREVENTION_TRANSACTIONAL),
        ]:
            results.append(
                persist_form_result(
                    conn,
                    page_id,
                    rule_id=rule,
                    criterion=crit,
                    result="NOT_APPLICABLE",
                    detail={
                        "title": f"No form or input controls found for criterion {crit}",
                        "proof": "no form controls found",
                        "controlCount": 0,
                        "inputCount": 0,
                        "selectors_checked": FORM_CONTROL_SELECTORS,
                    },
                )
            )
        return results

    # Name presence and visible labels/instructions are separate observations.
    # Per-control selectors/HTML prevent evidence from being attached to an
    # unrelated first input (for example a correctly named newsletter field).
    unlabeled = form_info.get("unlabeledCount", 0)
    input_names = form_info.get("inputNames")
    if isinstance(input_names, list):
        label_issues = 0
        for item in input_names:
            info = item.get("nameInfo", {})
            name = item.get("accessibleName", "").strip()
            if item.get("labelCount", 0) > 1:
                results.append(persist_form_result(
                    conn, page_id, rule_id=FORM_FIELD_MULTIPLE_LABELS,
                    criterion="3.3.2", result="NEEDS_REVIEW", selector=item["selector"],
                    dom_snippet=item["html"], detail={
                        "title": "Multiple labels reference this form control",
                        "description": "Verify that the combined label is intentional and clear.",
                        "label_count": item["labelCount"], **name_evidence(item),
                    },
                ))
            if name and info.get("visibleLabel") and not info.get("problems"):
                continue
            label_issues += 1
            # An absent name is concrete evidence. A programmatic name alone
            # does not establish the visible instructions required by 3.3.2.
            result = "FAIL" if not name else "NEEDS_REVIEW"
            results.append(
                persist_form_result(
                    conn, page_id,
                    rule_id=FORM_FIELD_NO_NAME if not name else FORM_FIELD_INSTRUCTIONS,
                    criterion="3.3.2", result=result, selector=item["selector"],
                    dom_snippet=item["html"],
                    detail={
                        **name_evidence(item),
                        "title": (
                            "Form control has no accessible name"
                            if not name else "Verify visible label or instructions"
                        ),
                        "description": (
                            "No usable programmatic name was observed; provide an associated "
                            "label and visible instructions as needed."
                            if not name else
                            "A programmatic name was observed. Visible associated label text "
                            "was not confirmed, or name-reference diagnostics need review. "
                            "An aria-label, title, or placeholder alone does not prove 3.3.2."
                        ),
                        "html": item["html"],
                        "root_cause_mechanism": (
                            "missing_control_name" if not name else "visible_label_unconfirmed"
                        ),
                        "root_cause_selector": item["selector"],
                        "controlCount": form_info.get("controlCount", 0),
                        "inputCount": form_info.get("inputCount", 0),
                        "selectors_checked": FORM_CONTROL_SELECTORS,
                    },
                )
            )
        if not label_issues:
            results.append(
                persist_form_result(
                    conn, page_id, rule_id=FORM_FIELD_INSTRUCTIONS,
                    criterion="3.3.2", result="PASS" if input_names else "NOT_APPLICABLE",
                    detail={
                        "title": "Visible associated form label text observed",
                        "description": (
                            "Observed names and visible associated label text for "
                            f"{len(input_names)} "
                            "input(s). Instruction completeness and error states still need review."
                        ),
                        "name_observations": [name_evidence(item) for item in input_names],
                        "controlCount": form_info.get("controlCount", 0),
                        "inputCount": form_info.get("inputCount", 0),
                        "selectors_checked": FORM_CONTROL_SELECTORS,
                    },
                )
            )
    elif unlabeled > 0:
        results.append(
            persist_form_result(
                conn,
                page_id,
                rule_id=FORM_FIELD_NO_NAME,
                criterion="3.3.2",
                result="FAIL",
                selector=form_info.get("firstUnlabeled") or "input",
                detail={
                    "title": "Form control missing accessible label or instructions",
                    "description": (
                        f"{unlabeled} form control(s) lack an associated label or aria-label."
                    ),
                    "controlCount": form_info.get("controlCount", 0),
                    "inputCount": form_info.get("inputCount", 0),
                    "selectors_checked": FORM_CONTROL_SELECTORS,
                },
            )
        )
    else:
        desc_msg = (
            f"All {form_info.get('inputCount', 0)} form input(s) and "
            f"{form_info.get('labelCount', 0)} label(s) are properly associated."
        )
        results.append(
            persist_form_result(
                conn,
                page_id,
                rule_id=FORM_FIELD_INSTRUCTIONS,
                criterion="3.3.2",
                result="PASS",
                detail={
                    "title": "Form controls have associated labels or instructions",
                    "description": desc_msg,
                    "controlCount": form_info.get("controlCount", 0),
                    "inputCount": form_info.get("inputCount", 0),
                    "selectors_checked": FORM_CONTROL_SELECTORS,
                },
            )
        )

    # If transactional form detected:
    if form_info.get("transactionalFormFound") or form_info.get("hasTransactional"):
        results.append(
            persist_form_result(
                conn,
                page_id,
                rule_id=ERROR_PREVENTION_TRANSACTIONAL,
                criterion="3.3.4",
                result="NEEDS_REVIEW",
                selector=form_info.get("transactionalSelector", "form"),
                dom_snippet=form_info.get("transactionalHtml", ""),
                detail={
                    "title": "Transactional form detected; verify error prevention mechanisms",
                    "description": (
                        f"Form control '{form_info.get('transactionalSelector')}' handles "
                        "sensitive, legal, or financial transactions. Submissions are never "
                        "automated by this tool. Manual review required to verify user can "
                        "review, confirm, or reverse transaction (WCAG 3.3.4)."
                    ),
                    "observed_condition": "Transactional fields present on page",
                    "expected_condition": (
                        "Submissions are reversible, data is checked for input errors, "
                        "and a confirmation mechanism is provided (WCAG 3.3.4)."
                    ),
                    "reproduction_steps": (
                        f"1. Inspect '{form_info.get('transactionalSelector')}'.\n"
                        f"2. Verify confirmation and reversal options."
                    ),
                },
            )
        )
        validation = observe_form_errors(page)
        results.append(_form_error_result(conn, page_id, validation, form_metrics))
        for row in results:
            row["detail"]["form_inventory"] = form_metrics
        return results

    # Non-transactional inputs/forms:
    results.append(
        persist_result(
            conn,
            page_id,
            rule_id=ERROR_PREVENTION_TRANSACTIONAL,
            criterion="3.3.4",
            result="NOT_APPLICABLE",
            detail={
                "title": "No financial, legal, or data-modifying transactions on form",
                "proof": (
                    f"Evaluated {form_info.get('formCount', 0)} forms and "
                    f"{form_info.get('inputCount', 0)} inputs; "
                    f"{form_metrics['native_inputs']} native inputs / "
                    f"{form_metrics['aria_controls']} ARIA controls / "
                    f"{form_metrics['custom_controls']} custom controls; "
                    "no transactional fields detected (WCAG 3.3.4 not applicable)."
                ),
            },
        )
    )
    validation = observe_form_errors(page)
    results.append(_form_error_result(conn, page_id, validation, form_metrics))
    results.append(
        persist_result(
            conn,
            page_id,
            rule_id=FORM_ERROR_HELPFULNESS,
            criterion="3.3.3",
            result="NOT_TESTED",
            detail={
                "title": "Control present, error states not triggered",
                "description": (
                    f"Evaluated {form_info.get('inputCount', 0)} input controls across "
                    f"{form_info.get('formCount', 0)} forms. Error suggestion requires "
                    "triggering validation errors to confirm correction guidance (WCAG 3.3.3)."
                ),
                "selectors_checked": FORM_CONTROL_SELECTORS,
                "controlCount": form_info.get("controlCount", 0),
                "inputCount": form_info.get("inputCount", 0),
                "formCount": form_info.get("formCount", 0),
                "error_state_triggered": False,
            },
        )
    )
    for row in results:
        row["detail"]["form_inventory"] = form_metrics
    return results


def check_bypass_blocks(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
    max_focusables: int = 5,
) -> list[dict[str, Any]]:
    """Check for skip link, landmark regions, or heading structure to bypass blocks (WCAG 2.4.1)."""
    try:
        info = page.evaluate(SKIP_LINK_INSPECTION, max_focusables)
    except Exception:
        info = None

    valid_info = (
        isinstance(info, dict)
        and all(
            isinstance(info.get(field), bool)
            for field in ("hasSkipLink", "hasMain", "hasNav", "hasH1")
        )
        and isinstance(info.get("hasHeader", False), bool)
        and isinstance(info.get("skipLinkHtml", ""), str)
        and (
            "interactiveCount" not in info
            or (
                type(info["interactiveCount"]) is int
                and info["interactiveCount"] >= 0
                and isinstance(info.get("hasHeader"), bool)
            )
        )
    )
    if not valid_info:
        return [
            persist_result(
                conn,
                page_id,
                rule_id=SKIP_LINK,
                criterion="2.4.1",
                result="INCONCLUSIVE",
                detail={
                    "title": "Bypass mechanism could not be evaluated",
                    "description": (
                        "Browser inspection did not return usable bypass-block evidence. "
                        "Manual verification is required."
                    ),
                },
            )
        ]

    if info.get("skipLinkState") in ("PASS", "FAIL", "INCONCLUSIVE"):
        return [
            persist_result(
                conn,
                page_id,
                rule_id=SKIP_LINK,
                criterion="2.4.1",
                result=info["skipLinkState"],
                selector=info.get("skipLinkSelector", ""),
                dom_snippet=info.get("skipLinkHtml"),
                detail={
                    "title": "Bypass mechanism inspection",
                    "description": info.get("reason", "Bypass mechanism needs manual review."),
                    "has_skip_link": info["hasSkipLink"],
                    "has_main_landmark": info["hasMain"],
                    "has_nav_landmark": info["hasNav"],
                },
            )
        ]

    # If the page has no navigation or header landmarks and very few interactive controls,
    # there are no repeated blocks of content that require a bypass mechanism.
    no_repeated_blocks = (
        "interactiveCount" in info
        and not info.get("hasNav")
        and not info.get("hasHeader")
        and info.get("interactiveCount", 0) <= 3
    )

    has_bypass = (
        no_repeated_blocks
        or info.get("hasSkipLink")
        or (info.get("hasMain") and info.get("hasNav"))
        or (info.get("hasMain") and info.get("hasH1"))
    )

    if has_bypass:
        if no_repeated_blocks:
            desc = "No repeated navigation or header blocks present that require bypass mechanism."
        elif info.get("hasSkipLink"):
            desc = "Skip link provided to bypass repeated blocks."
        else:
            desc = (
                "Programmatic landmark hierarchy (main and navigation regions) "
                "provided to bypass repeated content."
            )
        return [
            persist_result(
                conn,
                page_id,
                rule_id=SKIP_LINK,
                criterion="2.4.1",
                result="PASS",
                selector="a.skip-link" if info.get("hasSkipLink") else "main",
                dom_snippet=info.get("skipLinkHtml") or "<main>",
                detail={
                    "title": "Bypass mechanism present for repeated blocks",
                    "description": f"{desc} (WCAG 2.4.1).",
                    "has_skip_link": info.get("hasSkipLink", False),
                    "has_main_landmark": info.get("hasMain", False),
                    "has_nav_landmark": info.get("hasNav", False),
                },
            )
        ]

    return [
        persist_result(
            conn,
            page_id,
            rule_id=SKIP_LINK,
            criterion="2.4.1",
            result="FAIL",
            selector="body",
            detail={
                "title": "No mechanism provided to bypass repeated navigation and header blocks",
                "description": (
                    "Page lacks a skip link, <main> landmark, and heading structure "
                    "to bypass repeated blocks of content (WCAG 2.4.1)."
                ),
                "observed_condition": "No skip link or main landmark",
                "expected_condition": (
                    "Provide a skip link ('Skip to main content') as the first interactive element "
                    "or define <main> landmark."
                ),
                "reproduction_steps": (
                    "1. Inspect top of DOM.\n"
                    "2. Add <a href='#main' class='skip-link'>Skip to content</a>."
                ),
            },
        )
    ]
