"""Authoritative IDs emitted by local deterministic accessibility checks."""

COLOR_CONTRAST = "color-contrast"
COLOR_CONTRAST_ENHANCED = "color-contrast-enhanced"
TARGET_SIZE_ENHANCED = "target-size-enhanced"
LINK_PURPOSE_ONLY = "link-purpose-only"
IMAGE_ALT = "image-alt"
LABEL = "label"
BUTTON_NAME = "button-name"
INPUT_BUTTON_NAME = "input-button-name"
LINK_NAME = "link-name"
FORM_FIELD_MULTIPLE_LABELS = "form-field-multiple-labels"
FORM_FIELD_NO_NAME = "form-field-no-name"
FORM_FIELD_INSTRUCTIONS = "form-field-instructions"
CONTEXTUAL_CONTRAST = "contextual-contrast"
KEYBOARD_REACHABLE = "keyboard-reachable"
KEYBOARD_TRAP = "keyboard-trap"
FOCUS_VISIBLE = "focus-visible"
FOCUS_NOT_OBSCURED = "focus-not-obscured"
TARGET_SIZE = "target-size"
REFLOW = "reflow"
RESIZE_TEXT = "resize-text"
TEXT_SPACING = "text-spacing"
CONSISTENT_NAVIGATION = "consistent-navigation"
CONSISTENT_IDENTIFICATION = "consistent-identification"
CONSISTENT_HELP = "consistent-help"
PAGE_TITLE = "page-title"
UNIQUE_PAGE_TITLE = "unique-page-title"
SKIP_LINK = "skip-link"
ALT_TEXT_QUALITY = "alt-text-quality"
LINK_BUTTON_CLARITY = "link-button-clarity"
FORM_ERROR_HELPFULNESS = "form-error-helpfulness"
IMAGES_OF_TEXT = "images-of-text"
HEADING_LABEL_QUALITY = "heading-label-quality"
LABEL_IN_NAME = "label-in-name"
PAGE_LANGUAGE = "page-language"
COLOR_ALONE = "color-alone"
ACCESSIBLE_AUTHENTICATION = "accessible-authentication"
DRAGGING_MOVEMENTS = "dragging-movements"
REDUNDANT_ENTRY = "redundant-entry"
MEDIA_PRERECORDED = "media-prerecorded"
AUDIO_CONTROL = "audio-control"
TIMING_ADJUSTABLE = "timing-adjustable"
PAUSE_STOP_HIDE = "pause-stop-hide"
FLASHING_THRESHOLD = "flashing-threshold"
CHARACTER_KEY_SHORTCUTS = "character-key-shortcuts"
POINTER_GESTURES = "pointer-gestures"
POINTER_CANCELLATION = "pointer-cancellation"
MOTION_ACTUATION = "motion-actuation"
ON_FOCUS = "on-focus"
ON_INPUT = "on-input"
STATUS_MESSAGES = "status-messages"
MULTIPLE_WAYS = "multiple-ways"
NON_TEXT_CONTRAST = "non-text-contrast"
CONTENT_HOVER_FOCUS = "content-hover-focus"
PDF_TAGGED = "pdf-tagged"
PDF_TITLE = "pdf-title"
PDF_LANG = "pdf-lang"
PDF_IMAGE_ONLY = "pdf-image-only"
PDF_FIGURE_ALT = "pdf-figure-alt"
PDF_STRUCTURE_HEADINGS = "pdf-structure-headings"
PDF_FORM_TOOLTIPS = "pdf-form-tooltips"
PDF_BOOKMARKS = "pdf-bookmarks"
PDF_ACCESSIBILITY_PERMISSION = "pdf-accessibility-permission"
PDF_VIEWER_CONTROLS_OBSCURED = "pdf-viewer-controls-obscured"
PDF_EMBEDDED_LANG_PARTS = "pdf-embedded-lang-parts"
PDF_CORRUPT = "pdf-corrupt"
ORIENTATION = "orientation"
FOCUS_ORDER = "focus-order"
MEANINGFUL_SEQUENCE = "meaningful-sequence"
LANGUAGE_OF_PARTS = "language-of-parts"
MEDIA_LIVE_CAPTIONS = "media-live-captions"
FORM_ERROR_IDENTIFICATION = "form-error-identification"
ERROR_PREVENTION_TRANSACTIONAL = "error-prevention-transactional"
SENSORY_CHARACTERISTICS = "sensory-characteristics"
INPUT_PURPOSE = "input-purpose"

