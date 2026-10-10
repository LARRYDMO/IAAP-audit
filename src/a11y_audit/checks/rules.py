"""Authoritative IDs emitted by local deterministic accessibility checks."""

COLOR_CONTRAST = "color-contrast"
IMAGE_ALT = "image-alt"
LABEL = "label"
FORM_FIELD_MULTIPLE_LABELS = "form-field-multiple-labels"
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

EMITTED_RULE_IDS = frozenset(
    {
        COLOR_CONTRAST,
        IMAGE_ALT,
        LABEL,
        FORM_FIELD_MULTIPLE_LABELS,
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
    }
)
