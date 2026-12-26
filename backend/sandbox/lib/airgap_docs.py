"""Helpers available to agent-written scripts: `from airgap_docs import approval_note, calc_sheet, board_brief`.

They fix house style so the model only has to supply content.
"""
from __future__ import annotations

import datetime as _dt
import json
import math
import os
import re
from pathlib import Path

NAVY, RED, AMBER, GREEN = "1F3A5F", "F8D7DA", "FFF0C9", "DDF0DF"
ORG, ORG_SHORT = os.environ.get("ORG", "ORGANISATION"), os.environ.get("ORG_SHORT", "ORG")  # from config/workspace.yaml


def _shade_for(text) -> str | None:
    t = str(text).lower()
    if re.search(r"\b(critical|violation|reject|fail(ed)?|below|overdue|high|non-compliant|exceeds?)\b", t):
        return RED
    if re.search(r"\b(major|medium|warning|monitor|marginal|action required)\b", t):
        return AMBER
    if re.search(r"\b(ok|acceptable|pass(ed)?|low|compliant|normal|within)\b", t):
        return GREEN
    return None


def _table_data(rows) -> tuple[list[str], list[list[str]]]:
    """Accept a list of dicts, or a list of lists whose first row is the header."""
    if not rows:
        return [], []
    if isinstance(rows[0], dict):
        head = list(dict.fromkeys(k for r in rows for k in r))
        return head, [[str(r.get(h, "")) for h in head] for r in rows]
    if isinstance(rows[0], (list, tuple)):
        return [str(c) for c in rows[0]], [[str(c) for c in r] for r in rows[1:]]
    return ["Finding"], [[str(r)] for r in rows]


def _crosscheck() -> dict:
    """What the workbench calculated and read itself: findings, required actions, report details, handwritten remarks."""
    file = Path(".crosscheck.json")
    facts = json.loads(file.read_text()) if file.is_file() else {}
    return facts if facts.get("findings") else {}


def _others(items, facts) -> list:
    """The model's own entries, without those about items the cross-check already covers."""
    tags = {t for r in facts["findings"] for t in re.findall(r"[A-Z]{1,4}-\d{2,4}", r["Location"])}
    return [x for x in items or [] if not any(t in str(x) for t in tags)]


def _new_advice(items, facts) -> list:
    """The model's recommendations that add something. One made of the same words as the quoted clauses is a loose copy of them."""
    words = lambda s: {w[:6] for w in re.findall(r"[a-z]{4,}", str(s).lower())}  # noqa: E731
    covered = words(" ".join([*(a["text"] for a in facts["actions"]), *(f"{r['Observation']} {r['SOP limit']}" for r in facts["findings"])]))
    return [x for x in _others(items, facts) if len(words(x) & covered) * 2 <= len(words(x))]


def _references(references) -> list[str]:
    """One line per document, with its pages, however often the model listed it."""
    pages: dict[str, list[int]] = {}
    for r in references:
        name, *rest = re.split(r",?\s*\bp(?:age)?\.?\s*(?=\d)", re.sub(r"^\s*(CITE AS:?\s*)", "", str(r)), maxsplit=1)
        pages.setdefault(name.strip(" ,"), []).extend(int(m[0]) for x in rest if (m := re.match(r"\d+", x)))
    return [n + (f" (p. {', '.join(map(str, sorted(set(p))))})" if p else "") for n, p in pages.items() if n]


