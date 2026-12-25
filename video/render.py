"""Render film.html frame by frame. Usage: python video/render.py [--stills]    Writes video/sovereign-workbench.mp4"""
import functools
import http.server
import subprocess
import sys
import threading
from pathlib import Path

import imageio_ffmpeg
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
FPS = 30


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_: object) -> None: ...


def main() -> None:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=ROOT))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ffmpeg, work = imageio_ffmpeg.get_ffmpeg_exe(), ROOT / "video"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1920, "height": 1080})
        page.on("pageerror", lambda e: sys.exit(f"film.html: {e}"))
        page.goto(f"http://127.0.0.1:{server.server_port}/video/film.html")
        page.evaluate("window.ready")
        seconds = page.evaluate("window.DURATION")
        if "--stills" in sys.argv:
            (work / "stills").mkdir(exist_ok=True)
            for t in (1.2, 3.4, 5, 7.9, 10, 13.2, 16, 19.5, 22, 24.6, 28, 31.5, 34.5, 38):
                page.evaluate("t => window.render(t)", t)
                page.screenshot(path=work / "stills" / f"{t:05.2f}.jpg", type="jpeg", quality=80)
            subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-pattern_type", "glob", "-i", str(work / "stills" / "*.jpg"), "-vf", "scale=640:-1,tile=3x5:padding=8", "-frames:v", "1", str(work / "contact.jpg")], check=True)
            return
        subprocess.run([sys.executable, work / "music.py", work / "music.wav", str(seconds)], check=True)
        film = work / "sovereign-workbench.mp4"
        enc = subprocess.Popen([ffmpeg, "-y", "-loglevel", "error", "-f", "image2pipe", "-c:v", "mjpeg", "-r", str(FPS), "-i", "-", "-i", str(work / "music.wav"),
                                "-c:v", "libx264", "-preset", "slow", "-crf", "17", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(film)], stdin=subprocess.PIPE)
        for i in range(int(seconds * FPS)):
            page.evaluate("t => window.render(t)", i / FPS)
            enc.stdin.write(page.screenshot(type="jpeg", quality=96))
            if i % 150 == 0:
                print(f"{i / FPS:.0f} s", flush=True)
        enc.stdin.close()
        if enc.wait():
            sys.exit("ffmpeg failed")
        print(film, film.stat().st_size)
        browser.close()


if __name__ == "__main__":
    main()
