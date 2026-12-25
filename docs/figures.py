"""Photograph each figure of figures.html. Usage: python docs/figures.py    Writes docs/<id>.webp; needs playwright and pillow."""
import io
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent

if __name__ == "__main__":
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=2)
        page.on("pageerror", lambda e: print("figures.html:", e))
        page.goto((HERE / "figures.html").as_uri())
        page.evaluate("document.fonts.ready")
        for figure in page.query_selector_all("figure"):
            out = HERE / f"{figure.get_attribute('id')}.webp"
            Image.open(io.BytesIO(figure.screenshot())).convert("RGB").save(out, quality=88, method=6)
            print(f"{out.name}: {out.stat().st_size // 1024} KB")
        browser.close()
