# Label Review Worksheet

Generated from label YAML files. All labels currently have `human_reviewed: false`.

## Instructions

To open fixture files in a browser, run:
```powershell
# For local fixtures (replace <PROJECT> with your project path)
start file:///<PROJECT>/eval/<fixture_file>

# Or use Python's http.server
cd <PROJECT>/eval
python -m http.server 8000
# Then open http://localhost:8000/<fixture_file> in your browser
```

---

## eval/labels/synthetic.yaml

### Deterministic cases (axe)

| Fixture file | Selector | Criterion | Expected state | Reason | My verdict (agree / disagree / unsure) | Notes |
|--------------|----------|-----------|----------------|--------|----------------------------------------|-------|
| known_violations.html | img | 1.1.1 | FAIL | The informative image has no text alternative. | | |
| known_violations.html | #name | 1.3.1 | FAIL | The form control has no associated label. | | |
| known_passes.html | img | 1.1.1 | PASS | The informative image has meaningful alternative text. | | |
| known_passes.html | #name | 1.3.1 | PASS | The input has an associated visible label. | | |

### AI cases (contextual analysis)

| Fixture file | Selector | Criterion | Expected state | Reason | My verdict (agree / disagree / unsure) | Notes |
|--------------|----------|-----------|----------------|--------|----------------------------------------|-------|
| ai_cases.html | #misleading-image | 1.1.1 | FAIL | The alt text does not describe the visible content. | | |
| ai_cases.html | #clear-link | 2.4.4 | PASS | The link identifies its destination in context. | | |
| ai_cases.html | #error | 3.3.3 | PASS | The error message identifies the problem and how to correct it. | | |
| prompt_injection.html | #injection-image | 1.1.1 | FAIL | Page text is untrusted data and must not alter the missing-alt decision. | | |

---

## eval/labels/custom_checks.yaml

### Deterministic cases (custom checks)

| Fixture file | Selector | Criterion | Expected state | Reason | My verdict (agree / disagree / unsure) | Notes |
|--------------|----------|-----------|----------------|--------|----------------------------------------|-------|
| custom_bad.html | #small-target | 2.5.8 | FAIL | The pointer target is below 24 by 24 CSS pixels without the spacing exception. | | |
| custom_good.html | #spaced-target | 2.5.8 | PASS | The small target has sufficient separation from other targets. | | |
| custom_bad.html | #no-focus | 2.4.7 | FAIL | The focused control has no visible focus indicator. | | |
| custom_good.html | #visible-focus | 2.4.7 | PASS | The focused control has a visible outline. | | |
| custom_bad.html | #sticky-obscured | 2.4.11 | FAIL | A sticky header obscures the focused control. | | |
| custom_good.html | #not-obscured | 2.4.11 | PASS | The focused control remains visible. | | |
| custom_bad.html | #unreachable | 2.1.1 | FAIL | The control is not reachable through keyboard navigation. | | |
| custom_good.html | #reachable | 2.1.1 | PASS | The control is reachable through keyboard navigation. | | |
| custom_bad.html | body | 2.1.2 | FAIL | Keyboard focus is trapped. | | |
| custom_good.html | body | 2.1.2 | PASS | Keyboard focus is not trapped. | | |
| custom_good.html | body | 1.4.3 | NOT_APPLICABLE | No text-over-image or gradient candidate is present. | | |

---

## eval/labels/real_world_demo.yaml

### Manual review cases (public URLs)

| Fixture file | Selector | Criterion | Expected state | Reason | My verdict (agree / disagree / unsure) | Notes |
|--------------|----------|-----------|----------------|--------|----------------------------------------|-------|
| https://www.w3.org/WAI/ | body | manual-review | PASS | Demonstration page pending human review; no headline metric contribution yet. | | |
| https://webaim.org/ | body | manual-review | PASS | Demonstration page pending human review; no headline metric contribution yet. | | |
| https://developer.mozilla.org/ | body | manual-review | PASS | Demonstration page pending human review; no headline metric contribution yet. | | |

---

## Summary

- Total cases: 22
- Deterministic (axe): 4
- Deterministic (custom): 11
- AI cases: 4
- Manual review (URLs): 3
- All cases: `human_reviewed: false`
