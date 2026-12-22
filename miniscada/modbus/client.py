"""Blocking Modbus TCP client."""

import socket

from . import pdu
from .errors import ConnectionFailed, FrameError, ModbusException
from .mbap import HEADER_SIZE, decode_header, encode_frame


class ModbusClient:
    """One request at a time over one connection.

    Any transport or framing problem closes the socket, so a late reply can
    never be read as the answer to a later request. The next call reconnects.
    """

    def __init__(self, host="127.0.0.1", port=5020, unit_id=1, timeout=2.0, trace=None):
        self.host = host
        self.port = port
        self.unit_id = unit_id
        self.timeout = timeout
        self.trace = trace          # optional callable(direction, frame_bytes)
        self._socket = None
        self._transaction_id = 0

    @property
    def connected(self):
        return self._socket is not None

    def connect(self):
        if self._socket is not None:
            return
        try:
            self._socket = socket.create_connection((self.host, self.port), self.timeout)
        except OSError as error:
            raise ConnectionFailed(f"cannot connect to {self.host}:{self.port}: {error}") from error

    def close(self):
        if self._socket is not None:
            self._socket.close()
            self._socket = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _receive(self, size):
        data = b""
        while len(data) < size:
            chunk = self._socket.recv(size - len(data))
            if not chunk:
                raise ConnectionFailed("the server closed the connection")
            data += chunk
        return data

    def request(self, request_pdu):
        """Send one PDU and return the parsed result."""
        self.connect()
        self._transaction_id = (self._transaction_id + 1) & 0xFFFF
        frame = encode_frame(self._transaction_id, self.unit_id, request_pdu)
        try:
            self._socket.sendall(frame)
            header = self._receive(HEADER_SIZE)
            transaction_id, size, unit_id = decode_header(header)
            body = self._receive(size)
            if self.trace:
                self.trace("tx", frame)
                self.trace("rx", header + body)
            if transaction_id != self._transaction_id or unit_id != self.unit_id:
                raise FrameError("reply does not match the request")
            return pdu.parse_response(request_pdu, body)
        except ModbusException:
            raise                   # a well-formed answer: keep the connection
        except OSError as error:
            self.close()
            raise ConnectionFailed(f"connection lost: {error}") from error
        except (FrameError, ConnectionFailed):
            self.close()
            raise

    def read_coils(self, address, count):
        return self.request(pdu.read_request(pdu.READ_COILS, address, count))

    def read_discrete_inputs(self, address, count):
        return self.request(pdu.read_request(pdu.READ_DISCRETE_INPUTS, address, count))

    def read_holding_registers(self, address, count):
        return self.request(pdu.read_request(pdu.READ_HOLDING_REGISTERS, address, count))

    def read_input_registers(self, address, count):
        return self.request(pdu.read_request(pdu.READ_INPUT_REGISTERS, address, count))

    def write_coil(self, address, value):
        self.request(pdu.write_coil_request(address, value))

    def write_register(self, address, value):
        self.request(pdu.write_register_request(address, value))

    def write_coils(self, address, values):
        self.request(pdu.write_coils_request(address, list(values)))

    def write_registers(self, address, values):
        self.request(pdu.write_registers_request(address, list(values)))
