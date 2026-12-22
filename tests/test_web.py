"""The HTTP interface: static files, live stream and the guarded command path."""

import http.client
import json

import pytest

from miniscada.modbus.client import ModbusClient
from miniscada.modbus.server import ServerThread
from miniscada.plant.simulator import PlantSimulator
from miniscada.scada.core import Scada
from miniscada.scada.web import WebServer


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    web = tmp_path_factory.mktemp("site")
    (web / "index.html").write_text("<!doctype html><title>test page</title>")
    (web / "js").mkdir()
    (web / "js" / "app.js").write_text("export {};")
    (web.parent / "secret.txt").write_text("secret")
    (web / "notes.txt").write_text("not a served type")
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
    response, _ = post(app, "/api/ack", {})
    assert response.status == 200
    response, data = post(app, "/api/ack", {"id": "NOPE"})
    assert response.status == 400 and b"unknown alarm" in data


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
