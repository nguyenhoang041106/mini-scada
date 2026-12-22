"""MBAP header and stream framing for Modbus TCP.

    transaction id (2) | protocol id = 0 (2) | length (2) | unit id (1) | PDU

"length" counts the unit id and the PDU. TCP already protects the bytes, so
unlike Modbus RTU there is no CRC.
"""

import struct
from typing import NamedTuple

from .errors import FrameError
from .pdu import MAX_PDU

HEADER = struct.Struct(">HHHB")
HEADER_SIZE = HEADER.size


class Frame(NamedTuple):
    transaction_id: int
    unit_id: int
    pdu: bytes


def encode_frame(transaction_id, unit_id, pdu):
    return HEADER.pack(transaction_id, 0, len(pdu) + 1, unit_id) + pdu


def decode_header(header):
    """Return (transaction_id, pdu_length, unit_id) or raise FrameError."""
    transaction_id, protocol_id, length, unit_id = HEADER.unpack(header)
    if protocol_id != 0:
        raise FrameError(f"protocol id {protocol_id} is not Modbus")
    if not 2 <= length <= MAX_PDU + 1:
        raise FrameError(f"length field {length} is out of range")
    return transaction_id, length - 1, unit_id


class FrameDecoder:
    """Cut a TCP byte stream into frames. TCP may split or join messages."""

    def __init__(self):
        self._buffer = bytearray()

    def feed(self, data):
        """Return the complete frames. A bad header raises FrameError, after the
        good frames in front of it have been returned."""
        self._buffer += data
        frames = []
        while len(self._buffer) >= HEADER_SIZE:
            try:
                transaction_id, size, unit_id = decode_header(bytes(self._buffer[:HEADER_SIZE]))
            except FrameError:
                if frames:
                    break
                raise
            end = HEADER_SIZE + size
            if len(self._buffer) < end:
                break
            frames.append(Frame(transaction_id, unit_id, bytes(self._buffer[HEADER_SIZE:end])))
            del self._buffer[:end]
        return frames