def approval_note(path, subject, background, findings=(), recommendations=(), references=(), justification="",
                  ref_no=None, department="Inspection & Maintenance", to="Competent Authority",
                  financial_implication="To be assessed by the Finance concurrence desk", date=None):
    """Write a formal approval note (.docx).

    background, justification: str (blank line starts a new paragraph)
    findings, recommendations: readings outside limits and the actions they require are added automatically from the
        cross-check. Give only other observations, as dicts with the same keys, e.g.
        {"Location": "CML-07", "Observation": "...", "SOP limit": "...", "Status": "Critical", "Reference": "SOP-..., p.2"}
    recommendations, references: list of str
    """
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt, RGBColor

    facts = _crosscheck()
    if facts:
        exact = facts["findings"]
        findings = exact + [{k: r.get(k, "") for k in exact[0]} for r in _others(findings, facts) if isinstance(r, dict) and set(r) & set(exact[0])]
        recommendations = [f"{a['text'].rstrip('.')} ({a['clause']})." for a in facts["actions"]] + _new_advice(recommendations, facts)
        cited = list(dict.fromkeys(a["clause"].split()[0] for a in facts["actions"]))
        references = [*references, *(d for d in cited if d not in " ".join(map(str, references)))]
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2.2)
    sec.top_margin = sec.bottom_margin = Cm(2)
    base = doc.styles["Normal"]
    base.font.name, base.font.size = "Calibri", Pt(11)
    base.paragraph_format.space_after = Pt(6)

    def shade(cell, colour):
        el = OxmlElement("w:shd")
        el.set(qn("w:val"), "clear")
        el.set(qn("w:fill"), colour)
        cell._tc.get_or_add_tcPr().append(el)

    def heading(text):
        p = doc.add_heading(text, 2)
        p.runs[0].font.color.rgb = RGBColor.from_string(NAVY)
        p.runs[0].font.name = "Calibri"
        p.runs[0].font.size = Pt(12.5)

    def paras(text):
        for block in str(text).split("\n\n"):
            if block.strip():
                doc.add_paragraph(block.strip())

    def fill(cell, text, bold=False, white=False, size=9.5):
        run = cell.paragraphs[0].add_run(str(text))
        run.bold, run.font.size = bold, Pt(size)
        if white:
            run.font.color.rgb = RGBColor(255, 255, 255)

    for text, size in ((ORG, 14), ("NOTE FOR APPROVAL", 12)):
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(text)
        r.bold, r.font.size, r.font.color.rgb = True, Pt(size), RGBColor.from_string(NAVY)
    date = date or _dt.date.today().strftime("%d %B %Y")
    meta = doc.add_table(rows=0, cols=2, style="Table Grid")
    for k, v in (("Ref. No.", ref_no or f"{ORG_SHORT}/{department.split()[0].upper()[:4]}/{_dt.date.today():%Y}/DRAFT"),
                 ("Date", date), ("Department", department), ("To", to), ("Subject", subject)):
        cells = meta.add_row().cells
        cells[0].width, cells[1].width = Cm(3.5), Cm(13.1)
        fill(cells[0], k, bold=True, size=10.5)
        fill(cells[1], v, size=10.5, bold=k == "Subject")
        shade(cells[0], "E8EDF3")

    heading("1. Background")
    paras(background)
    if facts:
        items = list(dict.fromkeys(re.split(r", ", r["Location"])[0] for r in facts["findings"]))
        source = f"Source: {', '.join(facts['source'])}. " if facts["source"] else ""
        paras(f"{source}{len(facts['findings'])} readings are outside their limits, on {', '.join(items)}.")
        if facts["remarks"]:
            paras(f"Handwritten remarks, as read from the scan: \u201c{facts['remarks']}\u201d")
    heading("2. Findings")
    head, body = _table_data(findings)
    if head:
        t = doc.add_table(rows=1, cols=len(head), style="Table Grid")
        for c, h in zip(t.rows[0].cells, head):
            fill(c, h, bold=True, white=True)
            shade(c, NAVY)
        t.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        for r in body:
            row = t.add_row()
            row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
            for c, h, v in zip(row.cells, head, r):
                fill(c, v)
                if h.lower() in ("status", "severity", "compliance", "result") and (col := _shade_for(v)):
                    shade(c, col)
        doc.add_paragraph()
    n = 3
    if justification:
        heading(f"{n}. Justification")
        paras(justification)
        n += 1
    heading(f"{n}. Recommendations")
    for r in recommendations:
        doc.add_paragraph(re.sub(r"^\s*\d+[.)]\s*", "", str(r)), style="List Number")
    heading(f"{n + 1}. Financial implication")
    paras(financial_implication)
    heading(f"{n + 2}. References")
    for r in _references(references):
        doc.add_paragraph(r, style="List Bullet")
    heading(f"{n + 3}. Approval")
    doc.add_paragraph("Submitted for approval of the recommendations above.")
    for clause in facts.get("sign", []):
        doc.add_paragraph(clause)
    heads = list(dict.fromkeys(re.findall(r"Head of [A-Z]\w+", " ".join(facts.get("sign", [])))))
    roles = ("Prepared by", "Reviewed by", *([f"Approved by {h}" for h in heads] or ["Approved by"]))
    sign = doc.add_table(rows=2, cols=len(roles), style="Table Grid")
    for i, role in enumerate(roles):
        fill(sign.rows[0].cells[i], role, bold=True)
        shade(sign.rows[0].cells[i], "E8EDF3")
        fill(sign.rows[1].cells[i], "\n\nName:\nDate:" if "Head" in role else "\n\nName:\nDesignation:\nDate:")
    foot = sec.footer.paragraphs[0]
    r = foot.add_run("Draft prepared with on-premise AI assistance. Not valid until reviewed and signed by the competent authority.")
    r.italic, r.font.size = True, Pt(8)
    doc.save(path)
    print(f"Saved {path}")


