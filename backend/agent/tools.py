"""The agent's local tools. Each takes a RunContext and plain arguments and returns a ToolResult."""
from __future__ import annotations

import base64
import csv
import inspect
import io
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from backend import settings
from backend.agent import artifacts, limits
from backend.ingestion import kb, ocr
from backend.router.registry import registry
from backend.sandbox.runner import get_runner


@dataclass
class RunContext:
    run_id: str
    prompt: str
    files: list[Path]
    workdir: Path
    emit: Callable[[dict], None] = lambda event: None
    script_no: int = 0
    kb_docs: set[str] = field(default_factory=set)
    kb_text: str = ""
    kb_searched: bool = False
    clauses: dict[str, limits.Clause] = field(default_factory=dict)
    outline: str = ""  # a drawing's process flow, worked out by code
    finished: set[str] = field(default_factory=set)  # files a tool completed, which scripts must not overwrite


@dataclass
class ToolResult:
    ok: bool
    text: str
    data: dict = field(default_factory=dict)


def safe_child(folder: Path, name: str) -> Path:
    """Resolve a bare file name inside `folder`; anything that would escape it is refused."""
    path = (folder / name).resolve()
    if path.parent != folder.resolve() or path.name.startswith("."):
        raise ValueError(f"Invalid file name {name!r}")
    return path


def _find(ctx: RunContext, name: str) -> Path:
    name = Path(name).name
    for folder in (ctx.workdir, settings.UPLOADS, settings.KB_FILES):
        path = safe_child(folder, name)
        if path.is_file():
            return path
    known = sorted({f.name for f in ctx.files} | {p.name for p in ctx.workdir.iterdir() if not p.name.startswith(".")})
    raise ValueError(f"No file named {name!r}. Available: {known or 'none'}")


def ocr_extract_pdf(ctx: RunContext, file: str) -> ToolResult:
    pages = ocr.extract_pages(_find(ctx, file))
    out, unsure = [], []
    for p in pages:
        out.append(f"--- {file} page {p['page']} ({p['method']}) ---\n{p['text']}")
        unsure += [f"p.{p['page']}: {t}" for t in p["unsure"]]
    if any(p["method"] == "ocr" for p in pages):
        hint = "This is a scan. "
        if unsure:
            hint += "OCR was unsure about these lines, often handwriting: " + "; ".join(unsure[:12]) + ". "
        out.append(f"NOTE: {hint}Use vision_inspect_image on the page to read any handwritten remarks or stamps.")
    return ToolResult(True, "\n".join(out), {"pages": len(pages), "low_confidence_lines": len(unsure)})


def _data_uri(img: Image.Image, limit: int) -> str:
    img = img.copy()
    img.thumbnail((limit, limit), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _look(model, img: Image.Image, prompt: str, limit: int = 1288, max_tokens: int = 900) -> str:
    return registry.complete(model, [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": _data_uri(img, limit)}},
        {"type": "text", "text": prompt}]}], max_tokens=max_tokens, temperature=0).strip()


