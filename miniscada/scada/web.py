"""HTTP server: the dashboard files, a live event stream and operator commands.

    GET  /api/meta      description of the plant
    GET  /api/stream    server-sent events, one message per poll
    POST /api/command   {"type": ...}
    POST /api/ack       {"alarms": [{"id": "...", "occurrence": 1}, ...]}

There are no user accounts. The server listens on the local machine only and
refuses requests that another web site could make a browser send.
"""

import json
import logging
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .core import CommandError
from .meta import meta

log = logging.getLogger(__name__)

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
}
MAX_BODY = 4096
MAX_STREAMS = 16
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class WebServer:
    """Poll the SCADA on one thread and serve browsers on others."""

    def __init__(self, scada, web_dir, host="127.0.0.1", port=8000, interval=0.5, allow_hosts=(),
                 request_timeout=10):
        self.scada = scada
        self.web_dir = Path(web_dir).resolve()
        self.interval = interval
        self.allowed_hosts = {"localhost", "127.0.0.1", "::1", host.lower(),
                              *(h.lower() for h in allow_hosts)}
        self.sequence = 0
        self.changed = threading.Condition()
        self.streams = 0
        self.stopping = threading.Event()
        # a client that stops half way through a request is dropped
        handler = type("Handler", (_Handler,), {"timeout": request_timeout})
        self.http = ThreadingHTTPServer((host, port), handler)
        self.http.daemon_threads = True
        self.http.app = self
        self._threads = []

    @property
    def port(self):
        return self.http.server_address[1]

    def start(self):
        self.scada.poll()
        for target in (self._poll_loop, self.http.serve_forever):
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            self._threads.append(thread)

    def announce(self):
        """Tell the open streams there is something new."""
        with self.changed:
            self.sequence += 1
            self.changed.notify_all()

    def _poll_loop(self):
        while not self.stopping.wait(self.interval):
            try:
                self.scada.poll()
            except Exception:              # a bug must not freeze the display silently
                log.exception("poll failed")
                continue
            self.announce()

    def stop(self):
        self.stopping.set()
        with self.changed:
            self.changed.notify_all()
        self.http.shutdown()
        self.http.server_close()
        for thread in self._threads:
            thread.join(timeout=5)


def _shown_alarms(payload):
    """The (id, occurrence) pairs of an acknowledge request, or CommandError."""
    rows = payload.get("alarms")
    if not isinstance(rows, list) or not all(
            isinstance(row, dict) and isinstance(row.get("id"), str)
            and type(row.get("occurrence")) is int for row in rows):
        raise CommandError('send {"alarms": [{"id": ..., "occurrence": ...}]}')
    return [(row["id"], row["occurrence"]) for row in rows]


class _Handler(BaseHTTPRequestHandler):
    server_version = "miniscada"
    sys_version = ""

    @property
    def app(self):
        return self.server.app

    def log_message(self, format, *args):
        log.debug("%s %s", self.address_string(), format % args)

    # -- replies ------------------------------------------------------------------
    def _send(self, status, body, content_type="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in SECURITY_HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, payload):
        self._send(status, json.dumps(payload, allow_nan=False).encode())

    def _fail(self, status, reason):
        self._json(status, {"error": reason})

    def _host_allowed(self):
        """Stops DNS rebinding: a foreign name that resolves to this machine."""
        try:
            name = urlsplit("//" + self.headers.get("Host", "")).hostname
        except ValueError:
            name = None
        if name in self.app.allowed_hosts:
            return True
        self._fail(HTTPStatus.FORBIDDEN, "host not allowed")
        return False

    def _same_origin(self):
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        try:
            return urlsplit(origin).netloc == self.headers.get("Host")
        except ValueError:
            return False

    # -- GET ------------------------------------------------------------------------
    def do_GET(self):
        if not self._host_allowed():
            return
        try:
            path = unquote(urlsplit(self.path).path)
        except ValueError:
            self._fail(HTTPStatus.BAD_REQUEST, "bad address")
            return
        if path == "/mode.json":           # the static copy of this file says false
            self._json(HTTPStatus.OK, {"live": True})
        elif path == "/api/meta":
            self._json(HTTPStatus.OK, meta(live=True))
        elif path == "/api/stream":
            if self.headers.get("Sec-Fetch-Site") == "cross-site" or not self._same_origin():
                self._fail(HTTPStatus.FORBIDDEN, "cross-origin request")
            else:
                self._stream()
        else:
            self._static(path)

    def _static(self, path):
        relative = path[1:] if path != "/" else "index.html"
        try:
            target = (self.app.web_dir / relative).resolve()
            allowed = (target.is_relative_to(self.app.web_dir) and target.is_file()
                       and target.suffix in CONTENT_TYPES)
        except (OSError, ValueError):
            allowed = False
        if not allowed:
            self._fail(HTTPStatus.NOT_FOUND, "not found")
            return
        self._send(HTTPStatus.OK, target.read_bytes(), CONTENT_TYPES[target.suffix])

    def _stream(self):
        app = self.app
        with app.changed:
            if app.streams >= MAX_STREAMS:
                self._fail(HTTPStatus.SERVICE_UNAVAILABLE, "too many viewers")
                return
            app.streams += 1
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream")
            for name, value in SECURITY_HEADERS.items():
                self.send_header(name, value)
            self.end_headers()
            event_id, history_time, generation = 0, -1, None
            while not app.stopping.is_set():
                sequence = app.sequence
                first = generation != app.scada.generation
                if first:                     # new viewer, or the history restarted
                    generation = app.scada.generation
                    event_id, history_time = 0, -1
                events = app.scada.events(after=event_id)
                history = [row for row in app.scada.history() if row["t"] > history_time]
                message = {"reset": first, "frame": app.scada.frame(),
                           "events": events, "history": history}
                self.wfile.write(b"data: " + json.dumps(message, allow_nan=False).encode() + b"\n\n")
                self.wfile.flush()
                if events:
                    event_id = events[-1]["id"]
                if history:
                    history_time = history[-1]["t"]
                # Send again after the next poll or operator action, and at least
                # once a second, so a slow poll is not taken for a dead server.
                with app.changed:
                    app.changed.wait_for(
                        lambda: app.sequence != sequence or app.stopping.is_set(), timeout=1)
        except (ConnectionError, TimeoutError):
            pass                           # the browser went away
        finally:
            with app.changed:
                app.streams -= 1

    # -- POST --------------------------------------------------------------------
    def do_POST(self):
        if not self._host_allowed():
            return
        if not self._same_origin():
            self._fail(HTTPStatus.FORBIDDEN, "cross-origin request")
            return
        if self.headers.get_content_type() != "application/json":
            self._fail(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "send application/json")
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            self._fail(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "body too large or length missing")
            return
        try:
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError
        except TimeoutError:
            self.close_connection = True
            return
        except (ValueError, RecursionError):
            self._fail(HTTPStatus.BAD_REQUEST, "not a JSON object")
            return
        try:
            path = urlsplit(self.path).path
        except ValueError:
            self._fail(HTTPStatus.BAD_REQUEST, "bad address")
            return
        try:
            if path == "/api/command":
                self.app.scada.command(payload)
            elif path == "/api/ack":
                self.app.scada.acknowledge_shown(_shown_alarms(payload))
            else:
                self._fail(HTTPStatus.NOT_FOUND, "not found")
                return
        except CommandError as error:
            self.app.announce()          # part of it may have happened
            self._fail(HTTPStatus.BAD_REQUEST, str(error))
            return
        self.app.announce()
        self._json(HTTPStatus.OK, {"ok": True})
