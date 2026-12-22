"""The dashboard in a real browser, driving the real program.

Skipped when Playwright or Google Chrome is not installed.
"""

import functools
import http.client
import http.server
import socket
import subprocess
import sys
import threading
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


def start_program(tmp_path, module, *arguments):
    """Run one of the program's entry points and wait for its web page."""
    http_port = free_port()
    process = subprocess.Popen(
        [sys.executable, "-m", module, *arguments, "--http-port", str(http_port),
         "--event-log", str(tmp_path / "events.jsonl")],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{http_port}/"
    deadline = time.monotonic() + 15
    while True:
        try:
            urllib.request.urlopen(url + "mode.json", timeout=1).read()
            return process, url
        except OSError:
            if time.monotonic() > deadline or process.poll() is not None:
                process.kill()
                pytest.fail("the program did not start")
            time.sleep(0.1)


@pytest.fixture
def app(tmp_path):
    process, url = start_program(tmp_path, "miniscada", "--speed", "30",
                                 "--modbus-port", str(free_port()))
    yield url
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


@pytest.fixture(scope="module")
def static_site():
    """web/ behind a plain file server, the way GitHub Pages would serve it."""

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    handler = functools.partial(Quiet, directory=str(ROOT / "web"))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


def open_demo(browser, url, viewport):
    page = browser.new_page(viewport=viewport)
    page.problems = []
    page.on("pageerror", lambda error: page.problems.append(str(error)))
    page.on("console", lambda message: message.type in ("error", "warning")
            and page.problems.append(message.text))
    page.on("request", lambda request: "/api/" in request.url
            and page.problems.append(f"demo called {request.url}"))
    page.set_default_timeout(8000)
    page.goto(url)
    sync_api.expect(page.locator("#mode-badge")).to_have_text("Recorded demo")
    sync_api.expect(page.locator("#clock")).not_to_have_text("--:--:--")
    return page


@pytest.mark.parametrize("viewport", [DESKTOP, PHONE], ids=["desktop", "phone"])
def test_the_demo_plays_on_a_plain_file_server(browser, static_site, viewport):
    page = open_demo(browser, static_site, viewport)
    first = page.locator("#clock").inner_text()
    sync_api.expect(page.locator("#clock")).not_to_have_text(first)
    for screen in SCREENS:
        go(page, screen)
        page.wait_for_timeout(500)
        overflow = page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow <= 0, screen
    sync_api.expect(page.locator("#control-note")).to_be_visible()
    sync_api.expect(page.locator("#backwash")).to_be_disabled()
    assert page.problems == []
    page.close()


def test_the_demo_can_jump_to_an_incident_and_acknowledge_it(browser, static_site):
    page = open_demo(browser, static_site, DESKTOP)
    page.locator("#play").click()
    page.locator("#chapter").select_option(label="06:22 Filter pump P-201A trips")
    sync_api.expect(page.locator("#clock")).to_contain_text("06:22")
    page.locator("#play").click()
    banner = page.locator("#banner")
    sync_api.expect(banner).to_contain_text("P-201A filter feed pump fault")
    page.locator("#play").click()
    go(page, "alarms")
    row = page.locator("#alarm-table li", has_text="P-201A filter feed pump fault")
    row.get_by_role("button").click()
    sync_api.expect(row).to_contain_text("active, acknowledged")
    go(page, "events")
    sync_api.expect(page.locator("#event-list")).to_contain_text("Acknowledged (in this browser)")
    assert page.problems == []
    page.close()


def test_the_demo_slider_moves_and_play_restarts_from_the_end(browser, static_site):
    page = open_demo(browser, static_site, DESKTOP)
    scrub = page.locator("#scrub")
    scrub.fill(scrub.get_attribute("max"))
    sync_api.expect(page.locator("#play")).to_have_text("Play")
    end = page.locator("#clock").inner_text()
    page.locator("#play").click()
    sync_api.expect(page.locator("#clock")).not_to_have_text(end)
    sync_api.expect(page.locator("#clock")).to_contain_text("06:1")
    assert page.problems == []
    page.close()


# -- trouble: the server, the controller and the viewer's own hands -----------

def test_losing_the_server_is_shown_plainly(browser, tmp_path):
    process, url = start_program(tmp_path, "miniscada", "--speed", "30",
                                 "--modbus-port", str(free_port()))
    try:
        page = open_page(browser, url, DESKTOP)
        process.terminate()
        process.wait(timeout=10)
        sync_api.expect(page.locator("#comms")).to_have_text(
            "Server connection lost: values are old")
        sync_api.expect(page.locator("body")).to_have_class("stale")
        page.close()
    finally:
        process.kill()


def test_a_viewer_turned_away_gets_in_once_there_is_room(browser, app):
    port = int(app.rsplit(":", 1)[1].strip("/"))
    held = []
    for _ in range(16):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        connection.request("GET", "/api/stream")
        held.append((connection, connection.getresponse()))
    page = browser.new_page(viewport=DESKTOP)
    page.goto(app)
    sync_api.expect(page.locator("#comms")).to_contain_text("retrying")
    for connection, response in held:
        response.close()
        connection.close()
    sync_api.expect(page.locator("#comms")).to_have_text("Controller connected", timeout=25000)
    page.close()


def test_nothing_is_invented_before_the_controller_answers(browser, tmp_path):
    process, url = start_program(tmp_path, "miniscada.scada",
                                 "--plc", f"127.0.0.1:{free_port()}")
    try:
        page = browser.new_page(viewport=DESKTOP)
        page.goto(url)
        sync_api.expect(page.locator("#comms")).to_have_text("Controller not responding")
        sync_api.expect(page.locator("#clock")).to_have_text("--:--:--")
        valve = page.locator("[data-device='XV101']")
        sync_api.expect(valve).to_have_attribute("aria-label", "XV-101 intake valve: no data")
        sync_api.expect(page.locator("[data-device] .manual:visible")).to_have_count(0)
        valve.click()
        sync_api.expect(page.locator("#faceplate .state")).to_have_text("No data")
        sync_api.expect(page.locator("#faceplate").get_by_role("button", name="Manual")
                        ).to_be_disabled()
        page.close()
    finally:
        process.terminate()


def test_acknowledging_by_keyboard_keeps_the_keyboard_where_it_was(browser, static_site):
    page = open_demo(browser, static_site, DESKTOP)
    page.locator("#play").click()
    page.locator("#chapter").select_option(label="06:22 Filter pump P-201A trips")
    page.locator("#play").click()
    sync_api.expect(page.locator("#banner")).to_contain_text("P-201A filter feed pump fault")
    page.locator("#play").click()
    go(page, "alarms")
    page.locator("#alarm-table button").first.focus()
    page.keyboard.press("Enter")
    sync_api.expect(page.locator("#alarm-table")).to_contain_text("active, acknowledged")
    assert page.evaluate("document.querySelector('#alarm-table').contains(document.activeElement)")
    page.close()


def test_the_banner_ignores_a_click_aimed_at_what_was_there_before(browser, static_site):
    page = open_demo(browser, static_site, DESKTOP)
    page.locator("#play").click()
    page.locator("#chapter").select_option(label="06:22 Filter pump P-201A trips")
    page.locator("#play").click()
    # click in the same frame in which the banner appears, then stop the replay
    page.evaluate("""() => new Promise((done) => {
        const tick = () => {
            if (document.getElementById('banner').hidden) return requestAnimationFrame(tick);
            document.getElementById('banner-ack').click();
            document.getElementById('play').click();
            done();
        };
        tick();
    })""")
    banner = page.locator("#banner")
    page.wait_for_timeout(900)
    sync_api.expect(banner).to_contain_text("P-201A filter feed pump fault")
    page.locator("#banner-ack").click()
    sync_api.expect(banner).to_be_hidden()      # a deliberate click does work
    page.close()


def test_focus_stays_with_the_same_alarm_when_a_new_one_sorts_above_it(browser, static_site):
    page = open_demo(browser, static_site, DESKTOP)
    focused = page.evaluate("""async () => {
        const { renderAlarms } = await import('/js/views.js');
        const list = document.createElement('ul');
        document.body.append(list);
        const alarm = (id, priority) => ({ id, priority, occurrence: 1, state: 'unacked',
            raised: 0, message: id, tag: id });
        const look = () => document.activeElement.getAttribute('aria-label')
            || document.activeElement.tagName;
        const seen = [];
        renderAlarms(list, [alarm('first', 2)], () => {});
        list.querySelector('button').focus();
        renderAlarms(list, [alarm('urgent', 1), alarm('first', 2)], () => {});
        await null;
        seen.push(look());
        renderAlarms(list, [alarm('urgent', 1)], () => {});
        await null;
        seen.push(look());
        return seen;
    }""")
    assert focused == ["Acknowledge first", "UL"]
    page.close()


def test_the_control_screen_shows_the_levels_actually_in_use(browser, app):
    page = open_page(browser, app, DESKTOP)
    go(page, "control")
    note = page.locator("#in-use-SP_LT201_START")
    sync_api.expect(note).to_be_hidden()
    for name, value in (("SP_LT201_START", "20"), ("SP_LT201_STOP", "25")):
        field = page.locator(f"#in-{name}")
        field.fill(value)
        field.press("Enter")
    sync_api.expect(note).to_contain_text("In use now: 29.9 %")
    go(page, "overview")
    page.locator("[data-device='P401'] .hit").click()
    sync_api.expect(page.locator("#faceplate")).to_contain_text("T-201 above 17.9 %")
    assert page.problems == []
    page.close()


def test_the_faceplate_says_when_a_manual_pump_is_only_waiting(browser, app):
    page = open_page(browser, app, DESKTOP)
    pump = page.locator("[data-device='P201A']")
    sync_api.expect(pump).to_have_attribute(
        "aria-label", "P-201A filter feed pump: Running, automatic", timeout=20000)
    pump.locator(".hit").click()
    faceplate = page.locator("#faceplate")
    faceplate.get_by_role("button", name="Manual").click()
    faceplate.get_by_role("button", name="Close", exact=True).first.click()
    go(page, "control")
    page.locator("#backwash").click()
    go(page, "overview")
    pump.locator(".hit").click()
    sync_api.expect(faceplate).to_contain_text("Waiting: it will start again by itself")
    faceplate.get_by_role("button", name="Stop").click()
    sync_api.expect(faceplate).not_to_contain_text("Waiting:")
    page.close()