def vision_inspect_image(ctx: RunContext, file: str, question: str = "Describe this image in detail.", page: int = 1) -> ToolResult:
    path = _find(ctx, file)
    model = registry.pick({"vision"})
    ctx.emit({"type": "routing_decision", "task_type": "multimodal_vision", "model": model.id, "stage": "tool",
              "reason": f"reading {path.name} needs a vision model", "latency_ms": 0})
    img = ocr.page_image(path, int(page))
    tags, labels = ocr.drawing_tags(img) if max(img.size) > 1600 and path.suffix.lower() != ".pdf" else ({}, {})
    known = {t: v for t, v in tags.items() if v["category"] != "Other"}
    if len(known) < 5:
        answer = _look(model, img, f"{question}\nReport only what is visible. Quote handwriting exactly and say when something is illegible.")
        return ToolResult(True, f"[{model.id} on {path.name} p.{page}]\n{answer}", {"mode": "single image"})

    # Engineering drawing: read tiles at full resolution, so small tags survive, then the whole sheet for the flow.
    tiles = ocr.tile(img)
    seen: dict[str, dict] = {}
    for i, (name, _, crop) in enumerate(tiles, 1):
        ctx.emit({"type": "progress", "text": f"Reading tile {name} ({i} of {len(tiles)})"})
        reply = _look(model, crop, "This is one tile of a P&ID. List every equipment item, valve and instrument that has a "
                                   "printed tag, one per line as: TAG | type. No other text.", max_tokens=300)
        for line in reply.splitlines():
            for tag, prefix in ocr.find_tags(line.split("|")[0]):
                seen.setdefault(tag, {"grid": name, "prefix": prefix})
    rows = []
    for tag in sorted(set(known) | set(seen)):
        category, desc = ocr.classify_tag(re.match(r"[A-Z]+", tag)[0])
        if tag not in known and category == "Other":
            continue
        by_ocr, by_vision = tag in known, tag in seen
        rows.append({"Tag": tag, "Category": category, "Description": desc,
                     "Grid": known[tag]["grid"] if by_ocr else seen[tag]["grid"],
                     "Evidence": "OCR + vision" if by_ocr and by_vision else "OCR" if by_ocr else "vision only, check drawing"})
    rows.sort(key=lambda r: ({"Equipment": 0, "Valve": 1, "Instrument": 2}.get(r["Category"], 3), r["Tag"]))
    ctx.emit({"type": "progress", "text": "Reading the whole sheet for the process flow"})
    lines = sorted(t for t, v in tags.items() if v["category"] == "Other")
    # A vision model names things well and places them badly, so it is told where OCR found each one.
    places = sorted([(*v["at"], f"{t} ({v['description']})") for t, v in known.items()] + [(*at, f'text "{t}"') for t, at in labels.items()])
    layout = "\n".join(f"{x}% from the left, {y}% from the top: {what}" for x, y, what in places)
    ctx.outline = ocr.flow_outline(known, labels)
    flow = ctx.outline or _look(
        model, img, f"This is a P&ID. OCR found these items, listed from left to right:\n{layout}\nLine numbers: {', '.join(lines) or 'none read'}.\n"
                    "Follow the pipes and their arrows. Describe the process flow in the order the fluid meets each item, using only these tags.",
        limit=1600, max_tokens=500)
    out = f"{path.stem}_components.csv"
    with (ctx.workdir / out).open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    ctx.finished.add(out)
    table = "\n".join(" | ".join((r["Tag"], r["Category"], r["Description"], r["Evidence"])) for r in rows)
    return ToolResult(True, f"[{model.id} on {path.name}: {len(tiles)} tiles + OCR cross-check]\n"
                            f"Component table saved as {out} ({len(rows)} rows). This file is finished: do not rebuild it.\nTag | Category | Description | Evidence\n{table}\n\n"
                            f"PROCESS FLOW:\n{flow}\n\n"
                            + ("This flow is added to the answer automatically, so do not describe it again. List the main equipment, valves and instruments, each once."
                               if ctx.outline else "Summarise this flow once, in a few plain sentences."), {"files": [out], "mode": f"{len(tiles)} tiles"})


def search_local_kb(ctx: RunContext, queries: list[str] | str = (), query: str = "") -> ToolResult:
    asked = [queries] if isinstance(queries, str) else [str(q) for q in queries]
    asked = [q for q in [*asked, query] if q][:8]
    if not asked:
        return ToolResult(False, 'Give at least one query: {"queries": ["..."]}')
    merged = {h["id"]: h for q in asked for h in kb.search(q, 5 if len(asked) == 1 else 3)}
    if merged:
        files = [h["file"] for h in merged.values()]
        for h in kb.whole_document(max(files, key=files.count)):
            merged.setdefault(h["id"], h)
    hits = sorted(merged.values(), key=lambda h: h["id"])[:24]
    ctx.kb_searched = True
    if not hits:
        return ToolResult(True, "No matching passages in the local knowledge base. Say so; do not invent an SOP.", {"hits": []})
    for h in hits:
        ctx.kb_docs.add(h["file"])
        ctx.kb_text += f"\n[{h['file']}, page {h['page']}]\n{h['text']}\n"
        ctx.clauses |= limits.split_clauses(h["text"], h["file"], h["page"])
    text = "\n\n".join(f"[{i}] CITE AS: {h['citation']}\n{h['text']}" for i, h in enumerate(hits, 1))
    return ToolResult(True, text, {"hits": [{"citation": h["citation"], "matched": h["matched"]} for h in hits]})


