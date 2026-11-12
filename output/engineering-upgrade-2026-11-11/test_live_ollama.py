"""Actual local text/vision transport smoke; synthetic evidence, no website verdicts."""

import base64
import io
import json
from pathlib import Path

from PIL import Image, ImageDraw
from pydantic import BaseModel, Field

from a11y_audit.ai.call_wrapper import AICallWrapper
from a11y_audit.config import load_config


class SmokeResult(BaseModel):
    answer: str
    confidence: float = Field(ge=0, le=1)
    evidence: list[str]


project = Path(__file__).resolve().parents[2]
config = load_config(project / "config/default.yaml")
config.model = "qwen2.5:7b"
config.vision_model = "gemma4:e2b-it-qat"
config.ai_max_inference_calls = 4
config.ai_budget_seconds = 150
caller = AICallWrapper(config=config, timeout_seconds=60)
results = []
try:
    text_result = caller.ask(system="Return only the requested JSON schema.",
                             user_text='Transport evidence E1 is the word received. Return answer="received", confidence=0.8 on the schema scale 0 to 1, evidence=["E1"]. These are synthetic protocol values. No accessibility judgment is requested.',
                             schema_cls=SmokeResult, task_name="text_transport_smoke")
    results.append({"task": "text", "model": text_result.model, "result": text_result.data.model_dump()})
    print("Text structured response received", flush=True)
    picture = Image.new("RGB", (128, 128), "blue")
    ImageDraw.Draw(picture).ellipse((30, 30, 98, 98), fill="yellow")
    buffer = io.BytesIO()
    picture.save(buffer, format="PNG")
    vision_result = caller.ask(system="Return only the requested JSON schema.",
                               user_text='The attached synthetic image is evidence E1. Briefly describe the visible shapes in answer. Return confidence on the schema scale 0 to 1 and evidence=["E1"]. No website accessibility judgment is requested.',
                               image_b64=base64.b64encode(buffer.getvalue()).decode(),
                               schema_cls=SmokeResult, task_name="vision_transport_smoke")
    results.append({"task": "vision", "model": vision_result.model, "result": vision_result.data.model_dump()})
    print("Vision structured response received", flush=True)
finally:
    caller.unload()
    payload = {"results": results, "telemetry": caller.get_telemetry_summary(),
               "scope": "Synthetic transport/schema test; not an accuracy measurement. Confidence is the unmodified model report, not calibrated accuracy."}
    (Path(__file__).parent / "ollama-smoke.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
