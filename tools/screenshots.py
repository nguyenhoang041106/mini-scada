"""Retake the screenshots in docs/ from the recorded demo.

    python -m tools.screenshots      (needs Playwright and Google Chrome)
"""

import functools
import http.server
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs" / "screenshots"
DESKTOP = {"width": 1440, "height": 900}
PHONE = {"width": 390, "height": 844}
# file name, viewport, screen, chapter in the "Jump to" menu, plant seconds after it
SHOTS = [
    ("overview-desktop", DESKTOP, "overview", 2, 180),
    ("trends-desktop", DESKTOP, "trends", 3, 2100),
    ("alarms-desktop", DESKTOP, "alarms", 6, 200),
    ("events-desktop", DESKTOP, "events", 7, 420),
    ("overview-phone", PHONE, "overview", 2, 180),
    ("trends-phone", PHONE, "trends", 3, 2100),
]


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def main():
    handler = functools.partial(Quiet, directory=str(ROOT / "web"))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        for name, viewport, screen, chapter, later in SHOTS:
            page = browser.new_page(viewport=viewport, reduced_motion="reduce")
            page.goto(f"http://127.0.0.1:{server.server_address[1]}/#{screen}")
            page.locator("#chapter option").nth(chapter).wait_for(state="attached")
            page.locator("#play").click()                      # pause
            page.locator("#chapter").select_option(index=chapter)
            index = int(page.locator("#scrub").input_value())
            page.locator("#scrub").fill(str(index + later // 5))
            page.wait_for_timeout(400)
            page.screenshot(path=OUTPUT / f"{name}.png")
            page.close()
            print(OUTPUT / f"{name}.png")
        browser.close()
    server.shutdown()


if __name__ == "__main__":
    main()
