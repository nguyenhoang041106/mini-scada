"""The HTTP interface: static files, live stream and the guarded command path."""

import http.client
import json
import socket
import time

import pytest

from miniscada.modbus.client import ModbusClient
from miniscada.modbus.server import ServerThread
from miniscada.plant.simulator import PlantSimulator
from miniscada.scada.core import Scada
from miniscada.scada.web import WebServer


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    web = tmp_path_factory.mktemp("site")
    (web / "index.html").write_text("<!doctype html><title>test page</title>", encoding="utf-8")
    (web / "js").mkdir()
    (web / "js" / "app.js").write_text("export {};", encoding="utf-8")
    (web.parent / "secret.txt").write_text("secret", encoding="utf-8")
    (web / "notes.txt").write_text("not a served type", encoding="utf-8")
    sim = PlantSimulator(seed=1)
    sim.run(30)
    with ServerThread(sim.store, host="127.0.0.1", port=0) as modbus:
        client = ModbusClient("127.0.0.1", modbus.port)
        scada = Scada(client)
        server = WebServer(scada, web, port=0, interval=0.05)
        server.start()
        yield server, sim
        server.stop()
        client.close()


def request(app, method, path, body=None, headers=None):
    server, _ = app
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    connection.request(method, path, body=body, headers=headers or {})
    response = connection.getresponse()
    data = response.read()
    connection.close()
    return response, data


def post(app, path, payload, **headers):
    headers = {"Content-Type": "application/json", **headers}
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return request(app, "POST", path, body, headers)


def test_static_files_and_types(app):
    response, data = request(app, "GET", "/")
    assert response.status == 200 and b"test page" in data
    assert response.getheader("Content-Type").startswith("text/html")
    assert "default-src 'self'" in response.getheader("Content-Security-Policy")
    response, _ = request(app, "GET", "/js/app.js?v=1")
    assert response.getheader("Content-Type").startswith("text/javascript")


@pytest.mark.parametrize("path", [
    "/../secret.txt", "/%2e%2e/secret.txt", "/js/../../secret.txt", "//etc/passwd",
    "/notes.txt", "/missing.html", "/js", "/%00",
])
def test_nothing_outside_the_site_is_served(app, path):
    response, data = request(app, "GET", path)
    assert response.status == 404 and b"secret" not in data


def test_server_says_it_is_live(app):
    response, data = request(app, "GET", "/mode.json")
    assert response.status == 200 and json.loads(data) == {"live": True}


def test_meta_and_stream(app):
    response, data = request(app, "GET", "/api/meta")
    meta = json.loads(data)
    assert response.status == 200 and meta["live"] is True
    chlorine = meta["setpoints"]["SP_CL_SETPOINT"]
    assert (chlorine["min"], chlorine["max"], chlorine["unit"]) == (0.2, 2.0, "mg/L")

    server, _ = app
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    connection.request("GET", "/api/stream")
    stream = connection.getresponse()
    assert stream.getheader("Content-Type").startswith("text/event-stream")

    def message():
        while True:
            line = stream.readline()
            if line.startswith(b"data: "):
                return json.loads(line[6:])

    first, second = message(), message()
    assert first["reset"] is True and first["history"] and first["events"]
    assert first["frame"]["comms"] is True and "LT101" in first["frame"]["v"]
    assert second["reset"] is False
    assert {e["id"] for e in second["events"]}.isdisjoint(e["id"] for e in first["events"])
    connection.close()


def test_command_reaches_the_controller(app):
    response, data = post(app, "/api/command",
                          {"type": "setpoint", "name": "SP_CL_SETPOINT", "value": 1.1},
                          Origin=f"http://127.0.0.1:{app[0].port}")
    assert response.status == 200, data
    assert app[1].store.read("holding", 4, 1) == [110]


def test_acknowledge(app):
    response, _ = post(app, "/api/ack", {"alarms": []})
    assert response.status == 200
    response, data = post(app, "/api/ack", {"alarms": [{"id": "NOPE", "occurrence": 1}]})
    assert response.status == 400 and b"unknown alarm" in data


@pytest.mark.parametrize("payload", [{}, {"id": None}, {"idd": "COMMS"}, {"alarms": "all"},
                                     {"alarms": [{"id": "COMMS"}]}, {"alarms": [None]}])
