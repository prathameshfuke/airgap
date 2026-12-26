"""Local document reading: text layer, OCR with deskew, and P&ID tiling and tag extraction."""
from __future__ import annotations

import json
import math
import re
import struct
import subprocess
import sys
import threading
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import median

import numpy as np
import pymupdf as fitz
from PIL import Image

IMAGES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
Image.MAX_IMAGE_PIXELS = 120_000_000
_lock = threading.Lock()
_worker: subprocess.Popen | None = None


@dataclass(frozen=True)
class Line:
    text: str
    conf: float
    x0: float
    y0: float
    x1: float
    y1: float
    angle: float = 0.0

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    @property
    def yc(self) -> float:
        return (self.y0 + self.y1) / 2


def file_kind(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in IMAGES:
        return "image"
    if ext == ".pdf":
        with fitz.open(path) as doc:
            chars = sum(len(p.get_text().strip()) for p in doc)
            return "scanned_pdf" if chars < 40 * len(doc) else "text_pdf"
    return {".xlsx": "sheet", ".csv": "sheet"}.get(ext, "document")


def page_image(path: Path, page: int = 1, dpi: int = 200) -> Image.Image:
    if path.suffix.lower() != ".pdf":
        return Image.open(path).convert("RGB")
    with fitz.open(path) as doc:
        if not 1 <= page <= len(doc):
            raise ValueError(f"{path.name} has {len(doc)} page(s), page {page} does not exist")
        pix = doc[page - 1].get_pixmap(dpi=dpi, alpha=False)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def _engine(rgb: np.ndarray, rec_only: bool = False) -> list:
    """Ask the network-less OCR process (see ocr_worker.py). Restarts it once if it died."""
    global _worker
    h, w = rgb.shape[:2]
    frame = struct.pack(">IIB", h, w, rec_only) + rgb.astype(np.uint8).tobytes()
    with _lock:
        for _ in range(2):
            if _worker is None or _worker.poll() is not None:
                _worker = subprocess.Popen([sys.executable, "-I", "-B", str(Path(__file__).with_name("ocr_worker.py"))],
                                           stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            try:
                _worker.stdin.write(frame)
                _worker.stdin.flush()
                head = _worker.stdout.read(4)
                if len(head) == 4:
                    return json.loads(_worker.stdout.read(struct.unpack(">I", head)[0]))
            except BrokenPipeError:
                pass
            _worker.kill()
            _worker = None
    raise RuntimeError("The OCR process stopped. See the server log for the reason.")


def _run(img: Image.Image) -> list[Line]:
    lines = []
    for box, text, conf in _engine(np.asarray(img)):
        xs, ys = [p[0] for p in box], [p[1] for p in box]
        angle = math.degrees(math.atan2(box[1][1] - box[0][1], box[1][0] - box[0][0]))
        lines.append(Line(text.strip(), float(conf), min(xs), min(ys), max(xs), max(ys), angle))
    return lines


def _respace(gray: np.ndarray, ln: Line) -> Line:
    """The recogniser tends to drop spaces. Find word gaps in the pixels, read each word alone to learn its
    length, and put the spaces back into the line that was read as a whole (which is the more accurate text)."""
    crop = gray[max(0, int(ln.y0)):int(ln.y1) + 1, max(0, int(ln.x0)):int(ln.x1) + 1]
    if crop.size == 0 or ln.h < 8:
        return ln
    ink = (crop < 0.6 * np.percentile(crop, 90)).sum(axis=0) >= 2
    xs = np.flatnonzero(ink)
    if len(xs) < 2:
        return ln
    # Capitals stand further apart: up to 0.28 of the height inside a word, against 0.35 and more between words.
    cuts = np.flatnonzero(np.diff(xs) > (0.24 if re.search("[a-z]", ln.text) else 0.32) * ln.h)
    if len(cuts) <= ln.text.count(" "):
        return ln
    starts, ends = [xs[0], *xs[cuts + 1]], [*xs[cuts], xs[-1]]
    pad, words = int(0.12 * ln.h), []
    for a, b in zip(starts, ends):
        word = np.repeat(crop[:, max(0, a - pad):b + pad + 1, None], 3, axis=2)
        result = _engine(word, rec_only=True)
        words.append(re.sub(r"\s", "", result[0][0]) if result else "")
    compact = re.sub(r"\s", "", ln.text)
    if sum(map(len, words)) != len(compact):
        return ln
    text, pos = "", 0
    for i, w in enumerate(words):
        part, pos = compact[pos:pos + len(w)], pos + len(w)
        if text and part:
            # Digits and points have wide side gaps ("1 1", "3 .4"). Only a very wide gap separates two numbers.
            gap = (starts[i] - ends[i - 1]) / ln.h
            numeric = text[-1] in "0123456789.," and part[0] in "0123456789"
            text += "" if part[0] in ".,;:)" or (numeric and gap < 0.45) else " "
        text += part
    return replace(ln, text=text)


def ocr(img: Image.Image) -> list[Line]:
    """OCR, straightening the page first if the text lines are tilted."""
    lines = _run(img)
    wide = [ln.angle for ln in lines if ln.x1 - ln.x0 > 6 * ln.h and abs(ln.angle) < 15]
    if len(wide) >= 3 and abs(skew := median(wide)) > 0.4:
        img = img.rotate(skew, expand=True, fillcolor="white", resample=Image.BICUBIC)
        lines = _run(img)
    gray = np.asarray(img.convert("L"))
    # Equipment tags are upper case, so a stray small letter in one ("PsV-104") is a misread.
    return [replace(ln, text=re.sub(r"\b[A-Z][A-Za-z]{1,3}-\d{2,4}[A-Z]?\b", lambda m: m[0].upper(), ln.text))
            for ln in (_respace(gray, ln) for ln in lines)]


def to_rows(lines: list[Line]) -> list[str]:
    """Rebuild reading order. Wide horizontal gaps become ` | `, which keeps table columns apart."""
    rows: list[list[Line]] = []
    for ln in sorted(lines, key=lambda l: l.yc):
        if rows and abs(ln.yc - median(l.yc for l in rows[-1])) < 0.55 * min(ln.h, rows[-1][0].h):
            rows[-1].append(ln)
        else:
            rows.append([ln])
    out = []
    for row in rows:
        row.sort(key=lambda l: l.x0)
        text = row[0].text
        for prev, cur in zip(row, row[1:]):
            text += (" | " if cur.x0 - prev.x1 > 0.9 * cur.h else " ") + cur.text
        out.append(text)
    return out


def extract_pages(path: Path) -> list[dict]:
    """Per page: text, how it was read, and lines OCR was unsure about (often handwriting)."""
    ext = path.suffix.lower()
    if ext == ".docx":
        import docx
        return [{"page": 1, "method": "docx", "text": "\n".join(p.text for p in docx.Document(str(path)).paragraphs),
                 "unsure": []}]
    if ext in {".txt", ".md", ".csv", ".py", ".json"}:
        return [{"page": 1, "method": "text", "text": path.read_text(errors="replace"), "unsure": []}]
    if ext not in IMAGES | {".pdf"}:
        raise ValueError(f"Cannot read {ext} files")
    pages = []
    count = 1
    if ext == ".pdf":
        with fitz.open(path) as doc:
            count = len(doc)
            layer = [p.get_text("text", sort=True).strip() for p in doc]
    else:
        layer = [""]
    for n in range(1, count + 1):
        if len(layer[n - 1]) >= 40:
            pages.append({"page": n, "method": "text layer", "text": layer[n - 1], "unsure": []})
            continue
        lines = ocr(page_image(path, n))
        pages.append({"page": n, "method": "ocr", "text": "\n".join(to_rows(lines)),
                      "unsure": [ln.text for ln in lines if ln.conf < 0.8]})
    return pages


# -- engineering drawings --------------------------------------------------------------------

TAG = re.compile(r"(?<![A-Z0-9])([A-Z]{1,4})\s?-?\s?(\d{2,4})([A-Z](?:/[A-Z])?)?(?![A-Z0-9])")
EQUIPMENT = {"P": "Pump", "TK": "Storage tank", "T": "Tank / tower", "V": "Vessel", "E": "Heat exchanger",
             "C": "Column / compressor", "K": "Compressor", "R": "Reactor", "F": "Fired heater", "H": "Heater",
             "D": "Drum", "PV": "Pressure vessel", "HX": "Heat exchanger", "S": "Strainer", "STR": "Strainer"}
VALVES = {"FCV": "Flow control valve", "FV": "Flow control valve", "LCV": "Level control valve",
          "LV": "Level control valve", "PCV": "Pressure control valve", "TCV": "Temperature control valve",
          "TV": "Temperature control valve", "PSV": "Pressure safety valve", "PRV": "Pressure relief valve",
          "HV": "Hand valve", "XV": "On/off valve", "MOV": "Motor-operated valve", "SDV": "Shutdown valve",
          "ESDV": "Emergency shutdown valve", "NRV": "Non-return valve", "CV": "Control valve",
          "GV": "Gate valve", "BV": "Ball valve", "CKV": "Check valve"}
MEASURED = {"F": "Flow", "L": "Level", "P": "Pressure", "T": "Temperature", "A": "Analysis", "S": "Speed",
            "V": "Vibration", "D": "Density", "Z": "Position"}
FUNCTION = {"I": "indicating", "C": "controller", "T": "transmitter", "E": "element", "G": "gauge", "S": "switch",
            "A": "alarm", "R": "recording", "H": "high", "L": "low", "D": "differential", "Y": "relay"}


def classify_tag(prefix: str) -> tuple[str, str]:
    """(category, description) from ISA-5.1 style letters."""
    if prefix in VALVES:
        return "Valve", VALVES[prefix]
    if prefix in EQUIPMENT:
        return "Equipment", EQUIPMENT[prefix]
    if len(prefix) >= 2 and prefix[0] in MEASURED and all(c in FUNCTION for c in prefix[1:]):
        return "Instrument", f"{MEASURED[prefix[0]]} " + " ".join(FUNCTION[c] for c in prefix[1:])
    return "Other", "Line number or unclassified"


def find_tags(text: str) -> list[tuple[str, str]]:
    """[(normalised tag, prefix)]"""
    return [(f"{m[1]}-{m[2]}{m[3] or ''}", m[1]) for m in TAG.finditer(text.upper())]


def join_bubbles(lines: list[Line]) -> list[Line]:
    """Instrument bubbles print `FT` above `101`. Join such pairs into one line."""
    used: set[int] = set()
    out = []
    for i, a in enumerate(lines):
        if not re.fullmatch(r"[A-Z]{1,4}", a.text):
            continue
        for j, b in enumerate(lines):
            if j in used or not re.fullmatch(r"\d{2,4}[A-Z]?", b.text):
                continue
            centred = abs((a.x0 + a.x1) / 2 - (b.x0 + b.x1) / 2) < 1.2 * a.h
            if centred and 0 < b.yc - a.yc < 2.2 * a.h:
                used |= {i, j}
                out.append(replace(b, text=f"{a.text}-{b.text}", y0=a.y0, conf=min(a.conf, b.conf)))
                break
    return out + [ln for i, ln in enumerate(lines) if i not in used]


def tile(img: Image.Image, target: int = 1300, overlap: float = 0.12) -> list[tuple[str, tuple[int, int], Image.Image]]:
    """Overlapping full-resolution crops, at most 4x3, named by grid position."""
    cols = min(4, max(1, math.ceil(img.width / target)))
    rows = min(3, max(1, math.ceil(img.height / target)))
    tw, th = img.width / cols, img.height / rows
    out = []
    for r in range(rows):
        for c in range(cols):
            box = (int(max(0, (c - overlap) * tw)), int(max(0, (r - overlap) * th)),
                   int(min(img.width, (c + 1 + overlap) * tw)), int(min(img.height, (r + 1 + overlap) * th)))
            out.append((f"{'ABC'[r]}{c + 1}", box[:2], img.crop(box)))
    return out


def flow_outline(tags: dict[str, dict], labels: dict[str, tuple[int, int]]) -> str:
    """The process flow in words, worked out from where the items stand. Empty if there is too little to go by.
    ponytail: relies on the drafting convention that the main line runs left to right and ends at the last vessel. It
    does not trace pipes, so the text says an engineer must confirm it. Trace the lines if recycles matter."""
    def names(group: list[str]) -> str:
        kind = tags[group[0]]["description"].lower()
        if len(group) == 1:
            return f"{kind} {group[0]}"
        return f"{kind}s {', '.join(group[:-1])} and {group[-1]} in parallel"
    fluid = sorted((t for t, v in tags.items() if v["category"] in ("Equipment", "Valve")), key=lambda t: (tags[t]["at"], t))
    equipment = [t for t in fluid if tags[t]["category"] == "Equipment"]
    if len(equipment) < 2:
        return ""
    end = equipment[-1]
    main = [t for t in fluid if tags[t]["at"][0] <= tags[end]["at"][0] and t != end] + [end]
    groups: list[list[str]] = []
    for t in main:
        (x, y), last = tags[t]["at"], groups[-1] if groups else None
        if last and tags[last[0]]["description"] == tags[t]["description"] and x - tags[last[0]]["at"][0] <= 2 and abs(y - tags[last[0]]["at"][1]) > 4:
            last.append(t)
        else:
            groups.append([t])
    text = "Main line: " + ", then ".join(names(sorted(g)) for g in groups) + "."
    # Each printed destination ("TO FLARE HEADER") belongs to the valve nearest to it in height.
    out, to = [t for t in fluid if t not in main], {}
    pairs = sorted((abs(at[1] - tags[t]["at"][1]), t, name) for name, at in labels.items() if name.startswith("TO ") for t in out)
    for gap, t, name in pairs:
        if gap <= 5 and t not in to and name not in to.values():
            to[t] = name
    if out:
        text += f"\nLeaving {end}: " + "; ".join(f"{names([t])} {to[t].lower()}" if t in to else f"{names([t])}, no destination found" for t in out) + "."
    loops = []
    for t in tags:  # ISA-5.1: FT-101 measures, FIC-101 controls, FCV-101 acts
        if m := re.fullmatch(r"([FLPT])IC-(\w+)", t):
            valve = next((v for v in (f"{m[1]}CV-{m[2]}", f"{m[1]}V-{m[2]}") if v in tags), None)
            sensor = f"{m[1]}T-{m[2]}"
            if valve:
                loops.append(f"{t} controls {MEASURED[m[1]].lower()} with {valve}" + (f", measured by {sensor}" if sensor in tags else ""))
    if loops:
        text += "\nControl loops: " + "; ".join(sorted(loops)) + "."
    return text + "\nThis order comes from the positions on the sheet. A process engineer must confirm it against the drawing."


def drawing_tags(img: Image.Image) -> tuple[dict[str, dict], dict[str, tuple[int, int]]]:
    """OCR each tile at full resolution. Returns the tags, and the words printed beside them such as "TO FLARE HEADER",
    with where they are in percent from the left and from the top."""
    found: dict[str, dict] = {}
    labels: dict[str, tuple[int, int]] = {}
    for name, (left, top), crop in tile(img):
        gray = np.asarray(crop.convert("L"))
        for ln in join_bubbles(_run(crop)):
            at = (round(100 * (left + (ln.x0 + ln.x1) / 2) / img.width), round(100 * (top + ln.yc) / img.height))
            # A label may be read in one piece with the tag beside it ("PCV-101 TO FLARE HEADER"), or without its spaces.
            words = TAG.sub(" ", _respace(gray, ln).text if re.search(r"[A-Z]{4}", ln.text) else ln.text).strip()
            if ln.conf > 0.7 and re.fullmatch(r"[A-Z]{2,}(?: ?[A-Z]{2,})+", words):
                labels.setdefault(words, at)
            for tag, prefix in find_tags(ln.text):
                category, desc = classify_tag(prefix)
                if tag not in found or ln.conf > found[tag]["conf"]:
                    found[tag] = {"tag": tag, "category": category, "description": desc, "grid": name, "at": at,
                                  "conf": round(ln.conf, 2)}
    return found, labels
