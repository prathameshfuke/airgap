"""Two-stage router: attachments first, then intent. Returns an explainable decision."""
from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from backend.ingestion.ocr import file_kind
from backend.router.registry import LLMError, Model, Registry


@dataclass(frozen=True)
class RoutingDecision:
    task_type: str
    model: str
    reason: str
    latency_ms: int
    stage: str

    def as_event(self) -> dict:
        return {"type": "routing_decision", **asdict(self)}


def _hits(prompt: str, keywords: tuple[str, ...]) -> list[str]:
    low = prompt.lower()
    return [k for k in keywords if re.search(rf"(?<!\w){re.escape(k.lower())}(?!\w)", low)]


def _ask_model(prompt: str, reg: Registry) -> str | None:
    options = "\n".join(f"- {t.name}: {t.description}" for t in reg.tasks.values())
    try:
        text = reg.complete(reg.pick({"drafting"}), [
            {"role": "system", "content": f'Classify the request into one task type:\n{options}\n'
                                          'Reply with JSON only: {"task_type": "..."}'},
            {"role": "user", "content": prompt[:2000]}], max_tokens=40, temperature=0, json_mode=True)
        task = json.loads(text).get("task_type")
        return task if task in reg.tasks else None
    except (LLMError, ValueError, AttributeError):
        return None


def route(prompt: str, files: list[Path], reg: Registry) -> tuple[list[RoutingDecision], Model]:
    """Decisions to show, and the model that drives the run."""
    t0 = time.perf_counter()
    kinds = {f.name: file_kind(f) for f in files}
    hits = {name: _hits(prompt, t.keywords) for name, t in reg.tasks.items()}
    ranked = sorted(hits, key=lambda n: -len(hits[n]))
    top, second = ranked[0], ranked[1]
    image = next((n for n, k in kinds.items() if k == "image"), None)
    scan = next((n for n, k in kinds.items() if k == "scanned_pdf"), None)

    # Stage 1: an image with no competing deliverable goes straight to the vision model.
    if image and (top == "multimodal_vision" or not hits[top]):
        task, stage = "multimodal_vision", "attachment"
        reason = f"{image} is an image and the request is about reading it"
    # Stage 2: clear keyword winner, otherwise ask a model.
    elif len(hits[top]) > len(hits[second]):
        task, stage = top, "intent"
        reason = "request mentions " + ", ".join(hits[top][:4])
    else:
        asked = _ask_model(prompt, reg)
        task, stage = asked or (top if hits[top] else "kb_research"), "model" if asked else "default"
        reason = "wording was ambiguous, classified by model" if asked else "no strong signal, used the default"
    if task != "multimodal_vision" and (image or scan):
        reason += f"; {image or scan} is read by the OCR and vision tools first"

    spec = reg.tasks[task]
    model = reg.pick(spec.requires)
    decisions = [RoutingDecision(task, model.id, reason, round((time.perf_counter() - t0) * 1000), stage)]
    if spec.driver != spec.requires:
        model = reg.pick(spec.driver)
        decisions.append(RoutingDecision(task, model.id, "runs the steps and writes up what the first model reads", 0, "handoff"))
    return decisions, model
