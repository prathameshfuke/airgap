"""Create synthetic demo assets in demo_data/ and index the SOPs. Run: python -m scripts.seed_demo_data [--no-index]

Everything here is invented for demonstration, the company included.
"""
from __future__ import annotations

import math
import random
import shutil
import sys

import cv2
import numpy as np
import pymupdf as fitz
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from backend import settings

OUT = settings.DEMO
SOPS = {
    "SOP-MNT-014_Pressure_Vessel_Maintenance.pdf": ("SOP-MNT-014 Pressure Vessel Inspection and Maintenance", [
        [("1 Purpose and scope", "This procedure sets inspection intervals, acceptance limits and mandatory actions for unfired pressure vessels in process service. It applies to all vessels listed in the static equipment register."),
         ("2 Definitions", "Minimum required thickness (t-min) is the calculated thickness for the design pressure and temperature. Condition Monitoring Location (CML) is a fixed point where wall thickness is measured. Remaining life = (measured thickness - t-min) / corrosion rate."),
         ("3 Wall thickness acceptance", "3.1 Any CML reading below t-min is a CRITICAL finding. The vessel shall not be returned to service until it is repaired or a Level 2 Fitness-For-Service assessment to API 579 is approved.\n3.2 A reading above t-min by less than 1.0 mm is a MAJOR finding and shall be re-measured within 3 months.\n3.3 Readings shall be taken with a calibrated ultrasonic gauge. Any reading below t-min shall be confirmed by a second reading.")],
        [("4 Corrosion rate limits", "4.1 The acceptable corrosion rate is 0.25 mm/year or less.\n4.2 A rate above 0.25 mm/year is a MAJOR finding and requires a corrosion investigation within 30 days.\n4.3 A rate above 0.40 mm/year is a CRITICAL finding and requires review by the Corrosion Cell before restart."),
         ("5 Remaining life and next inspection", "5.1 The next internal inspection shall be no later than half the remaining life or 10 years, whichever is less.\n5.2 Remaining life below 4 years requires a repair or replacement proposal in the next shutdown plan."),
         ("6 Pitting and weld defects", "6.1 Isolated pits deeper than 3.0 mm shall be weld-repaired under an approved procedure.\n6.2 Any crack-like indication is CRITICAL regardless of size.")],
        [("7 Pressure safety valves", "7.1 Safety valves protecting a vessel shall be tested at intervals not exceeding 24 months.\n7.2 An overdue safety valve is a CRITICAL finding. The vessel shall not be restarted until the valve is tested and tagged."),
         ("8 Repair and return to service", "8.1 Weld build-up or insert plate repair requires an approved WPS, qualified welders and 100 percent radiography of the repair.\n8.2 A hydrostatic test at 1.3 times design pressure is required after any repair to the pressure boundary.\n8.3 Return to service needs an Approval Note signed by the Head of Inspection and the Head of Maintenance, prepared as per SOP-ADM-003.")]]),
    "SOP-ADM-003_Approval_Notes.pdf": ("SOP-ADM-003 Preparation of Approval Notes", [
        [("1 Purpose", "This procedure sets the format of notes submitted for approval so that decisions can be taken on a single reading."),
         ("2 Mandatory sections", "Every note shall contain: reference number, date, department, subject, background, findings, justification, recommendations, financial implication, references and approval block."),
         ("3 Drafting rules", "3.1 Findings shall be given in a table showing the observed value, the limit and the clause that sets the limit.\n3.2 Recommendations shall be numbered, specific and carry a target date or trigger.\n3.3 Where cost is not yet known the note shall say so and name the concurring desk.")],
        [("4 Routing", "4.1 Safety-critical repairs are approved by the Head of Inspection and the Head of Maintenance jointly.\n4.2 Notes with cost above Rs 25 lakh also need Finance concurrence before approval.")]]),
    "GDL-PRC-021_Liquid_Line_Hydraulics.pdf": ("GDL-PRC-021 Hydraulic Design Guide for Liquid Lines", [
        [("1 Method", "Pressure drop in liquid lines shall be calculated with the Darcy-Weisbach equation. dP = f (L/D) (rho v^2 / 2), with v the mean velocity Q/A.\nReynolds number Re = rho v D / mu.\nFor turbulent flow (Re above 4000) the Darcy friction factor is taken from Swamee-Jain: f = 0.25 / (log10(e/(3.7 D) + 5.74/Re^0.9))^2.\nFor laminar flow (Re below 2100) f = 64/Re."),
         ("2 Default fluid and pipe data", "2.1 Crude oil at 40 C: density 860 kg/m3, dynamic viscosity 0.010 Pa.s, unless an assay is available.\n2.2 New carbon steel pipe roughness: 0.046 mm.\n2.3 12 inch schedule 40 pipe: outside diameter 323.8 mm, wall 10.31 mm, inside diameter 303.2 mm.\n2.4 Report pressure drop per 1000 m of straight pipe when the length is not given."),
         ("3 Velocity limits", "3.1 Recommended velocity for crude in pump discharge lines is 1.0 to 3.0 m/s.\n3.2 Velocity below 0.9 m/s allows water and sediment to settle and shall be flagged."),
         ("4 Check case", "4.1 Every calculation sheet shall reproduce this case within 2 percent: 12 inch schedule 40, crude at 40 C, 500 m3/h, 1000 m of pipe gives v = 1.92 m/s, Re = 50200, f = 0.0214 and dP = 1.12 bar.")]]),
    "SOP-OPS-022_Crude_Charge_Pumps.pdf": ("SOP-OPS-022 Operation of Crude Charge Pumps", [
        [("1 Scope", "This procedure covers start-up, changeover and shutdown of the crude charge pumps P-101A and P-101B."),
         ("2 Start-up", "2.1 Confirm the suction valve is fully open and the strainer differential pressure is below 0.3 bar.\n2.2 Start against a closed discharge valve and open it slowly once discharge pressure is steady.\n2.3 Minimum continuous flow is 90 m3/h."),
         ("3 Trip and alarm limits", "3.1 Bearing temperature alarm at 80 C, trip at 95 C.\n3.2 Vibration alarm at 4.5 mm/s, trip at 7.1 mm/s RMS.")]]),
}