def test_a_vague_acknowledge_request_is_refused(app, payload):
    response, _ = post(app, "/api/ack", payload)
    assert response.status == 400


def raw(app, data, timeout=5):
    with socket.create_connection(("127.0.0.1", app[0].port), timeout=timeout) as sock:
        sock.sendall(data)
        return sock.recv(200)


@pytest.mark.parametrize("request_bytes", [
    b"GET http://[ HTTP/1.1\r\nHost: localhost\r\n\r\n",
    b"POST /api/ack HTTP/1.1\r\nHost: localhost\r\nOrigin: http://[\r\n"
    b"Content-Type: application/json\r\nContent-Length: 2\r\n\r\n{}",
])
def test_malformed_addresses_get_an_answer(app, request_bytes):
    assert raw(app, request_bytes).startswith(b"HTTP/1.")


@pytest.mark.parametrize("headers", [{"Sec-Fetch-Site": "cross-site"},
                                     {"Origin": "http://evil.example"}])
def test_another_site_cannot_occupy_a_stream(app, headers):
    server, _ = app
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    connection.request("GET", "/api/stream", headers=headers)
    assert connection.getresponse().status == 403
    connection.close()


def test_a_request_that_never_finishes_is_dropped(app):
    server = WebServer(app[0].scada, app[0].web_dir, port=0, request_timeout=0.5)
    server.start()
    try:
        head = (b"POST /api/ack HTTP/1.1\r\nHost: localhost\r\n"
                b"Content-Type: application/json\r\nContent-Length: 10\r\n\r\n")
        with socket.create_connection(("127.0.0.1", server.port), timeout=4) as sock:
            sock.sendall(head)
            sock.recv(100)                      # returns once the server gives up
    finally:
        server.stop()


def test_streams_start_over_when_the_history_does(app):
    server, _ = app
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    connection.request("GET", "/api/stream")
    stream = connection.getresponse()

    def message():
        while True:
            line = stream.readline()
            if line.startswith(b"data: "):
                return json.loads(line[6:])

    assert message()["reset"] is True
    server.scada.generation += 1               # as after a controller restart
    assert any(message()["reset"] for _ in range(5))
    connection.close()


@pytest.mark.parametrize("payload,headers,status", [
    (b"not json", {}, 400),
    (b"[1]", {}, 400),
    ({"type": "nonsense"}, {}, 400),
    ({"type": "backwash"}, {"Content-Type": "text/plain"}, 415),
    ({"type": "backwash"}, {"Origin": "http://evil.example"}, 403),
    ({"type": "backwash"}, {"Host": "evil.example"}, 403),
    (b"x" * 5000, {}, 413),
])
def test_hostile_posts_are_refused(app, payload, headers, status):
    response, _ = post(app, "/api/command", payload, **headers)
    assert response.status == status
    assert app[1].store.read("coils", 30, 1) == [False]


def test_foreign_host_header_is_refused_for_reads_too(app):
    response, _ = request(app, "GET", "/api/meta", headers={"Host": "evil.example"})
    assert response.status == 403


class SlowScada:
    """A SCADA whose controller takes a long time to answer."""

    generation = 0

    def __init__(self):
        self.polls = 0

    def poll(self):
        self.polls += 1
        if self.polls > 1:
            time.sleep(20)

    def frame(self):
        return {}

    def events(self, after=0):
        return []

    def history(self):
        return []

    def acknowledge_shown(self, shown):
        pass


def stream_of(server):
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    connection.request("GET", "/api/stream")
    return connection, connection.getresponse()


def next_message(stream):
    while not stream.readline().startswith(b"data: "):
        pass


def test_the_stream_keeps_talking_while_a_poll_is_slow(tmp_path):
    server = WebServer(SlowScada(), tmp_path, port=0, interval=0.05)
    server.start()
    connection, stream = stream_of(server)
    try:
        next_message(stream)
        started = time.monotonic()
        next_message(stream)
        assert time.monotonic() - started < 2.5
        next_message(stream)                     # now waiting on the clock only
        started = time.monotonic()
        request((server, None), "POST", "/api/ack", b'{"alarms": []}',
                {"Content-Type": "application/json"})
        next_message(stream)
        assert time.monotonic() - started < 0.5, "an acknowledgement shows at once"
    finally:
        connection.close()
        server.stop()