def run_python_sandbox(ctx: RunContext, code: str) -> ToolResult:
    if m := re.search(r"^[^#\n]*\b(ocr_extract_pdf|vision_inspect_image|search_local_kb|read_workspace_file|list_workspace_files)\(", code, re.M):
        return ToolResult(False, f'{m[1]} is a tool, not a Python function. Send it as a ```tool block: {{"tool": "{m[1]}", "args": {{...}}}}', {"refused": True})
    if done := next((f for f in ctx.finished if f in code and re.search(r"to_csv|DictWriter|[\"']w[bt]?[\"']", code)), None):
        return ToolResult(False, f"Not run. {done} is already complete and checked against the drawing. Do not rebuild it. "
                                 "Send FINAL with the answer the user asked for.", {"refused": True})
    helpers = [h for h in ("approval_note", "calc_sheet", "board_brief") if re.search(rf"\b{h}\(", code)]
    if helpers and "airgap_docs" not in code:
        code = f"from airgap_docs import {', '.join(helpers)}\n{code}"
    ctx.script_no += 1
    script = ctx.workdir / f"script_{ctx.script_no}.py"
    script.write_text(code)
    r = get_runner().run(script, ctx.workdir)
    files = [f for f in r.files if f != script.name]
    parts = [f"exit code {r.exit_code} in {r.duration_ms} ms (isolation: {r.isolation})"]
    if r.stdout:
        parts.append(f"STDOUT:\n{r.stdout[-5000:]}")
    if files:
        parts.append("Files written: " + ", ".join(files))
    if r.stderr and not r.ok:
        parts.append(f"STDERR:\n{r.stderr[-3000:]}")  # last, so the trace can show the closing error line
    if not r.ok:
        script.rename(ctx.workdir / f".failed_{script.name}")  # kept for audit, not offered as a deliverable
    return ToolResult(r.ok, "\n".join(parts), {"files": files + ([script.name] if r.ok else []), "exit_code": r.exit_code,
                                               "isolation": r.isolation, "duration_ms": r.duration_ms, "code": code})


def list_workspace_files(ctx: RunContext) -> ToolResult:
    made = [p for p in sorted(ctx.workdir.iterdir()) if p.is_file() and not p.name.startswith(".")]
    rows = [f"attached: {f.name} ({ocr.file_kind(f)}, {f.stat().st_size} bytes)" for f in ctx.files]
    rows += [f"generated: {p.name} ({p.stat().st_size} bytes)" for p in made]
    return ToolResult(True, "\n".join(rows) or "The workspace is empty.")


def read_workspace_file(ctx: RunContext, file: str) -> ToolResult:
    path = _find(ctx, file)
    if ocr.file_kind(path) in ("image", "scanned_pdf"):
        return ToolResult(False, f"{path.name} has no text to read. Use ocr_extract_pdf or vision_inspect_image.")
    if path.suffix.lower() == ".pdf":
        return ocr_extract_pdf(ctx, file)
    return ToolResult(True, artifacts.plain_text(path)[:12_000] or "(no text)")


TOOLS: dict[str, tuple[Callable[..., ToolResult], str]] = {
    "ocr_extract_pdf": (ocr_extract_pdf, '{"file": "report.pdf"} - text and tables from a PDF or scan'),
    "vision_inspect_image": (vision_inspect_image, '{"file": "photo.png", "question": "...", "page": 1} - look at an image, P&ID or a '
                                                   'PDF page, including handwriting. For P&IDs it also saves a component CSV'),
    "search_local_kb": (search_local_kb, '{"queries": ["wall thickness below t-min", "corrosion rate limit"]} - search internal SOPs, '
                                         'manuals and design guides. Give one query per topic you need'),
    "list_workspace_files": (list_workspace_files, "{} - list attached and generated files"),
    "read_workspace_file": (read_workspace_file, '{"file": "name.xlsx"} - read a text, Office or CSV file'),
    "run_python_sandbox": (run_python_sandbox, "write a ```python block instead of JSON - runs with no network"),
}


def dispatch(ctx: RunContext, name: str, args: dict) -> ToolResult:
    if name not in TOOLS:
        return ToolResult(False, f"Unknown tool {name!r}. Tools: {', '.join(TOOLS)}")
    fn = TOOLS[name][0]
    allowed = list(inspect.signature(fn).parameters)[1:]
    if "file" in allowed and not args.get("file") and len(ctx.files) == 1:
        args = {**args, "file": ctx.files[0].name}
    if extra := set(args) - set(allowed):
        return ToolResult(False, f"{name} does not take {sorted(extra)}. Arguments: {allowed}")
    try:
        return fn(ctx, **args)
    except Exception as e:  # the agent needs to see any tool failure as an observation, not crash the run
        return ToolResult(False, f"{type(e).__name__}: {e}")
