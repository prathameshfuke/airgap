"""Pictures for the start screen, cut from the demo files themselves. Usage: python -m scripts.make_graphics"""
from __future__ import annotations

import math

import fitz
import matplotlib
from PIL import Image

from scripts import seed_demo_data as seed

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

TASKS = seed.settings.ROOT / "frontend" / "public" / "tasks"
SIZE = (1320, 660)
INK, ACCENT, GRID, PAPER = "#0d2233", "#00699b", "#e1e6e8", "#fefdfb"


def crop(img: Image.Image, x: int, y: int, width: int, name: str) -> None:
    img.crop((x, y, x + width, y + width // 2)).resize(SIZE, Image.LANCZOS).save(TASKS / f"{name}.webp", quality=84)


def pressure_drop(q: float) -> float:
    """bar per 1000 m, by the method and data in GDL-PRC-021."""
    d, e, rho, mu = 0.3032, 0.000046, 860, 0.010
    v = q / 3600 / (math.pi * d**2 / 4)
    re = rho * v * d / mu
    return 0.25 / math.log10(e / (3.7 * d) + 5.74 / re**0.9) ** 2 * (1000 / d) * rho * v**2 / 2 / 1e5


def curve() -> None:
    fig, ax = plt.subplots(figsize=(6.6, 3.3), dpi=200, facecolor=PAPER)
    ax.set_facecolor(PAPER)
    q = range(100, 501, 5)
    ax.plot(q, [pressure_drop(x) for x in q], color=ACCENT, linewidth=2.6, solid_capstyle="round", clip_on=False)
    ax.plot([500], [pressure_drop(500)], "o", color=ACCENT, markersize=7, clip_on=False)
    ax.annotate(f"{pressure_drop(500):.2f} bar", (500, pressure_drop(500)), (-12, 0), textcoords="offset points", ha="right", va="center", color=INK, fontsize=12)
    ax.set(xlim=(100, 500), ylim=(0, 1.25), xticks=range(100, 501, 100), yticks=(0, 0.5, 1))
    ax.set_xlabel("Flow, m³/h", color=INK, fontsize=10)
    ax.set_ylabel("Pressure drop, bar per km", color=INK, fontsize=10)
    ax.grid(axis="y", color=GRID, linewidth=1)
    ax.tick_params(length=0, labelcolor=INK, labelsize=10, pad=6)
    for side in ax.spines.values():
        side.set_visible(False)
    fig.subplots_adjust(left=0.12, right=0.94, top=0.93, bottom=0.2)
    fig.savefig(TASKS / "pressure-drop.png")
    plt.close(fig)
    Image.open(TASKS / "pressure-drop.png").convert("RGB").resize(SIZE, Image.LANCZOS).save(TASKS / "pressure-drop.webp", quality=90)
    (TASKS / "pressure-drop.png").unlink()


def main() -> None:
    TASKS.mkdir(parents=True, exist_ok=True)
    seed.OUT.mkdir(exist_ok=True)
    if not (seed.OUT / "PID_Crude_Charge_Unit.png").is_file():
        seed.make_report()
        seed.make_pid()
    with fitz.open(seed.OUT / "PV-104_Inspection_Report_scan.pdf") as doc:
        pix = doc[0].get_pixmap(dpi=200)
    page = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    crop(page, 80, 590, 1490, "approval-note")
    crop(page, 100, 1170, 1040, "board-brief")
    crop(Image.open(seed.OUT / "PID_Crude_Charge_Unit.png").convert("RGB"), 900, 500, 2400, "pid")
    curve()
    print(f"Wrote {sorted(p.name for p in TASKS.iterdir())}")


if __name__ == "__main__":
    assert abs(pressure_drop(500) - 1.12) < 0.02  # the guide's own check case
    main()