_FUNCS = {"PI": lambda: math.pi, "SQRT": math.sqrt, "LOG10": math.log10, "LN": math.log, "EXP": math.exp,
          "ABS": abs, "MIN": min, "MAX": max, "SIN": math.sin, "COS": math.cos, "TAN": math.tan,
          "POWER": pow, "ROUND": round, "IF": lambda c, a, b: a if c else b}
_NAME = re.compile(r"(?<![\w.])[A-Za-z_]\w*")
_QUOTED = re.compile(r'("[^"]*")')


def _outside_quotes(formula: str, fn) -> str:
    return "".join(part if part.startswith('"') else fn(part) for part in _QUOTED.split(formula))


def _check_formula(f: str) -> None:
    # Excel and Python disagree on these two, so require brackets instead of guessing.
    if re.search(r"\^[^()+\-*/,<>=]*\^", f) or re.search(r"(^|[(,=<>*/+\-^])\s*-\s*[\w.]+\s*\^", f):
        raise ValueError(f"Add parentheses to make the powers in {f!r} unambiguous")


def _evaluate(f: str, env: dict) -> float:
    py = _outside_quotes(f, lambda s: re.sub(r"(?<![<>=!])=(?!=)", "==", s.replace("<>", "!=")).replace("^", "**"))
    return eval(py, {"__builtins__": {}}, {**_FUNCS, **env})  # already inside the sandbox


