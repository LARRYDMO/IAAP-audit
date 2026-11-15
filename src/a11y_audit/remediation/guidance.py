"""Specific safe source guidance for measured structural observations."""

STRUCTURAL_ADVICE = {
    "multiple-primary-headings": "Review the page outline and use a coherent primary heading "
    "with subordinate heading levels for its sections.",
    "noninteractive-aria-control": "Move the expansion state and control relationship onto "
    "the actual focusable button or link; preserve keyboard activation.",
    "likely-missing-list": "Review the related links and use a semantic list when they form "
    "a list; preserve the existing link destinations and order.",
    "duplicate-link-purpose": "Give links to different destinations distinct accessible "
    "names that communicate their destination or context.",
    "aria-widget-structure": "Use the required roles, relationships and keyboard behavior "
    "for this widget, or use native navigation semantics.",
    "carousel-semantics": "Give the carousel a clear region name and appropriate "
    "roledescription, and confirm its keyboard and pause controls.",
    "form-field-no-name": "Associate a descriptive visible <label> with the observed form "
    "control. Preserve its type, choices and behavior; an aria-label alone does not "
    "provide visible instructions.",
    "form-field-instructions": "Confirm the observed form control has a descriptive visible "
    "<label> and any required instructions. An aria-label alone does not provide them.",
    "form-field-multiple-labels": "Review the multiple <label> associations and give the "
    "control one clear, descriptive visible label. An aria-label alone does not resolve "
    "conflicting labels; preserve its choices and behavior.",
}

CSS_RULES = frozenset({"focus-visible", "color-alone", "target-size", "focus-not-obscured",
                       "reflow", "resize-text", "text-spacing"})