def make_sops() -> None:
    folder = OUT / "sops"
    folder.mkdir(parents=True, exist_ok=True)
    for name, (title, pages) in SOPS.items():
        doc = fitz.open()
        for n, sections in enumerate(pages, 1):
            page = doc.new_page()
            y = 60
            page.insert_text((60, y), title if n == 1 else f"{title} (continued)", fontsize=15 if n == 1 else 10, fontname="hebo")
            page.insert_text((60, y + 18), "Synthetic document for demonstration", fontsize=9, fontname="heit")
            y += 50
            for head, body in sections:
                page.insert_text((60, y), head, fontsize=12, fontname="hebo")
                y += 10
                for para in body.split("\n"):
                    lines = max(1, math.ceil(fitz.get_text_length(para, fontsize=10.5) / 455))
                    page.insert_textbox(fitz.Rect(60, y, 535, y + 16 * lines + 14), para, fontsize=10.5, fontname="helv")
                    y += 15 * lines + 8
                y += 18
            page.insert_text((60, 810), f"{name.split('_')[0]}   Rev 4   Page {n} of {len(pages)}", fontsize=8, fontname="helv")
        doc.save(folder / name)


def _font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    import matplotlib
    from pathlib import Path
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return ImageFont.truetype(str(Path(matplotlib.get_data_path()) / "fonts" / "ttf" / name), size)


def _scan(img: Image.Image, angle: float, seed: int) -> Image.Image:
    """Make a clean page look like a tired office scan."""
    rng = np.random.default_rng(seed)
    img = img.rotate(angle, expand=False, fillcolor=(250, 249, 245), resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(0.7))
    a = np.asarray(img).astype(np.float32)
    h, w = a.shape[:2]
    shade = 1 - 0.10 * np.linspace(0, 1, w)[None, :, None] * np.linspace(0.3, 1, h)[:, None, None]
    a = a * shade + rng.normal(0, 6, a.shape)
    for _ in range(260):
        y, x = rng.integers(0, h - 3), rng.integers(0, w - 3)
        a[y:y + 2, x:x + 2] = rng.integers(60, 150)
    return Image.fromarray(a.clip(0, 255).astype(np.uint8))