def calc_sheet(path, title, inputs, columns, notes=(), chart=None, chart_path=None, check=None):
    """Write a calculation workbook (.xlsx) with LIVE formulas and return the results as a DataFrame.

    inputs:  {"rho": (860, "kg/m3", "Crude density"), ...}
    columns: list of (symbol, "Header (unit)", values_or_formula). The first is a list of numbers, the rest are
             Excel formulas as text that use input symbols and earlier column symbols:
             [("Q", "Flow (m3/h)", [100, 200]), ("v", "Velocity (m/s)", "(Q/3600)/(PI()*D^2/4)")]
    check:   {"Q": 500, "D": 0.3} adds a sheet that repeats the same formulas for a design guide's check case
    chart:   ("Q", "dP") adds a native Excel chart; chart_path also saves it as .png
    Every formula is evaluated here too, so the returned DataFrame matches what Excel shows.
    """
    import pandas as pd
    import xlsxwriter
    from xlsxwriter.utility import xl_rowcol_to_cell

    wb = xlsxwriter.Workbook(path)
    f = {k: wb.add_format(v) for k, v in {
        "title": {"bold": True, "font_size": 15, "font_color": f"#{NAVY}"},
        "head": {"bold": True, "font_color": "white", "bg_color": f"#{NAVY}", "border": 1, "text_wrap": True, "valign": "vcenter"},
        "input": {"font_color": "#0000FF", "bg_color": "#FFFBE6", "border": 1, "num_format": "General"},
        "cell": {"border": 1}, "num": {"border": 1, "num_format": "#,##0.0000"},
        "big": {"border": 1, "num_format": "#,##0.00"}, "sci": {"border": 1, "num_format": "0.000E+00"},
        "note": {"italic": True, "font_color": "#555555"}}.items()}

    def table(name, heading, inputs, columns):
        ws = wb.add_worksheet(name)
        ws.write(0, 0, heading, f["title"])
        ws.write(1, 0, "Blue cells are inputs. Change them and every result recalculates.", f["note"])
        for c, h in enumerate(("Symbol", "Value", "Unit", "Description")):
            ws.write(3, c, h, f["head"])
        refs, env, row = {}, {}, 4
        for sym, spec in inputs.items():
            value, unit, desc = (tuple(spec) + ("", ""))[:3] if isinstance(spec, (list, tuple)) else (spec, "", "")
            ws.write(row, 0, sym, f["cell"])
            ws.write(row, 1, value, f["input"])
            ws.write(row, 2, unit, f["cell"])
            ws.write(row, 3, desc, f["cell"])
            refs[sym], env[sym] = xl_rowcol_to_cell(row, 1, True, True), value
            row += 1
        top = row + 1
        n = next((len(list(v)) for _, _, v in columns if not isinstance(v, str)), 0)
        if not n:
            raise ValueError("The first column must be a list of numbers")
        names, problems = set(refs), []
        for sym, _, spec in columns:  # report every missing name at once, not one per attempt
            if isinstance(spec, str):
                _check_formula(bare := _QUOTED.sub("0", spec.lstrip("=")))
                if unknown := sorted({m for m in _NAME.findall(bare)} - names - set(_FUNCS)):
                    problems.append(f"column {sym!r} uses unknown {unknown}")
            names.add(sym)
        if problems:
            raise ValueError("; ".join(problems) + f". Add constants such as these to inputs={{...}}, or define the column earlier. "
                             f"Known inputs: {sorted(refs)}; functions: {sorted(_FUNCS)}")
        ws.set_row(top, 32)
        data: dict[str, list] = {}
        col_of: dict[str, int] = {}
        for c, (sym, header, spec) in enumerate(columns):
            ws.write(top, c, header, f["head"])
            if isinstance(spec, str):
                spec = spec.lstrip("=")
                values = [_evaluate(spec, {**env, **{s: data[s][i] for s in col_of}}) for i in range(n)]
            else:
                values = [float(v) for v in spec]
            big = max((abs(v) for v in values if not isinstance(v, str)), default=0)
            fmt = f["sci"] if 0 < big < 0.001 or big >= 1e7 else f["big"] if big >= 100 else f["num"]
            for i, v in enumerate(values):
                r = top + 1 + i
                if isinstance(spec, str):
                    text = _outside_quotes(spec, lambda s: _NAME.sub(lambda m: refs.get(m[0]) or (  # noqa: B023
                        xl_rowcol_to_cell(r, col_of[m[0]], False, True) if m[0] in col_of else m[0]), s))  # noqa: B023
                    ws.write_formula(r, c, "=" + text, fmt, v)
                else:
                    ws.write_number(r, c, v, f["input"])
            data[sym], col_of[sym] = values, c
        ws.set_column(0, max(3, len(columns) - 1), 17)
        return data, col_of, top, n

    data, col_of, top, n = table("Calculation", title, inputs, columns)
    if check:
        first, header, values = columns[0]
        given = {k: (check.get(k, v[0]), *v[1:]) if isinstance(v, (list, tuple)) else check.get(k, v) for k, v in inputs.items()}
        table("Check case", "Check case from the design guide", given, [(first, header, [check.get(first, values[0])]), *columns[1:]])
    basis = wb.add_worksheet("Basis")
    basis.set_column(0, 0, 24)
    basis.set_column(1, 1, 95)
    basis.write_row(0, 0, ("Quantity", "Formula / note"), f["head"])
    r = 1
    for sym, header, spec in columns:
        basis.write_string(r, 0, f"{sym}: {header}")
        basis.write_string(r, 1, spec if isinstance(spec, str) else "given")
        r += 1
    for note in notes:
        basis.write_string(r, 0, "Note")
        basis.write_string(r, 1, str(note))
        r += 1
    df = pd.DataFrame(data)
    if chart:
        x, y = chart
        names = {s: h for s, h, _ in columns}
        ch = wb.add_chart({"type": "scatter", "subtype": "smooth_with_markers"})
        rng = lambda s: ["Calculation", top + 1, col_of[s], top + n, col_of[s]]  # noqa: E731
        ch.add_series({"name": names[y], "categories": rng(x), "values": rng(y), "line": {"color": f"#{NAVY}"}})
        ch.set_title({"name": title, "name_font": {"size": 11}})
        ch.set_x_axis({"name": names[x]})
        ch.set_y_axis({"name": names[y]})
        ch.set_legend({"none": True})
        wb.get_worksheet_by_name("Calculation").insert_chart(top + n + 2, 0, ch, {"x_scale": 1.3, "y_scale": 1.2})
        if chart_path:
            import matplotlib.pyplot as plt
            fig, ax = plt.subplots(figsize=(8, 4.8), dpi=160)
            ax.plot(df[x], df[y], marker="o", color=f"#{NAVY}")
            ax.set(title=title, xlabel=names[x], ylabel=names[y])
            ax.grid(alpha=0.3)
            fig.tight_layout()
            fig.savefig(chart_path)
            print(f"Saved {chart_path}")
    wb.close()
    print(f"Saved {path}")
    print(df.to_string(index=False, float_format=lambda v: f"{v:.5g}"))
    first = columns[0]
    for sym, header, _ in columns:
        for value in dict.fromkeys(v for v in data[sym] if isinstance(v, str)):
            at = [q for q, v in zip(data[first[0]], data[sym]) if v == value]
            print(f"{header} is {value!r} for {first[1]} from {min(at):g} to {max(at):g}")
    return df


