"""The dashboard in a real browser, driving the real program.

Skipped when Playwright or Google Chrome is not installed.
"""

import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

sync_api = pytest.importorskip("playwright.sync_api")

pytestmark = pytest.mark.browser

ROOT = Path(__file__).resolve().parents[1]
DESKTOP = {"width": 1440, "height": 900}
PHONE = {"width": 390, "height": 844}
SCREENS = ("overview", "trends", "alarms", "events", "control")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as playwright:
        try:
            chrome = playwright.chromium.launch(channel="chrome")
        except sync_api.Error as error:
            pytest.skip(f"Chrome is not available: {error}")
        yield chrome
        chrome.close()


@pytest.fixture
def app(tmp_path):
    http_port = free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "miniscada", "--speed", "30",
         "--modbus-port", str(free_port()), "--http-port", str(http_port),
         "--event-log", str(tmp_path / "events.jsonl")],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{http_port}/"
    try:
        deadline = time.monotonic() + 15
        while True:
            try:
                urllib.request.urlopen(url + "mode.json", timeout=1).read()
                break
            except OSError:
                if time.monotonic() > deadline or process.poll() is not None:
                    pytest.fail("the program did not start")
                time.sleep(0.1)
        yield url
    finally:
        process.terminate()
        process.wait(timeout=10)


def open_page(browser, url, viewport):
    page = browser.new_page(viewport=viewport)
    page.problems = []
    page.on("pageerror", lambda error: page.problems.append(str(error)))
    page.on("console", lambda message: message.type in ("error", "warning")
            and page.problems.append(message.text))
    page.set_default_timeout(8000)
    page.goto(url)
    sync_api.expect(page.locator("#comms")).to_have_text("Controller connected")
    return page


def go(page, screen):
    page.locator(f".tabs a[href='#{screen}']").click()
    sync_api.expect(page.locator(f"#{screen}")).to_be_visible()


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_every_screen_renders_without_errors_or_sideways_scrolling(browser, app, viewport):
    page = open_page(browser, app, viewport)
    sync_api.expect(page.locator("#mode-badge")).to_have_text("Live")
    for screen in SCREENS:
        go(page, screen)
        page.wait_for_timeout(600)
        overflow = page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow <= 0, screen
    assert page.problems == []
    page.close()


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_operator_can_take_a_pump_to_manual_and_stop_it(browser, app, viewport):
    page = open_page(browser, app, viewport)
    pump = page.locator("[data-device='P401']")
    sync_api.expect(pump).to_have_attribute("aria-label", "P-401 distribution pump: Running, automatic")
    pump.click()
    faceplate = page.locator("#faceplate")
    sync_api.expect(faceplate.get_by_role("button", name="Stop")).to_be_disabled()
    faceplate.get_by_role("button", name="Manual").click()
    faceplate.get_by_role("button", name="Stop").click()
    sync_api.expect(faceplate.locator(".state")).to_have_text("Stopped · Manual")
    faceplate.get_by_role("button", name="Close").click()
    go(page, "events")
    sync_api.expect(page.locator("#event-list")).to_contain_text("P-401 command: STOP")
    assert page.problems == []
    page.close()


def test_a_tripped_pump_raises_an_alarm_that_can_be_acknowledged(browser, app):
    page = open_page(browser, app, DESKTOP)
    sync_api.expect(page.locator("[data-device='P201A']")).to_have_attribute(
        "aria-label", "P-201A filter feed pump: Running, automatic", timeout=20000)
    go(page, "control")
    trip = page.get_by_role("button", name="P-201A trips")
    trip.click()
    sync_api.expect(trip).to_have_attribute("aria-pressed", "true")
    banner = page.locator("#banner")
    sync_api.expect(banner).to_contain_text("P-201A filter feed pump fault")
    go(page, "alarms")
    row = page.locator("#alarm-table li", has_text="P-201A filter feed pump fault")
    sync_api.expect(row).to_contain_text("active, not acknowledged")
    row.get_by_role("button").click()
    sync_api.expect(row).to_contain_text("active, acknowledged")
    assert page.problems == []
    page.close()


def test_a_setpoint_change_reaches_the_controller(browser, app):
    page = open_page(browser, app, DESKTOP)
    go(page, "control")
    field = page.locator("#in-SP_CL_SETPOINT")
    sync_api.expect(field).to_have_value("1")
    field.fill("1.2")
    field.press("Enter")
    sync_api.expect(field).to_have_value("1.2")
    go(page, "events")
    sync_api.expect(page.locator("#event-list")).to_contain_text("Chlorine target: changed to 1.2 mg/L")
    assert page.problems == []
    page.close()


def test_the_diagram_can_be_operated_from_the_keyboard(browser, app):
    page = open_page(browser, app, DESKTOP)
    valve = page.locator("[data-device='XV401']")
    valve.focus()
    page.keyboard.press("Enter")
    sync_api.expect(page.locator("#faceplate-title")).to_have_text("XV-401 outlet valve")
    page.keyboard.press("Escape")
    sync_api.expect(page.locator("#faceplate")).to_be_hidden()
    assert page.problems == []
    page.close()


def test_all_tabs_stay_on_screen_on_a_phone_while_an_alarm_is_open(browser, app):
    page = open_page(browser, app, {"width": 360, "height": 780})
    go(page, "control")
    page.get_by_role("button", name="P-401 trips").click()
    sync_api.expect(page.locator("#alarm-count")).to_be_visible(timeout=20000)
    right_edges = page.locator(".tabs a").evaluate_all(
        "links => links.map(link => link.getBoundingClientRect().right)")
    assert max(right_edges) <= 360
    page.close()