def _handwrite(img: Image.Image, lines: list[str], x: int, y: int) -> Image.Image:
    """Pen-like script with uneven baseline, drawn with OpenCV's stroke font."""
    a, rnd = np.asarray(img).copy(), random.Random(7)
    for i, line in enumerate(lines):
        cx = x + rnd.randint(-8, 8)
        for word in line.split(" "):
            cy = y + i * 62 + rnd.randint(-5, 5)
            scale = 1.45 + rnd.uniform(-0.06, 0.06)
            cv2.putText(a, word, (cx, cy), cv2.FONT_HERSHEY_SCRIPT_SIMPLEX, scale, (28, 42, 130), 3, cv2.LINE_AA)
            cx += cv2.getTextSize(word, cv2.FONT_HERSHEY_SCRIPT_SIMPLEX, scale, 3)[0][0] + 26
    return Image.fromarray(a)


READINGS = [  # location, nominal, Nov 2022, Nov 2026
    ("CML-01", "Top head", 16.0, 14.9, 14.5), ("CML-02", "Top head", 16.0, 14.8, 14.4),
    ("CML-03", "Shell, course 1", 16.0, 13.4, 12.6), ("CML-04", "Shell, course 1", 16.0, 13.6, 12.9),
    ("CML-05", "Shell, course 2", 16.0, 13.1, 12.3), ("CML-06", "Shell, course 2", 16.0, 12.6, 11.4),
    ("CML-07", "Bottom shell, 6 o'clock", 16.0, 12.1, 10.4), ("CML-08", "Bottom head", 16.0, 13.0, 12.2),
]
T_MIN = 10.8


def make_report() -> None:
    W, H = 1654, 2339  # A4 at 200 dpi
    pages = []
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    d.text((120, 110), "PRESSURE VESSEL INSPECTION REPORT", font=_font(42, True), fill="black")
    d.text((120, 170), "Synthetic report for demonstration", font=_font(22), fill="black")
    y = 230
    for k, v in (("Equipment tag", "PV-104"), ("Service", "Desalted crude surge vessel"), ("Report no.", "INS/2026/PV-104/11"),
                 ("Inspection date", "12 November 2026"), ("Previous inspection", "14 November 2022"), ("Design pressure", "14.0 bar(g)"),
                 ("Design temperature", "150 C"), ("Material", "SA-516 Gr. 70, inside diameter 1800 mm"),
                 ("Minimum required thickness (t-min)", f"{T_MIN} mm")):
        d.text((120, y), k, font=_font(26, True), fill="black")
        d.text((720, y), v, font=_font(26), fill="black")
        y += 46
    y += 30
    d.text((120, y), "1. Ultrasonic thickness readings (mm)", font=_font(30, True), fill="black")
    y += 60
    xs = [120, 300, 760, 940, 1140, 1340, 1530]
    head = ["CML", "Location", "Nominal", "Nov 2022", "Nov 2026", "mm/year"]
    rows = [head] + [[c, loc, f"{n:.1f}", f"{a:.1f}", f"{b:.1f}", f"{(a - b) / 4:.3f}"] for c, loc, n, a, b in READINGS]
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            d.text((xs[c] + 12, y + 12), cell, font=_font(24, r == 0), fill="black")
        d.line((xs[0], y, xs[-1], y), fill="black", width=2)
        y += 54
    d.line((xs[0], y, xs[-1], y), fill="black", width=2)
    for x in xs:
        d.line((x, y - 54 * len(rows), x, y), fill="black", width=2)
    y += 60
    d.text((120, y), "Inspector remarks (handwritten)", font=_font(26, True), fill="black")
    img = _handwrite(img, ["CML-07 rechecked twice, lowest 10.4 mm.", "Below t-min. Do not restart", "before weld repair.   R. Shenoy 12/11/26"], 150, y + 110)
    pages.append(_scan(img, 1.3, 1))

    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    d.text((120, 110), "PV-104 INSPECTION REPORT, PAGE 2", font=_font(34, True), fill="black")
    y = 200
    for head_, body in (("2. Internal visual inspection", ["Localised pitting on bottom shell near CML-07, maximum pit depth 3.4 mm.",
                                                        "Remaining internal surface shows light uniform corrosion.", "No crack-like indications found by wet fluorescent MPI on all nozzle welds."]),
                        ("3. Safety valve", ["Relief valve PSV-104 set pressure 14.0 bar(g).", "Last bench test: 03 June 2024. Test certificate not renewed since."]),
                        ("4. External condition", ["Insulation damaged over 2 m2 on the north side. No corrosion under insulation seen.",
                                                   "Foundation bolts and earthing found in order."])):
        d.text((120, y), head_, font=_font(30, True), fill="black")
        y += 58
        for line in body:
            d.text((150, y), line, font=_font(25), fill="black")
            y += 44
        y += 36
    d.text((120, y + 30), "Inspected by: R. Shenoy (fictional), Inspection Engineer", font=_font(25), fill="black")
    pages.append(_scan(img, -0.9, 2))
    doc = fitz.open()
    for p in pages:
        import io
        buf = io.BytesIO()
        p.save(buf, "JPEG", quality=72)
        page = doc.new_page(width=595, height=842)
        page.insert_image(page.rect, stream=buf.getvalue())
    doc.save(OUT / "PV-104_Inspection_Report_scan.pdf")


