"""Photograph the running app for the film and the README. Every picture is the real interface showing real runs.

Usage: python video/capture.py [http://127.0.0.1:8000]    Needs: playwright + chromium, and finished demo runs.
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import fitz
from playwright.sync_api import Browser, Locator, Page, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "video" / "shots"
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
NOTE, DROP = "Approval note from a scanned inspection report", "Pressure drop calculation with live Excel formulas"
PID, BRIEF = "Read a P&ID and list its components", "Board brief from the inspection report"
TYPED = 26
made: dict[str, dict] = {}


def shot(target: Page | Locator, name: str, parts: Locator | None = None) -> None:
    """Save a picture, its size on screen, and where the parts to reveal one by one end."""
    if isinstance(target, Locator):
        box = target.bounding_box()
        target.screenshot(path=OUT / f"{name}.png")
    else:  # the page below the top bar, which names the model server's address
        top = target.locator("header").first.bounding_box()["height"]
        box = {"x": 0, "y": top, "width": target.viewport_size["width"], "height": target.viewport_size["height"] - top}
        target.screenshot(path=OUT / f"{name}.png", clip=box)
    rows = [b["y"] + b["height"] - box["y"] for b in (p.bounding_box() for p in parts.all())] if parts else []
    made[name] = {"w": box["width"], "h": box["height"], "rows": rows}


def open_run(page: Page, title: str) -> None:
    page.get_by_role("navigation").get_by_role("button", name=title).first.click()  # newest first
    page.get_by_role("heading", level=1, name=title).wait_for()
    page.wait_for_timeout(700)


def full_view(page: Page, file: str, name: str) -> None:
    page.get_by_role("complementary").get_by_role("button", name=file).first.click()
    page.get_by_role("button", name="Full view").click()
    page.wait_for_timeout(900)
    shot(page.locator("dialog[open] .bg-light"), name)
    page.get_by_role("button", name="Close").click()


def windows(browser: Browser) -> None:
    """Whole windows for the README, top bar included: the start screen, a finished run, and that run on a phone."""
    for name, width, height, phone in (("window", 1440, 900, False), ("phone", 390, 844, True)):
        page = browser.new_page(viewport={"width": width, "height": height}, device_scale_factor=2)
        page.goto(BASE)
        page.get_by_role("button", name=NOTE).last.wait_for()
        page.wait_for_timeout(1200)
        page.screenshot(path=OUT / f"{name}-start.png")
        if phone:
            page.get_by_role("button", name="Open files and runs").click()
        open_run(page, NOTE)
        page.screenshot(path=OUT / f"{name}-run.png")
        page.locator("article table.data").first.scroll_into_view_if_needed()
        page.wait_for_timeout(400)
        page.screenshot(path=OUT / f"{name}-limits.png")
        wide = page.evaluate("document.documentElement.scrollWidth")
        assert wide <= width, f"{name}: the page is {wide} px wide in a {width} px window"
        page.close()


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with fitz.open(ROOT / "demo_data" / "PV-104_Inspection_Report_scan.pdf") as doc:
        doc[0].get_pixmap(dpi=200).save(OUT / "report.png")
    shutil.copy(ROOT / "demo_data" / "PID_Crude_Charge_Unit.png", OUT / "pid.png")
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1600, "height": 900}, device_scale_factor=2)
        page.goto(BASE)
        page.get_by_role("button", name=NOTE).last.wait_for()
        page.wait_for_timeout(1200)
        top = page.locator("header").first.bounding_box()["height"]
        page.set_viewport_size({"width": 1600, "height": 900 + round(top)})
        page.get_by_role("main").get_by_role("button", name=NOTE).click()
        box = page.get_by_label("Request")
        page.wait_for_function("document.querySelector('textarea').value.length > 20")
        page.wait_for_timeout(900)
        prompt = box.input_value()
        for i in range(TYPED + 1):
            box.fill(prompt[: round(len(prompt) * i / TYPED)])
            shot(page, f"type{i:02d}")
        run = page.get_by_role("button", name="Run", exact=True).bounding_box()
        made["type00"]["run"] = [run["x"] + run["width"] / 2, run["y"] + run["height"] / 2 - top]
        made["type00"]["frames"] = TYPED + 1

        page.set_viewport_size({"width": 1600, "height": 2600})
        open_run(page, NOTE)
        shot(page.locator("article ol[aria-live]"), "steps", page.locator("article ol[aria-live] > li"))
        table = page.locator("article table.data").first
        shot(table, "limits", table.locator("tr"))
        shot(page.locator("aside ul").first, "files")
        full_view(page, "Approval_Note_PV104.docx", "note")
        open_run(page, DROP)
        full_view(page, "pressure_drop_curve.png", "curve")
        full_view(page, "Darcy_Weisbach_Calc.xlsx", "sheet")
        open_run(page, PID)
        full_view(page, "PID_Crude_Charge_Unit_components.csv", "tags")
        open_run(page, BRIEF)
        full_view(page, "Board_Brief_PV104.pptx", "brief")
        page.get_by_role("button", name="Verify air-gap").click()
        page.get_by_text("Blocked").first.wait_for(timeout=60_000)
        page.wait_for_timeout(500)
        table = page.locator("dialog[open] table.data").first
        shot(table, "egress", table.locator("tr"))
        windows(browser)  # last, so the top bar shows the passed air-gap test
        browser.close()
    (OUT / "shots.json").write_text(json.dumps(made))
    print(json.dumps({k: [round(v["w"]), round(v["h"]), len(v["rows"])] for k, v in made.items() if not k.startswith("type") or k == "type00"}))


if __name__ == "__main__":
    main()
