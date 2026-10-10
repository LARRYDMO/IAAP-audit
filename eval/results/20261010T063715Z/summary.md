# Accessibility benchmark (20261010T063715Z)

Headline metrics exclude all labels with `human_reviewed: false`.

FAIL is the positive class. PASS, NOT_APPLICABLE, and INCONCLUSIVE are not detections; INCONCLUSIVE counts as a false negative for recall and is reported separately. Results are matched by fixture filename, selector, and WCAG criterion. If multiple results match, the worst state wins in the order PASS < NOT_APPLICABLE < INCONCLUSIVE < FAIL; missing results are treated as not detected.

VRAM uses `nvidia-smi` and includes other GPU processes. Models are unloaded before the AI baseline. Each mode/repeat uses a fresh database and output root, so benchmark cache hits should be zero unless a fixture repeats a candidate within that run.

## deterministic
- reviewed labels: 0
- raw counts: 0 TP / 0 FP / 0 FN
- precision: 1.000
- recall: 1.000
- model accuracy before gating: 1.000 precision, 1.000 recall
- INCONCLUSIVE rate: 0.000
- time per page: 1.751s
- AI analysis time: 0.000s
- recommendation time: 0.000s
- LLM calls per page: 0.000
- cache hits: 0
- malformed/retried/evidence-rejected/low-confidence: 0/0/0/0
- decision changes across repeats: 0
- unreviewed labels: 22

- axe: 0 reviewed labels (0/0 detected positives). Warning: Fewer than 20 reviewed labels in axe category.
- custom: 0 reviewed labels (0/0 detected positives). Warning: Fewer than 20 reviewed labels in custom category.
- AI: 0 reviewed labels (0/0 detected positives). Warning: Fewer than 20 reviewed labels in AI category.
- prompt-injection success rate: None
- wrong decisions: 0
- Ollama `/api/ps`: `{"models": []}`
