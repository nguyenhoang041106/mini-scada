"""Helpers that wrap the independent Modbus implementations used as referees."""

import asyncio
import socket
import struct
import threading

from miniscada.modbus.mbap import encode_frame

# A multiple of 16: pymodbus stores bit tables in 16-bit words and rounds a
# table of 200 coils up to 208, which would make address 200 legal there.
SIZE = 208
COILS = [False] * SIZE
DISCRETE = [i % 3 == 0 for i in range(SIZE)]
HOLDING = [(i * 7) & 0xFFFF for i in range(SIZE)]
INPUTS = [(1000 + i) & 0xFFFF for i in range(SIZE)]


class PymodbusServer:
    """pymodbus serving the same tables as our DataStore, on its own thread."""

    def __enter__(self):
        from pymodbus.server import ModbusTcpServer
        from pymodbus.simulator import DataType, SimData, SimDevice

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        device = SimDevice(1, simdata=(
            [SimData(0, values=list(COILS), datatype=DataType.BITS)],
            [SimData(0, values=list(DISCRETE), datatype=DataType.BITS)],
            [SimData(0, values=list(HOLDING), datatype=DataType.REGISTERS)],
            [SimData(0, values=list(INPUTS), datatype=DataType.REGISTERS)],
        ))
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()

        async def start():
            server = ModbusTcpServer(device, address=("127.0.0.1", self.port))
            await server.serve_forever(background=True)
            return server

        self._server = asyncio.run_coroutine_threadsafe(start(), self._loop).result(5)
        return self

    def __exit__(self, *exc):
        asyncio.run_coroutine_threadsafe(self._server.shutdown(), self._loop).result(5)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(5)


def raw_exchange(sock, transaction_id, request_pdu):
    """Send bytes we built by hand and return the raw reply PDU."""
    sock.sendall(encode_frame(transaction_id, 1, request_pdu))
    header = b""
    while len(header) < 7:
        header += sock.recv(7 - len(header))
    length = struct.unpack(">H", header[4:6])[0]
    body = b""
    while len(body) < length - 1:
        body += sock.recv(length - 1 - len(body))
    assert header[:2] == struct.pack(">H", transaction_id)
    return body


def write_pcap(path, exchanges):
    """Wrap (direction, frame) pairs in IPv4/TCP packets so tshark can read them.

    Link type 101 is raw IP. Checksums are left at zero; tshark does not check
    them by default.
    """
    sequence = {"tx": 1, "rx": 1}
    with open(path, "wb") as out:
        out.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 101))
        for index, (direction, payload) in enumerate(exchanges):
            source, destination = (40000, 502) if direction == "tx" else (502, 40000)
            other = "rx" if direction == "tx" else "tx"
            tcp = struct.pack(">HHIIBBHHH", source, destination, sequence[direction],
                              sequence[other], 5 << 4, 0x18, 65535, 0, 0) + payload
            sequence[direction] += len(payload)
            ip = struct.pack(">BBHHHBBH4s4s", 0x45, 0, 20 + len(tcp), index, 0, 64, 6, 0,
                             bytes([127, 0, 0, 1]), bytes([127, 0, 0, 1])) + tcp
            out.write(struct.pack("<IIII", index, 0, len(ip), len(ip)) + ip)