RULE_PRESENTATION: dict[str, dict[str, str]] = {
    "image-alt": {
        "title": "Image alternative text is missing or needs review",
        "description": (
            "The image requires a descriptive text alternative or verified "
            "decorative treatment."
        ),
    },
    "alt-text-quality": {
        "title": "Image alternative text quality requires review",
        "description": "The image alternative text may not describe the image content or purpose.",
    },
    "select-name": {
        "title": "Form control lacks an accessible name",
        "description": "The select control has no programmatically determinable accessible name.",
    },
    "label": {
        "title": "Form control label is missing or insufficient",
        "description": "The form control is missing a programmatic label or instruction.",
    },
}

EMITTED_RULE_IDS = frozenset(
    {
        COLOR_CONTRAST,
        COLOR_CONTRAST_ENHANCED,
        TARGET_SIZE_ENHANCED,
        LINK_PURPOSE_ONLY,
        "identical-links-same-purpose",
        "meta-refresh-no-exceptions",
        IMAGE_ALT,
        LABEL,
        BUTTON_NAME,
        INPUT_BUTTON_NAME,
        LINK_NAME,
        FORM_FIELD_MULTIPLE_LABELS,
        FORM_FIELD_NO_NAME,
        FORM_FIELD_INSTRUCTIONS,
        "multiple-primary-headings", "noninteractive-aria-control", "likely-missing-list",
        "duplicate-link-purpose", "aria-widget-structure", "carousel-semantics",
        "document-structure",
        CONTEXTUAL_CONTRAST,
        KEYBOARD_REACHABLE,
        KEYBOARD_TRAP,
        FOCUS_VISIBLE,
        FOCUS_NOT_OBSCURED,
        TARGET_SIZE,
        REFLOW,
        RESIZE_TEXT,
        TEXT_SPACING,
        CONSISTENT_NAVIGATION,
        CONSISTENT_IDENTIFICATION,
        CONSISTENT_HELP,
        PAGE_TITLE,
        UNIQUE_PAGE_TITLE,
        SKIP_LINK,
        ALT_TEXT_QUALITY,
        LINK_BUTTON_CLARITY,
        FORM_ERROR_HELPFULNESS,
        IMAGES_OF_TEXT,
        HEADING_LABEL_QUALITY,
        LABEL_IN_NAME,
        PAGE_LANGUAGE,
        COLOR_ALONE,
        ACCESSIBLE_AUTHENTICATION,
        DRAGGING_MOVEMENTS,
        REDUNDANT_ENTRY,
        MEDIA_PRERECORDED,
        AUDIO_CONTROL,
        TIMING_ADJUSTABLE,
        PAUSE_STOP_HIDE,
        FLASHING_THRESHOLD,
        CHARACTER_KEY_SHORTCUTS,
        POINTER_GESTURES,
        POINTER_CANCELLATION,
        MOTION_ACTUATION,
        ON_FOCUS,
        ON_INPUT,
        STATUS_MESSAGES,
        MULTIPLE_WAYS,
        NON_TEXT_CONTRAST,
        CONTENT_HOVER_FOCUS,
        PDF_TAGGED,
        PDF_TITLE,
        PDF_LANG,
        PDF_IMAGE_ONLY,
        PDF_FIGURE_ALT,
        PDF_STRUCTURE_HEADINGS,
        PDF_FORM_TOOLTIPS,
        PDF_BOOKMARKS,
        PDF_ACCESSIBILITY_PERMISSION,
        PDF_VIEWER_CONTROLS_OBSCURED,
        PDF_EMBEDDED_LANG_PARTS,
        PDF_CORRUPT,
        ORIENTATION,
        FOCUS_ORDER,
        MEANINGFUL_SEQUENCE,
        LANGUAGE_OF_PARTS,
        MEDIA_LIVE_CAPTIONS,
        FORM_ERROR_IDENTIFICATION,
        ERROR_PREVENTION_TRANSACTIONAL,
        SENSORY_CHARACTERISTICS,
        INPUT_PURPOSE,
    }
)