def make_pid() -> None:
    img = Image.new("RGB", (4200, 2600), "white")
    d = ImageDraw.Draw(img)
    F, S = _font(34, True), _font(27)

    def pipe(*pts, w=6):
        d.line(pts, fill="black", width=w, joint="curve")

    def arrow(x, y, dx=1, dy=0):
        d.polygon([(x + 20 * dx, y + 20 * dy), (x - 12 * dx - 13 * dy, y - 12 * dy - 13 * dx), (x - 12 * dx + 13 * dy, y - 12 * dy + 13 * dx)], fill="black")

    def valve(x, y, tag, control=False, vertical=False, dy=-20):
        s = 34
        pts = [(x - s, y - s), (x - s, y + s), (x + s, y - s), (x + s, y + s)] if not vertical else [(x - s, y - s), (x + s, y - s), (x - s, y + s), (x + s, y + s)]
        d.rectangle((x - s, y - s, x + s, y + s), fill="white")
        d.polygon(pts, outline="black", fill="white", width=5)
        if control:
            d.line((x, y, x, y - 70), fill="black", width=5)
            d.pieslice((x - 36, y - 106, x + 36, y - 34), 180, 360, fill="white", outline="black", width=5)
            dy = 50 if not vertical else dy
        d.text((x - 55, y + (dy if dy > 0 else -85)), tag, font=S, fill="black") if not vertical else d.text((x + 50, y - 16), tag, font=S, fill="black")

    def bubble(x, y, letters, number, panel=False):
        d.ellipse((x - 58, y - 58, x + 58, y + 58), outline="black", fill="white", width=5)
        if panel:
            d.line((x - 58, y, x + 58, y), fill="black", width=4)
        for text, yy in ((letters, y - 40), (number, y + 6)):
            d.text((x - d.textlength(text, font=S) / 2, yy), text, font=S, fill="black")

    def signal(*pts):
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            n = max(1, int(math.hypot(x1 - x0, y1 - y0) / 26))
            for i in range(n):
                a, b = i / n, (i + 0.55) / n
                d.line((x0 + (x1 - x0) * a, y0 + (y1 - y0) * a, x0 + (x1 - x0) * b, y0 + (y1 - y0) * b), fill="black", width=3)

    def pump(x, y, tag):
        d.ellipse((x - 70, y - 70, x + 70, y + 70), outline="black", fill="white", width=6)
        d.polygon([(x - 30, y - 45), (x - 30, y + 45), (x + 62, y)], outline="black", width=5)
        d.text((x - 60, y + 85), tag, font=F, fill="black")

    d.rectangle((40, 40, 4160, 2560), outline="black", width=6)
    # Tank
    d.rectangle((200, 1000, 720, 1700), outline="black", width=7)
    d.arc((200, 930, 720, 1070), 180, 360, fill="black", width=7)
    d.text((350, 1300), "TK-101", font=F, fill="black")
    d.text((290, 1350), "CRUDE STORAGE", font=S, fill="black")
    bubble(460, 800, "LI", "100")
    signal((460, 858), (460, 930))
    # Suction header, pumps
    pipe((720, 1600), (1120, 1600))
    pipe((1000, 1400), (1000, 1900))
    pipe((1000, 1400), (1330, 1400))
    pipe((1000, 1900), (1330, 1900))
    valve(860, 1600, "HV-101")
    d.text((740, 1640), '16"-CR-1001', font=S, fill="black")
    for y, t, n in ((1400, "P-101A", "102"), (1900, "P-101B", "103")):
        valve(1160, y, f"HV-{n}")
        pump(1400, y, t)
        pipe((1470, y), (1800, y))
        valve(1640, y, f"NRV-{n}")
        arrow(1760, y)
    pipe((1800, 1900), (1800, 1200), (2250, 1200))
    bubble(1800, 960, "PI", "101")
    pipe((1800, 1018), (1800, 1200), w=3)
    # Flow control
    bubble(2010, 960, "FT", "101")
    pipe((2010, 1018), (2010, 1200), w=3)
    bubble(2010, 720, "FIC", "101", True)
    signal((2010, 902), (2010, 778))
    signal((2068, 720), (2250, 720), (2250, 1094))
    valve(2250, 1200, "FCV-101", control=True)
    pipe((2284, 1200), (2560, 1200))
    d.text((1840, 1230), '12"-CR-1002', font=S, fill="black")
    arrow(2460, 1200)
    # Exchanger
    d.ellipse((2560, 1080, 2800, 1320), outline="black", fill="white", width=7)
    d.line([(2560, 1200), (2630, 1200), (2660, 1130), (2700, 1270), (2730, 1200), (2800, 1200)], fill="black", width=5)
    d.text((2625, 1340), "E-101", font=F, fill="black")
    d.text((2540, 1385), "CRUDE PREHEATER", font=S, fill="black")
    pipe((2800, 1200), (3180, 1200))
    bubble(2960, 960, "TT", "101")
    pipe((2960, 1018), (2960, 1200), w=3)
    bubble(2960, 720, "TI", "101", True)
    signal((2960, 902), (2960, 778))
    arrow(3100, 1200)
    # Vessel
    d.rounded_rectangle((3180, 850, 3520, 1750), 150, outline="black", width=8)
    d.text((3290, 1230), "V-101", font=F, fill="black")
    d.text((3240, 1275), "FLASH DRUM", font=S, fill="black")
    pipe((3350, 850), (3350, 560), (3940, 560))
    valve(3640, 560, "PCV-101", control=True)
    d.text((3740, 590), "TO FLARE HEADER", font=S, fill="black")
    arrow(3880, 560)
    bubble(3130, 600, "PT", "101")
    pipe((3188, 600), (3350, 600), w=3)
    bubble(3130, 360, "PIC", "101", True)
    signal((3130, 542), (3130, 418))
    signal((3188, 360), (3640, 360), (3640, 454))
    pipe((3460, 870), (3460, 760), (3900, 760))
    valve(3700, 760, "PSV-101")
    # Level control
    bubble(3720, 1300, "LT", "101")
    pipe((3520, 1300), (3662, 1300), w=3)
    bubble(3720, 1540, "LIC", "101", True)
    signal((3720, 1358), (3720, 1482))
    signal((3720, 1598), (3720, 1994))
    pipe((3350, 1750), (3350, 2100), (4000, 2100))
    valve(3720, 2100, "LCV-101", control=True)
    d.text((3400, 2125), '10"-CR-1003', font=S, fill="black")
    d.text((3800, 2170), "TO CRUDE HEATER", font=S, fill="black")
    arrow(3930, 2100)
    # Title block
    d.rectangle((2700, 2330, 4160, 2560), outline="black", width=5)
    d.text((2740, 2360), "CRUDE CHARGE SECTION, UNIT 1", font=F, fill="black")
    d.text((2740, 2420), "P&ID   DWG NO. SYN-PID-0101   REV 2", font=S, fill="black")
    d.text((2740, 2470), "Synthetic drawing for demonstration", font=S, fill="black")
    img.save(OUT / "PID_Crude_Charge_Unit.png")


def main() -> None:
    OUT.mkdir(exist_ok=True)
    make_sops()
    make_report()
    make_pid()
    print(f"Demo files written to {OUT}")
    if "--no-index" in sys.argv:
        return
    from backend.ingestion import kb
    for pdf in sorted((OUT / "sops").glob("*.pdf")):
        shutil.copy(pdf, settings.KB_FILES / pdf.name)
        info = kb.index(settings.KB_FILES / pdf.name)
        print(f"Indexed {info['file']}: {info['chunks']} chunks. {info['warning'] or ''}")


if __name__ == "__main__":
    main()
