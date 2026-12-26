"""Open generated files for real: to preview them in the UI and to catch bad deliverables before the user does."""
from __future__ import annotations

import csv
import re
from itertools import islice
from pathlib import Path

PLACEHOLDER = re.compile(r"\[(?:insert|your|enter|add|name|date|tbd)[^\]]*\]|\blorem ipsum\b|\bTBD\b|\bXX+\b|<where each[^>]*>", re.I)
MAX_ROWS = 200


def preview(path: Path) -> dict:
    """{'kind': image|table|blocks|text|none, ...}"""
    ext = path.suffix.lower()
    if ext in {".png", ".jpg", ".jpeg"}:
        return {"kind": "image"}
    if ext == ".csv":
        with path.open(newline="", errors="replace") as f:
            return {"kind": "sheets", "sheets": [{"name": path.stem, "rows": list(islice(csv.reader(f), MAX_ROWS))}]}
    if ext == ".xlsx":
        from openpyxl import load_workbook
        values, formulas = load_workbook(path, data_only=True), load_workbook(path)
        sheets = []
        for ws in formulas.worksheets:
            vals = values[ws.title]
            rows = []
            for row in ws.iter_rows(max_row=min(ws.max_row, MAX_ROWS)):
                cells = []
                for c in row:
                    v = vals[c.coordinate].value
                    if isinstance(v, float):
                        v = f"{v:.5g}"
                    is_formula = isinstance(c.value, str) and c.value.startswith("=")
                    cells.append({"v": str(v), "f": c.value} if is_formula else "" if v is None else str(v))
                rows.append(cells)
            sheets.append({"name": ws.title, "rows": rows})
        return {"kind": "sheets", "sheets": sheets}
    if ext == ".docx":
        import docx
        blocks: list[dict] = []
        for item in docx.Document(str(path)).iter_inner_content():
            if hasattr(item, "rows"):
                blocks.append({"type": "table", "rows": [[c.text for c in r.cells] for r in item.rows]})
            elif item.text.strip():
                style = (item.style.name or "").lower()
                kind = "heading" if "heading" in style else "item" if "list" in style else "para"
                blocks.append({"type": kind, "text": item.text})
        return {"kind": "blocks", "blocks": blocks}
    if ext == ".pptx":
        from pptx import Presentation
        blocks = []
        for i, slide in enumerate(Presentation(str(path)).slides, 1):
            texts = [s.text_frame.text for s in slide.shapes if s.has_text_frame and s.text_frame.text.strip()]
            blocks.append({"type": "heading", "text": f"Slide {i}: {texts[0] if texts else ''}"})
            blocks += [{"type": "para", "text": t} for t in texts[1:]]
            blocks += [{"type": "table", "rows": [[c.text for c in r.cells] for r in s.table.rows]} for s in slide.shapes if s.has_table]
        return {"kind": "blocks", "blocks": blocks}
    if ext in {".py", ".md", ".txt", ".json", ".log"}:
        return {"kind": "text", "text": path.read_text(errors="replace")[:60_000]}
    return {"kind": "none"}


def plain_text(path: Path) -> str:
    p = preview(path)
    if p["kind"] == "text":
        return p["text"]
    if p["kind"] == "sheets":
        return "\n".join(f"[{s['name']}]\n" + "\n".join(
            " | ".join(f"{c['v']} ({c['f']})" if isinstance(c, dict) else c for c in r) for r in s["rows"]) for s in p["sheets"])
    if p["kind"] == "blocks":
        return "\n".join(b.get("text") or "\n".join(" | ".join(r) for r in b.get("rows", [])) for b in p["blocks"])
    return ""


def calculated_rows(path: Path) -> list[list[float]]:
    """The numbers in each spreadsheet row that come from formulas."""
    out = []
    for sheet in preview(path).get("sheets", []):
        for row in sheet["rows"]:
            numbers = [float(c["v"]) for c in row if isinstance(c, dict) and re.fullmatch(r"-?[\d.]+(?:e[+-]?\d+)?", c["v"])]
            if numbers:
                out.append(numbers)
    return out


def result_table(path: Path, most: int = 6) -> str:
    """The calculated table of a workbook's first sheet in Markdown, thinned to `most` rows, for the answer."""
    rows = next((s["rows"] for s in preview(path).get("sheets", [])), [])
    live = [i for i, r in enumerate(rows) if any(isinstance(c, dict) for c in r)]
    if not live or not live[0]:
        return ""
    keep = sorted({round(i * (len(live) - 1) / max(1, most - 1)) for i in range(most)})
    cells = lambda r: "| " + " | ".join((c["v"] if isinstance(c, dict) else c).replace("|", "/") for c in r) + " |"  # noqa: E731
    head = rows[live[0] - 1]
    return "\n".join([cells(head), "|" + "---|" * len(head), *(cells(rows[live[k]]) for k in keep)])


def problems(path: Path, want_formulas: bool = False) -> list[str]:
    """Reasons this file should not be handed over. Empty means it opened and looks complete."""
    if path.stat().st_size == 0:
        return ["file is empty"]
    ext, found = path.suffix.lower(), []
    try:
        if ext == ".png":
            from PIL import Image, ImageStat
            with Image.open(path) as im:
                if max(ImageStat.Stat(im.convert("L")).stddev) < 1:
                    found.append("image is blank")
            return found
        p, text = preview(path), plain_text(path)
    except Exception as e:  # any parser failure means the user could not open it either
        return [f"file does not open: {type(e).__name__}: {e}"]
    if m := PLACEHOLDER.search(text):
        found.append(f"contains placeholder text {m[0]!r}")
    if ext == ".docx" and len(text.split()) < 120:
        found.append(f"document has only {len(text.split())} words")
    if ext == ".xlsx":
        cells = [c for s in p["sheets"] for r in s["rows"] for c in r]
        if want_formulas and not any(isinstance(c, dict) for c in cells):
            found.append("no live formulas, only pasted values. Rebuild it with calc_sheet from airgap_docs, "
                         "giving the calculated columns as formula text")
        if bad := [c for c in cells if re.search(r"#(REF|NAME|DIV/0|VALUE|NUM|N/A)", c["v"] if isinstance(c, dict) else c)]:
            found.append(f"{len(bad)} cell(s) show an Excel error")
    if ext == ".csv" and len(p["sheets"][0]["rows"]) < 2:
        found.append("CSV has no data rows")
    if ext == ".pptx" and sum(b["type"] == "heading" for b in p["blocks"]) < 2:
        found.append("presentation has fewer than 2 slides")
    return found
