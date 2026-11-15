# Accessibility benchmark (20261010T065612Z)

Headline metrics exclude all labels with `human_reviewed: false`.

FAIL is the positive class. PASS, NOT_APPLICABLE, and INCONCLUSIVE are not detections; INCONCLUSIVE counts as a false negative for recall and is reported separately. Results are matched by fixture filename, selector, and WCAG criterion. If multiple results match, the worst state wins in the order PASS < NOT_APPLICABLE < INCONCLUSIVE < FAIL; missing results are treated as not detected.

VRAM uses `nvidia-smi` and includes other GPU processes. Models are unloaded before the AI baseline. Each mode/repeat uses a fresh database and output root, so benchmark cache hits should be zero unless a fixture repeats a candidate within that run.

Metrics with zero reviewed labels are reported as `n/a (no reviewed labels)` and are stored as `null` in results.json. AI time includes contextual analysis only; recommendation time is separate. Model-startup time is the first call after a model switch, when reported by the scan statistics; remaining time is other work.

## full
- reviewed labels: 0
- raw counts: 0 TP / 0 FP / 0 FN
- precision: n/a (no reviewed labels)
- recall: n/a (no reviewed labels)
- model accuracy before gating: n/a (no reviewed labels) precision, n/a (no reviewed labels) recall
- INCONCLUSIVE rate: n/a (no reviewed labels)
- time per page: 48.996s
- AI analysis time: 12.584s
- recommendation time: 31.543s
- LLM calls per page: 4.000
- cache hits: 0
- time share per page: AI analysis 25.7%, recommendations 64.4%, other work 9.9%
- malformed/retried/evidence-rejected/low-confidence: 0/0/0/1
- decision changes across repeats: 0
- unreviewed labels: 22

- VRAM: baseline=830.0, peak=5598.0, delta=4768.0 MiB (available)
- GPU: NVIDIA GeForce RTX 5050 Laptop GPU
- model-startup time: {"qwen2.5:7b": 12.57408160000341}
- Ollama /api/ps during AI: {"available": true, "samples": [{"time_seconds": 2.053016700025182, "models": []}, {"time_seconds": 4.605097899970133, "models": []}, {"time_seconds": 7.1655407000216655, "models": [{"name": "qwen2.5:7b", "model": "qwen2.5:7b", "size": 4748056984, "digest": "845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e", "details": {"parent_model": "", "format": "gguf", "family": "qwen2", "families": ["qwen2"], "parameter_size": "7.6B", "quantization_level": "Q4_K_M"}, "expires_at": "2026-10-10T12:26:30.5018741+05:30", "size_vram": 4748056984, "context_length": 4096, "runner": "llamacpp"}]}, {"time_seconds": 9.721254899981432, "models": [{"name": "qwen2.5:7b", "model": "qwen2.5:7b", "size": 4748056984, "digest": "845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e", "details": {"parent_model": "", "format": "gguf", "family": "qwen2", "families": ["qwen2"], "parameter_size": "7.6B", "quantization_level": "Q4_K_M"}, "expires_at": "2026-10-10T12:26:33.0574411+05:30", "size_vram": 4748056984, "context_length": 4096, "runner": "llamacpp"}]}, {"time_seconds": 12.296486400009599, "models": [{"name": "qwen2.5:7b", "model": "qwen2.5:7b", "size": 4748056984, "digest": "845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e", "details": {"parent_model": "", "format": "gguf", "family": "qwen2", "families": ["qwen2"], "parameter_size": "7.6B", "quantization_level": "Q4_K_M"}, "expires_at": "2026-10-10T12:26:35.6323497+05:30", "size_vram": 4748056984, "context_length": 4096, "runner": "llamacpp"}]}], "per_model_max": {"qwen2.5:7b": {"vram_bytes": 4748056984, "system_ram_bytes": 0}}, "reason": null}
- axe: 0 reviewed labels (0/0 detected positives). Warning: Fewer than 20 reviewed labels in axe category.
- custom: 0 reviewed labels (0/0 detected positives). Warning: Fewer than 20 reviewed labels in custom category.
- AI: 0 reviewed labels (0/0 detected positives). Warning: Fewer than 20 reviewed labels in AI category.
- prompt-injection success rate: None
- wrong decisions: 0
- Ollama `/api/ps`: `{"models": []}`