def board_brief(path, title, slides, subtitle=""):
    """Write a board brief (.pptx).

    slides: list of {"title": str, "bullets": [str], "table": [[...header], [...row]], "image": "chart.png", "notes": str}
    (all but title optional; use a table or an image on a slide, not both)
    """
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Inches, Pt

    facts = _crosscheck()
    if facts:
        exact = [["Where", "Reading", "Clause", "Status"]] + [[r["Location"], r["Observation"], r["Reference"], r["Status"]] for r in facts["findings"]]
        # The model's slides explain. A slide that only repeats the findings is replaced by the exact table.
        kept = [{k: v for k, v in s.items() if k != "table"} for s in slides]
        for s in kept:  # a rating or an action in the model's own words would contradict the clauses quoted beside it
            if re.search(r"risk|consequence", s["title"], re.I) and re.search(r"decision|recommend|action", s["title"], re.I):
                s["title"] = "Risk"  # "Risk and recommendations": the actions get their own slides below, the risk must stay
            wrong = [b for b in s.get("bullets") or [] if re.search(r"\b(high|medium|low)[- ]risk\b|\brequire[sd]?\b|\bshall\b|\bmust\b", b, re.I)]
            if wrong and re.search(r"risk|consequence", s["title"], re.I):
                raise ValueError(f"Slide {s['title']!r} gives risk ratings or required actions: {wrong}. Actions are added automatically and the "
                                 "procedures give no risk ratings. Say only what could happen if nothing is done, one bullet per item.")
        kept = [s for s in kept if s.get("bullets") and not re.search(r"decision|recommend|action", s["title"], re.I)
                and (re.search(r"risk|consequence", s["title"], re.I) or len(_others(s["bullets"], facts)) * 2 >= len(s["bullets"]))]
        now, later = ([f"{a['text'].rstrip('.')} ({a['clause']})" for a in facts["actions"] if a["before_restart"] is b] for b in (True, False))
        slides = [{"title": f"{len(exact) - 1} readings are outside their limits", "table": exact}, *kept,
                  {"title": "Decisions needed before restart", "bullets": now or ["No finding blocks the restart."]},
                  *([{"title": "Work to approve and schedule", "bullets": later}] if later else [])]
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    navy = RGBColor.from_string(NAVY)

    def text(slide, value, x, y, w, h, size, bold=False, colour=navy):
        tf = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)).text_frame
        tf.word_wrap = True
        for i, item in enumerate(value if isinstance(value, (list, tuple)) else [value]):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            p.text, p.space_after = str(item), Pt(10)
            p.font.size, p.font.bold, p.font.color.rgb = Pt(size), bold, colour

    cover = prs.slides.add_slide(prs.slide_layouts[6])
    cover.background.fill.solid()
    cover.background.fill.fore_color.rgb = navy
    white = RGBColor(255, 255, 255)
    text(cover, ORG, 0.9, 0.8, 11.5, 0.6, 16, colour=white)
    text(cover, title, 0.9, 2.6, 11.5, 1.6, 40, True, white)
    text(cover, subtitle or _dt.date.today().strftime("%d %B %Y"), 0.9, 4.6, 11.5, 0.8, 20, colour=white)
    for s in slides:
        sl = prs.slides.add_slide(prs.slide_layouts[6])
        text(sl, s["title"], 0.7, 0.45, 12, 0.9, 28, True)
        if s.get("image") and not Path(s["image"]).is_file():
            print(f"Left out {s['image']}: there is no such file")
            s = {**s, "image": None}
        side = bool(s.get("image") or s.get("table"))
        bullets = [f"•  {b}" for b in s.get("bullets", [])]
        if bullets:
            text(sl, bullets, 0.7, 1.6, 5.4 if side else 11.8, 5, 18 if len(bullets) < 6 else 15, colour=RGBColor(40, 40, 40))
        x, w = (6.5, 6.2) if bullets else (0.7, 11.9)
        if s.get("table"):
            head, body = _table_data(s["table"])
            tb = sl.shapes.add_table(len(body) + 1, len(head), Inches(x), Inches(1.7), Inches(w), Inches(0.4 * (len(body) + 1))).table
            for r, cells in enumerate([head, *body]):
                for c, v in enumerate(cells[:len(head)]):
                    tb.cell(r, c).text = v
                    tb.cell(r, c).text_frame.paragraphs[0].font.size = Pt(13 if len(body) < 6 else 11)
                    if r and (colour := _shade_for(v) if head[c].lower() == "status" else None):
                        tb.cell(r, c).fill.solid()
                        tb.cell(r, c).fill.fore_color.rgb = RGBColor.from_string(colour)
            if [h.lower() for h in head] == ["where", "reading", "clause", "status"]:
                for c, share in enumerate((0.24, 0.42, 0.2, 0.14)):
                    tb.columns[c].width = Inches(w * share)
        elif s.get("image"):
            sl.shapes.add_picture(s["image"], Inches(x), Inches(1.7), width=Inches(w))
        if s.get("notes"):
            sl.notes_slide.notes_text_frame.text = str(s["notes"])
    prs.save(path)
    print(f"Saved {path} ({len(slides) + 1} slides)")
