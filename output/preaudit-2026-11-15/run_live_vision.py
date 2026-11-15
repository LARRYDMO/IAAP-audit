"""Bounded real vision inference on an engineering-authored chart, not accuracy proof."""
import base64
import json
import sys
from pathlib import Path
from time import perf_counter
from PIL import Image, ImageDraw
from a11y_audit.ai.call_wrapper import AICallWrapper, summarize_persisted_calls
from a11y_audit.ai.decorative import classify_image_purpose
from a11y_audit.config import AppConfig
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.provenance import engine_provenance

out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('output/preaudit-2026-11-15/live-vision')
out.mkdir(parents=True, exist_ok=False)
image = Image.new('RGB', (480, 300), 'white')
draw = ImageDraw.Draw(image)
draw.text((30, 15), 'Synthetic quarterly values', fill='black')
for index, height in enumerate((65, 110, 160, 210)):
    x = 50 + index * 100
    draw.rectangle((x, 260-height, x+45, 260), fill='#124b80')
    draw.text((x, 270), f'Q{index+1}', fill='black')
draw.line((30, 260, 450, 260), fill='black', width=2)
image = image.resize((240, 150))
image.save(out / 'fixture.png')
crop = base64.b64encode((out / 'fixture.png').read_bytes()).decode()
config = AppConfig(database_path=str(out / 'scan.db'), model='qwen2.5:7b',
    vision_model='gemma4:e2b-it-qat', ai_max_inference_calls=1,
    ai_budget_seconds=205, ai_wall_budget_fraction=None, ollama_cold_start_timeout_seconds=180,
    ollama_timeout_seconds=60, ai_max_output_tokens=1500)
clock = perf_counter()
with init_db(config.database_path) as conn:
    scan = repo.create_scan(conn, ['https://fixture.test/chart'], config.model_dump(), str(out))
    caller = AICallWrapper(config, conn=conn, scan_id=scan)
    try:
        decision = classify_image_purpose(caller,
            '<img id="quarterly-chart" src="fixture.png" alt="Quarterly values">', crop,
            context='Engineering fixture showing quarterly values. No production findings.',
            evidence_metadata={'alt': 'Quarterly values', 'page_url': 'https://fixture.test/chart',
                'selector': '#quarterly-chart', 'surrounding_text': 'Quarterly values',
                'computed': {'role': 'img'}})
    finally:
        caller.persist_recorded_calls(conn, scan)
        caller.unload()
    telemetry = summarize_persisted_calls(conn, scan)
passed = telemetry['successful_responses'] == 1 and telemetry['requests_sent_to_provider'] == 1 and telemetry['models_sent_to_provider'] == ['gemma4:e2b-it-qat']
payload = dict(purpose=__doc__, passed=passed, runtime_seconds=round(perf_counter()-clock, 3),
    engine_provenance=engine_provenance(), telemetry=telemetry, decision=decision.model_dump(),
    accuracy_metrics=None, human_decisions=0)
(out / 'results.json').write_text(json.dumps(payload, indent=2), encoding='utf-8')
print(json.dumps(payload))
raise SystemExit(int(not passed))




