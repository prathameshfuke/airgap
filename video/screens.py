"""Make the README's app pictures from video/shots. Usage: python video/screens.py    Writes docs/run, drawing, sheet and phone.webp"""
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
PAPER, EDGE = "#f1efe8", 40


def shot(name: str, width: int, height: int | None = None) -> Image.Image:
    """A captured picture at this width, cut to this height."""
    img = Image.open(ROOT / "video/shots" / f"{name}.png").convert("RGB")
    img = img.resize((width, round(img.height * width / img.width)), Image.LANCZOS)
    return img.crop((0, 0, width, min(height or img.height, img.height)))


def board(name: str, parts: list[tuple[Image.Image, int, int]]) -> None:
    """Put the pictures on one sheet, with the same edge all round."""
    size = max(x + p.width for p, x, _ in parts) + EDGE, max(y + p.height for p, _, y in parts) + EDGE
    sheet = Image.new("RGB", size, PAPER)
    for picture, x, y in parts:
        sheet.paste(picture, (x, y))
    sheet.save(ROOT / "docs" / f"{name}.webp", quality=88, method=6)


drawing = shot("pid", 1400)
tags = shot("tags", 1040)
board("drawing", [(drawing, EDGE, EDGE), (tags.crop((0, 0, 560, min(tags.height, drawing.height))), EDGE * 2 + drawing.width, EDGE)])
board("sheet", [(shot("sheet", 1400, 890), EDGE, EDGE)])
phones = [shot(f"phone-{n}", 480) for n in ("start", "run", "limits")]
skip = (0, 0, 28)  # the last one begins with a half-hidden heading
board("phone", [(p.crop((0, top, 480, top + p.height - 28)), EDGE + i * (480 + EDGE), EDGE) for i, (p, top) in enumerate(zip(phones, skip))])
shot("window-run", 1800).save(ROOT / "docs/run.webp", quality=88, method=6)
