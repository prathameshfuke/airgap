"""Render film.html frame by frame. Usage: python video/render.py [--stills]    Writes video/airgap.mp4 and docs/film.webp"""
import functools
import http.server
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / "video"
FPS, WORKERS = 30, 3  # every frame depends only on its time, so browsers can share the work. Each needs about 0.5 GB
STILLS = (0, 1.2, 2.3, 3.5, 4.6, 6.2, 8.4, 10, 12.9, 15, 18.2, 20.6, 22, 24.5, 27, 29.6, 31, 33, 34.6, 36.5, 39.5, 42.8, 45.1, 46.7, 48, 52.1, 55)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_: object) -> None: ...


class Server(http.server.ThreadingHTTPServer):
    request_queue_size = 128  # the page asks for all its pictures at once, and the default of 5 drops some


@contextmanager
def film():
    """The loaded film page, served from this machine."""
    server = Server(("127.0.0.1", 0), functools.partial(Quiet, directory=ROOT))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception:  # no bundled Chromium, so use the installed Chrome
            browser = p.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1920, "height": 1080})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"http://127.0.0.1:{server.server_port}/video/film.html")
        page.evaluate("window.ready")
        yield page
        browser.close()
    server.shutdown()
    if errors:
        raise RuntimeError(f"film.html: {errors[0]}")


def draw(folder: str, times: list[tuple[str, float]], quality: int) -> int:
    with film() as page:
        for name, t in times:
            page.evaluate("t => window.render(t)", t)
            page.screenshot(path=f"{folder}/{name}.jpg", type="jpeg", quality=quality)
    return len(times)


def main() -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        import imageio_ffmpeg
        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    run = lambda *args: subprocess.run([ffmpeg, "-y", "-loglevel", "error", *map(str, args)], check=True)  # noqa: E731
    with tempfile.TemporaryDirectory() as folder:
        if "--stills" in sys.argv:
            draw(folder, [(f"{i:04d}", t) for i, t in enumerate(STILLS)], 80)
            run("-i", f"{folder}/%04d.jpg", "-vf", "scale=640:-1,tile=3x9:padding=8", "-frames:v", 1, WORK / "contact.jpg")
            return
        with film() as page:
            seconds = page.evaluate("window.DURATION")
        subprocess.run([sys.executable, WORK / "music.py", WORK / "music.wav", str(seconds)], check=True)
        frames = [(f"{i:04d}", i / FPS) for i in range(round(seconds * FPS))]
        with ProcessPoolExecutor(WORKERS) as pool:
            done = sum(pool.map(draw, [folder] * WORKERS, [frames[k::WORKERS] for k in range(WORKERS)], [96] * WORKERS))
        assert done == len(frames)
        out = WORK / "airgap.mp4"
        run("-framerate", FPS, "-i", f"{folder}/%04d.jpg", "-i", WORK / "music.wav", "-c:v", "libx264", "-preset", "medium", "-crf", 18,
            "-vf", "scale=in_range=full:in_color_matrix=bt601:out_range=tv:out_color_matrix=bt709:flags=bicubic+accurate_rnd+full_chroma_int+full_chroma_inp",
            "-pix_fmt", "yuv420p", "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-c:a", "aac", "-b:a", "192k", "-t", seconds, "-movflags", "+faststart", out)
        print(out, out.stat().st_size)
        # GitHub cannot play a repository's video inside a README, so a silent moving preview links to it.
        preview = WORK.parent / "docs" / "film.webp"
        first, *rest = [Image.open(f"{folder}/{name}.jpg").resize((1200, 675), Image.LANCZOS) for name, _ in frames[:: FPS // 10]]
        first.save(preview, save_all=True, append_images=rest, duration=100, loop=0, quality=76, method=4)
        print(preview, preview.stat().st_size)


if __name__ == "__main__":
    main()
