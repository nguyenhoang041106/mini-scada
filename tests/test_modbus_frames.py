"""Frames checked against the worked examples in the Modbus Application
Protocol Specification V1.1b3 (sections 6.1 to 6.12 and 7)."""

import random

import pytest

from miniscada.modbus import pdu
from miniscada.modbus.datastore import DataStore
from miniscada.modbus.errors import FrameError, ModbusException
from miniscada.modbus.mbap import FrameDecoder, encode_frame


def bits(byte_values, count):
    return [bool((byte_values[i // 8] >> (i % 8)) & 1) for i in range(count)]


def spec_store():
    """A datastore preloaded with the values used in the specification."""
    store = DataStore(coils=2000, discrete_inputs=2000, holding=200, inputs=200)
    store.write("coils", 0x13, bits([0xCD, 0x6B, 0x05], 19))
    store.write("discrete_inputs", 0xC4, bits([0xAC, 0xDB, 0x35], 22))
    store.write("holding", 0x6B, [0x022B, 0x0000, 0x0064])
    store.write("inputs", 0x08, [0x000A])
    return store


SPEC_EXAMPLES = [
    # name, request PDU, response PDU
    ("fc01", "01 00 13 00 13", "01 03 cd 6b 05"),
    ("fc02", "02 00 c4 00 16", "02 03 ac db 35"),
    ("fc03", "03 00 6b 00 03", "03 06 02 2b 00 00 00 64"),
    ("fc04", "04 00 08 00 01", "04 02 00 0a"),
    ("fc05", "05 00 ac ff 00", "05 00 ac ff 00"),
    ("fc06", "06 00 01 00 03", "06 00 01 00 03"),
    ("fc15", "0f 00 13 00 0a 02 cd 01", "0f 00 13 00 0a"),
    ("fc16", "10 00 01 00 02 04 00 0a 01 02", "10 00 01 00 02"),
]


@pytest.mark.parametrize("name,request_hex,response_hex", SPEC_EXAMPLES,
                         ids=[e[0] for e in SPEC_EXAMPLES])
def test_server_answers_spec_example(name, request_hex, response_hex):
    response = pdu.handle_request(bytes.fromhex(request_hex), spec_store())
    assert response == bytes.fromhex(response_hex)


def test_client_builds_spec_requests():
    assert pdu.read_request(pdu.READ_COILS, 0x13, 0x13) == bytes.fromhex("01 00 13 00 13")
    assert pdu.read_request(pdu.READ_DISCRETE_INPUTS, 0xC4, 0x16) == bytes.fromhex("02 00 c4 00 16")
    assert pdu.read_request(pdu.READ_HOLDING_REGISTERS, 0x6B, 3) == bytes.fromhex("03 00 6b 00 03")
    assert pdu.read_request(pdu.READ_INPUT_REGISTERS, 8, 1) == bytes.fromhex("04 00 08 00 01")
    assert pdu.write_coil_request(0xAC, True) == bytes.fromhex("05 00 ac ff 00")
    assert pdu.write_register_request(1, 3) == bytes.fromhex("06 00 01 00 03")
    assert pdu.write_coils_request(0x13, bits([0xCD, 0x01], 10)) == bytes.fromhex("0f 00 13 00 0a 02 cd 01")
    assert pdu.write_registers_request(1, [0x000A, 0x0102]) == bytes.fromhex("10 00 01 00 02 04 00 0a 01 02")


def test_client_parses_spec_responses():
    request = bytes.fromhex("01 00 13 00 13")
    assert pdu.parse_response(request, bytes.fromhex("01 03 cd 6b 05")) == bits([0xCD, 0x6B, 0x05], 19)
    request = bytes.fromhex("03 00 6b 00 03")
    assert pdu.parse_response(request, bytes.fromhex("03 06 02 2b 00 00 00 64")) == [555, 0, 100]


def test_writes_change_the_datastore():
    store = spec_store()
    pdu.handle_request(bytes.fromhex("10 00 01 00 02 04 00 0a 01 02"), store)
    assert store.read("holding", 1, 2) == [10, 258]
    pdu.handle_request(bytes.fromhex("0f 00 13 00 0a 02 cd 01"), store)
    assert store.read("coils", 0x13, 10) == bits([0xCD, 0x01], 10)


@pytest.mark.parametrize("request_hex,response_hex", [
    # unsupported function code -> 01 ILLEGAL FUNCTION
    ("07", "87 01"),
    ("2b 0e 01 00", "ab 01"),
    # spec section 7: read coil 0x04A1 on a device that does not have it
    ("01 04 a1 00 01", "81 02"),
    ("03 00 c7 00 02", "83 02"),          # runs off the end of the table
    ("03 ff ff 00 7d", "83 02"),          # address + count overflows 16 bits
    ("06 ff ff 00 01", "86 02"),
    # quantity outside the limits in the specification -> 03
    ("01 00 00 00 00", "81 03"),
    ("01 00 00 07 d1", "81 03"),          # 2001 coils
    ("03 00 00 00 7e", "83 03"),          # 126 registers
    ("04 00 00 00 00", "84 03"),
    ("03 ff ff 00 7e", "83 03"),          # quantity is checked before address
    ("05 00 ac 12 34", "85 03"),          # coil value must be 0000 or FF00
    ("0f 00 00 00 0a 01 cd", "8f 03"),    # byte count does not match quantity
    ("10 00 00 00 02 04 00 0a", "90 03"), # data shorter than byte count
    ("10 00 00 00 7c f8" + " 00" * 248, "90 03"),  # 124 registers
    ("03 00 00", "83 03"),                # truncated
    ("03 00 00 00 01 00", "83 03"),       # trailing byte
])
def test_server_exception_responses(request_hex, response_hex):
    store = DataStore(coils=200, discrete_inputs=200, holding=200, inputs=200)
    assert pdu.handle_request(bytes.fromhex(request_hex), store) == bytes.fromhex(response_hex)


def test_rejected_write_changes_nothing():
    store = DataStore(coils=10, discrete_inputs=10, holding=4, inputs=4)
    response = pdu.handle_request(pdu.write_registers_request(3, [7, 8]), store)
    assert response == bytes.fromhex("90 02")
    assert store.read("holding", 0, 4) == [0, 0, 0, 0]


def test_server_never_crashes_on_random_pdus():
    rng = random.Random(1)
    store = DataStore(coils=100, discrete_inputs=100, holding=100, inputs=100)
    for _ in range(20000):
        body = bytes([rng.choice([1, 2, 3, 4, 5, 6, 15, 16, rng.randrange(1, 128)])])
        body += rng.randbytes(rng.randrange(0, 12))
        response = pdu.handle_request(body, store)
        assert response[0] in (body[0], body[0] | 0x80)


def test_client_raises_on_exception_response():
    with pytest.raises(ModbusException) as info:
        pdu.parse_response(pdu.read_request(3, 0, 1), bytes.fromhex("83 02"))
    assert info.value.code == 2


@pytest.mark.parametrize("request_pdu,response_hex", [
    (bytes.fromhex("03 00 00 00 02"), "04 04 00 01 00 02"),  # wrong function
    (bytes.fromhex("03 00 00 00 02"), "03 02 00 01"),        # too few registers
    (bytes.fromhex("03 00 00 00 02"), "03 04 00 01"),        # short data
    (bytes.fromhex("01 00 00 00 09"), "01 01 ff"),           # too few coil bytes
    (bytes.fromhex("06 00 01 00 03"), "06 00 01 00 04"),     # echo differs
    (bytes.fromhex("10 00 01 00 02 04 00 0a 01 02"), "10 00 01 00 03"),
    (bytes.fromhex("03 00 00 00 01"), ""),
])
def test_client_rejects_malformed_responses(request_pdu, response_hex):
    with pytest.raises(FrameError):
        pdu.parse_response(request_pdu, bytes.fromhex(response_hex))


def test_values_outside_range_are_rejected_when_building():
    with pytest.raises(ValueError):
        pdu.write_register_request(0, 0x10000)
    with pytest.raises(ValueError):
        pdu.write_register_request(0, -1)
    with pytest.raises(ValueError):
        pdu.read_request(3, 0, 126)
    with pytest.raises(ValueError):
        pdu.read_request(3, 0x10000, 1)
    with pytest.raises(ValueError):
        pdu.write_coils_request(0, [])
    with pytest.raises(ValueError):
        pdu.write_registers_request(0, [0] * 124)


def test_mbap_header_layout():
    frame = encode_frame(0x0102, 0x11, bytes.fromhex("03 00 6b 00 03"))
    # transaction, protocol 0, length = unit + PDU, unit, PDU
    assert frame == bytes.fromhex("01 02 00 00 00 06 11 03 00 6b 00 03")


def test_decoder_handles_split_and_joined_segments():
    frames = encode_frame(1, 1, b"\x03\x00\x00\x00\x01") + encode_frame(2, 1, b"\x01\x00\x00\x00\x08")
    decoder = FrameDecoder()
    seen = []
    for i in range(len(frames)):
        seen += decoder.feed(frames[i:i + 1])
    assert [(f.transaction_id, f.pdu[0]) for f in seen] == [(1, 3), (2, 1)]
    assert [f.transaction_id for f in FrameDecoder().feed(frames)] == [1, 2]


@pytest.mark.parametrize("header", [
    "00 01 00 01 00 06 01",  # protocol id is not 0
    "00 01 00 00 00 00 01",  # length 0
    "00 01 00 00 00 01 01",  # length with no function code
    "00 01 00 00 00 ff 01",  # longer than the largest legal PDU
])
def test_decoder_rejects_bad_headers(header):
    with pytest.raises(FrameError):
        FrameDecoder().feed(bytes.fromhex(header) + bytes(10))
