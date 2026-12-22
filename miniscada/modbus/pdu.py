"""Protocol Data Units: function code plus data, without any transport header.

Section numbers in comments refer to the Modbus Application Protocol
Specification V1.1b3.
"""

import struct

from .errors import (ILLEGAL_DATA_VALUE, ILLEGAL_FUNCTION, FrameError,
                     ModbusException)

READ_COILS = 0x01
READ_DISCRETE_INPUTS = 0x02
READ_HOLDING_REGISTERS = 0x03
READ_INPUT_REGISTERS = 0x04
WRITE_SINGLE_COIL = 0x05
WRITE_SINGLE_REGISTER = 0x06
WRITE_MULTIPLE_COILS = 0x0F
WRITE_MULTIPLE_REGISTERS = 0x10

MAX_PDU = 253
MAX_READ_BITS = 2000
MAX_READ_WORDS = 125
MAX_WRITE_BITS = 1968
MAX_WRITE_WORDS = 123

_READ_TABLES = {
    READ_COILS: ("coils", MAX_READ_BITS),
    READ_DISCRETE_INPUTS: ("discrete_inputs", MAX_READ_BITS),
    READ_HOLDING_REGISTERS: ("holding", MAX_READ_WORDS),
    READ_INPUT_REGISTERS: ("inputs", MAX_READ_WORDS),
}
_BIT_READS = (READ_COILS, READ_DISCRETE_INPUTS)


def pack_bits(values):
    """Pack booleans eight to a byte, first value in the least significant bit."""
    packed = bytearray((len(values) + 7) // 8)
    for index, value in enumerate(values):
        if value:
            packed[index // 8] |= 1 << (index % 8)
    return bytes(packed)


def unpack_bits(data, count):
    return [bool(data[i // 8] >> (i % 8) & 1) for i in range(count)]


# --- client side -----------------------------------------------------------

def _check_u16(value, name):
    if not 0 <= value <= 0xFFFF:
        raise ValueError(f"{name} {value} does not fit in 16 bits")


def _check_count(count, limit):
    if not 1 <= count <= limit:
        raise ValueError(f"quantity {count} is outside 1..{limit}")


def read_request(function, address, count):
    _check_u16(address, "address")
    _check_count(count, _READ_TABLES[function][1])
    return struct.pack(">BHH", function, address, count)


def write_coil_request(address, value):
    _check_u16(address, "address")
    return struct.pack(">BHH", WRITE_SINGLE_COIL, address, 0xFF00 if value else 0)


def write_register_request(address, value):
    _check_u16(address, "address")
    _check_u16(value, "value")
    return struct.pack(">BHH", WRITE_SINGLE_REGISTER, address, value)


def write_coils_request(address, values):
    _check_u16(address, "address")
    _check_count(len(values), MAX_WRITE_BITS)
    data = pack_bits(values)
    return struct.pack(">BHHB", WRITE_MULTIPLE_COILS, address, len(values), len(data)) + data


def write_registers_request(address, values):
    _check_u16(address, "address")
    _check_count(len(values), MAX_WRITE_WORDS)
    for value in values:
        _check_u16(value, "value")
    header = struct.pack(">BHHB", WRITE_MULTIPLE_REGISTERS, address, len(values), 2 * len(values))
    return header + struct.pack(f">{len(values)}H", *values)


def parse_response(request, response):
    """Check a response against its request and return the data read.

    Returns a list for the read functions and None for the writes.
    """
    if not response:
        raise FrameError("empty response")
    function = request[0]
    if response[0] == function | 0x80:
        if len(response) != 2:
            raise FrameError("malformed exception response")
        raise ModbusException(response[1], function)
    if response[0] != function:
        raise FrameError(f"asked function {function:02X}, got {response[0]:02X}")

    if function in _READ_TABLES:
        count = struct.unpack(">H", request[3:5])[0]
        size = (count + 7) // 8 if function in _BIT_READS else 2 * count
        if len(response) != 2 + size or response[1] != size:
            raise FrameError("response length does not match the quantity asked for")
        if function in _BIT_READS:
            return unpack_bits(response[2:], count)
        return list(struct.unpack(f">{count}H", response[2:]))

    # All four write responses echo the first five bytes of the request.
    if response != request[:5]:
        raise FrameError("write response does not echo the request")
    return None


# --- server side -----------------------------------------------------------

def _require(condition):
    if not condition:
        raise ModbusException(ILLEGAL_DATA_VALUE)


def _read(function, request, store):
    _require(len(request) == 5)
    address, count = struct.unpack(">HH", request[1:])
    table, limit = _READ_TABLES[function]
    _require(1 <= count <= limit)                 # quantity first (03) ...
    values = store.read(table, address, count)    # ... then address (02)
    data = pack_bits(values) if function in _BIT_READS else struct.pack(f">{count}H", *values)
    return bytes([function, len(data)]) + data


def _write_single(function, request, store):
    _require(len(request) == 5)
    address, value = struct.unpack(">HH", request[1:])
    if function == WRITE_SINGLE_COIL:
        _require(value in (0x0000, 0xFF00))
        store.write("coils", address, [value == 0xFF00])
    else:
        store.write("holding", address, [value])
    return request


def _write_multiple(function, request, store):
    _require(len(request) >= 6)
    address, count, size = struct.unpack(">HHB", request[1:6])
    data = request[6:]
    if function == WRITE_MULTIPLE_COILS:
        _require(1 <= count <= MAX_WRITE_BITS and size == (count + 7) // 8 == len(data))
        store.write("coils", address, unpack_bits(data, count))
    else:
        _require(1 <= count <= MAX_WRITE_WORDS and size == 2 * count == len(data))
        store.write("holding", address, struct.unpack(f">{count}H", data))
    return request[:5]


_HANDLERS = {
    **{f: _read for f in _READ_TABLES},
    WRITE_SINGLE_COIL: _write_single,
    WRITE_SINGLE_REGISTER: _write_single,
    WRITE_MULTIPLE_COILS: _write_multiple,
    WRITE_MULTIPLE_REGISTERS: _write_multiple,
}


def exception_response(function, code):
    return bytes([function | 0x80, code])


def handle_request(request, store):
    """Run one request PDU against the datastore and return the response PDU."""
    function = request[0]
    handler = _HANDLERS.get(function)
    if handler is None:
        return exception_response(function & 0x7F, ILLEGAL_FUNCTION)
    try:
        return handler(function, request, store)
    except ModbusException as error:
        return exception_response(function, error.code)
