"""Asyncio Modbus TCP server."""

import asyncio
import contextlib
import logging
import threading

from .errors import FrameError
from .mbap import FrameDecoder, encode_frame
from .pdu import handle_request

log = logging.getLogger(__name__)


class ModbusServer:
    """Serve one DataStore.

    Every unit id is accepted and echoed back: the server is a single device
    reached directly over TCP, not a gateway to a serial line.
    """

    def __init__(self, store, host="127.0.0.1", port=5020, max_clients=16):
        self.store = store
        self.host = host
        self.port = port
        self.max_clients = max_clients
        self._server = None
        self._clients = {}                # writer -> when it last sent something

    async def start(self):
        self._server = await asyncio.start_server(self._serve, self.host, self.port)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self):
        if self._server is None:
            return
        self._server.close()
        for writer in list(self._clients):
            writer.transport.abort()
        await self._server.wait_closed()
        self._server = None

    async def _serve(self, reader, writer):
        loop = asyncio.get_running_loop()
        if len(self._clients) >= self.max_clients:
            # Make room by closing the one that has been silent longest, so that
            # forgotten connections cannot keep the SCADA out.
            idle = min(self._clients, key=self._clients.get)
            del self._clients[idle]
            idle.transport.abort()      # close() would wait for it to read its replies
        self._clients[writer] = loop.time()
        decoder = FrameDecoder()
        try:
            while data := await reader.read(1024):
                if writer in self._clients:
                    self._clients[writer] = loop.time()
                for frame in decoder.feed(data):
                    response = handle_request(frame.pdu, self.store)
                    writer.write(encode_frame(frame.transaction_id, frame.unit_id, response))
                await writer.drain()
                decoder.feed(b"")          # raises if a bad header followed
        except FrameError as error:
            # After a bad header the stream cannot be resynchronised.
            log.warning("closing connection: %s", error)
        except (ConnectionError, OSError):
            pass
        finally:
            self._clients.pop(writer, None)
            writer.close()


class ServerThread:
    """Run a ModbusServer on its own event loop (used by tests and tools)."""

    def __init__(self, store, **options):
        self._server = ModbusServer(store, **options)
        self._loop = None
        self._thread = None

    @property
    def port(self):
        return self._server.port

    def start(self):
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        try:
            self._call(self._server.start())
        except BaseException:
            self._halt()
            raise
        return self

    def stop(self):
        if self._loop is None:
            return
        self._call(self._server.stop())
        self._halt()

    def _call(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop).result(timeout=5)

    def _halt(self):
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=5)
        with contextlib.suppress(RuntimeError):
            self._loop.close()
        self._loop = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
