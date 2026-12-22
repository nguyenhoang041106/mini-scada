"""Check our Modbus against implementations we did not write.

pymodbus (the usual Python library), mbpoll (built on libmodbus, in C) and the
Wireshark dissector (tshark). Each test is skipped if its tool is missing.
"""

import random
import shutil
import socket
import struct
import subprocess

import pytest

from miniscada.modbus import pdu
from miniscada.modbus.client import ModbusClient
from miniscada.modbus.datastore import DataStore
from miniscada.modbus.errors import ModbusException
from miniscada.modbus.mbap import encode_frame
from miniscada.modbus.server import ServerThread

from .reference_tools import (COILS, DISCRETE, HOLDING, INPUTS, SIZE, PymodbusServer,
                              raw_exchange, write_pcap)


def our_store():
    store = DataStore(coils=SIZE, discrete_inputs=SIZE, holding=SIZE, inputs=SIZE)
    store.write("coils", 0, COILS)
    store.write("discrete_inputs", 0, DISCRETE)
    store.write("holding", 0, HOLDING)
    store.write("inputs", 0, INPUTS)
    return store


@pytest.fixture
def our_server():
    with ServerThread(our_store(), host="127.0.0.1", port=0) as server:
        yield server


def test_pymodbus_client_against_our_server(our_server):
    pytest.importorskip("pymodbus")
    from pymodbus.client import ModbusTcpClient

    client = ModbusTcpClient("127.0.0.1", port=our_server.port)
    assert client.connect()
    try:
        assert client.read_holding_registers(10, count=5).registers == HOLDING[10:15]
        assert client.read_input_registers(0, count=125).registers == INPUTS[:125]
        assert client.read_discrete_inputs(0, count=20).bits[:20] == DISCRETE[:20]
        assert not client.write_coil(7, True).isError()
        assert not client.write_coils(8, [True, False, True]).isError()
        assert client.read_coils(7, count=4).bits[:4] == [True, True, False, True]
        assert not client.write_register(3, 65535).isError()
        assert not client.write_registers(4, [1, 2]).isError()
        assert client.read_holding_registers(3, count=3).registers == [65535, 1, 2]
        reply = client.read_holding_registers(SIZE - 1, count=2)
        assert reply.isError() and reply.exception_code == 2
    finally:
        client.close()


def test_our_client_against_pymodbus_server():
    pytest.importorskip("pymodbus")
    with PymodbusServer() as server, ModbusClient("127.0.0.1", server.port) as client:
        assert client.read_holding_registers(10, 5) == HOLDING[10:15]
        assert client.read_input_registers(0, 125) == INPUTS[:125]
        assert client.read_discrete_inputs(3, 17) == DISCRETE[3:20]
        client.write_coil(7, True)
        client.write_coils(8, [True, False, True])
        assert client.read_coils(7, 4) == [True, True, False, True]
        client.write_register(3, 65535)
        client.write_registers(4, [1, 2])
        assert client.read_holding_registers(3, 3) == [65535, 1, 2]
        with pytest.raises(ModbusException) as info:
            client.read_holding_registers(SIZE - 1, 2)
        assert info.value.code == 2


def test_request_bytes_match_pymodbus_encoder():
    pytest.importorskip("pymodbus")
    from pymodbus.framer import FramerSocket
    from pymodbus.pdu import DecodePDU
    from pymodbus.pdu import bit_message as bit
    from pymodbus.pdu import register_message as reg

    framer = FramerSocket(DecodePDU(False))
    bools = [True, False, True, True, False, False, True, False, True, True]
    pairs = [
        (bit.ReadCoilsRequest(address=19, count=19), pdu.read_request(1, 19, 19)),
        (bit.ReadDiscreteInputsRequest(address=196, count=22), pdu.read_request(2, 196, 22)),
        (reg.ReadHoldingRegistersRequest(address=107, count=3), pdu.read_request(3, 107, 3)),
        (reg.ReadInputRegistersRequest(address=8, count=1), pdu.read_request(4, 8, 1)),
        (bit.WriteSingleCoilRequest(address=172, bits=[True]), pdu.write_coil_request(172, True)),
        (reg.WriteSingleRegisterRequest(address=1, registers=[3]), pdu.write_register_request(1, 3)),
        (bit.WriteMultipleCoilsRequest(address=19, bits=bools), pdu.write_coils_request(19, bools)),
        (reg.WriteMultipleRegistersRequest(address=1, registers=[10, 258]),
         pdu.write_registers_request(1, [10, 258])),
    ]
    for theirs, ours in pairs:
        theirs.transaction_id, theirs.dev_id = 0x1234, 1
        assert framer.buildFrame(theirs) == encode_frame(0x1234, 1, ours), type(theirs).__name__


def random_requests(count, seed):
    """Well-formed requests, including out-of-range addresses and quantities."""
    rng = random.Random(seed)
    address = lambda: rng.choice([rng.randrange(SIZE), rng.randrange(SIZE - 5, SIZE + 5)])
    for _ in range(count):
        function = rng.choice([1, 2, 3, 4, 5, 6, 15, 16])
        if function <= 4:
            limit = 2000 if function <= 2 else 125
            quantity = rng.choice([rng.randrange(1, 20), 0, limit, limit + 1])
            yield struct.pack(">BHH", function, address(), quantity)
        elif function == 5:
            yield struct.pack(">BHH", 5, address(), rng.choice([0, 0xFF00]))
        elif function == 6:
            yield struct.pack(">BHH", 6, address(), rng.randrange(65536))
        elif function == 15:
            values = [rng.random() < 0.5 for _ in range(rng.randrange(1, 40))]
            yield pdu.write_coils_request(address(), values)
        else:
            values = [rng.randrange(65536) for _ in range(rng.randrange(1, 20))]
            yield pdu.write_registers_request(address(), values)


def test_replies_match_pymodbus_server_byte_for_byte(our_server):
    """Send identical requests to both servers; the replies must be identical."""
    pytest.importorskip("pymodbus")
    with PymodbusServer() as theirs:
        with socket.create_connection(("127.0.0.1", our_server.port), 2) as a, \
                socket.create_connection(("127.0.0.1", theirs.port), 2) as b:
            for number, request in enumerate(random_requests(1500, seed=7)):
                ours = raw_exchange(a, number, request)
                reference = raw_exchange(b, number, request)
                assert ours == reference, f"request {request.hex(' ')}"


@pytest.mark.skipif(not shutil.which("mbpoll"), reason="mbpoll is not installed")
def test_mbpoll_reads_and_writes_our_server(our_server):
    def mbpoll(*args, values=()):
        command = ["mbpoll", "-m", "tcp", "-p", str(our_server.port), "-a", "1", "-0",
                   "-1", "-q", *args, "127.0.0.1", *values]
        result = subprocess.run(command, capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stdout + result.stderr
        rows = {}
        for line in result.stdout.splitlines():
            if line.startswith("["):
                key, value = line.split(":", 1)
                rows[int(key.strip("[]"))] = int(value.split()[0])
        return rows

    assert mbpoll("-t", "3", "-r", "4", "-c", "3") == {4: 1004, 5: 1005, 6: 1006}
    assert mbpoll("-t", "1", "-r", "0", "-c", "4") == {0: 1, 1: 0, 2: 0, 3: 1}
    mbpoll("-t", "4", "-r", "20", values=("111", "222"))
    assert mbpoll("-t", "4", "-r", "20", "-c", "2") == {20: 111, 21: 222}
    mbpoll("-t", "0", "-r", "30", values=("1", "0", "1"))
    assert mbpoll("-t", "0", "-r", "30", "-c", "3") == {30: 1, 31: 0, 32: 1}


@pytest.mark.skipif(not shutil.which("tshark"), reason="tshark is not installed")
def test_wireshark_decodes_our_frames(our_server, tmp_path):
    captured = []
    with ModbusClient("127.0.0.1", our_server.port,
                      trace=lambda direction, frame: captured.append((direction, frame))) as client:
        client.read_coils(0, 10)
        client.read_discrete_inputs(0, 10)
        client.read_holding_registers(107, 3)
        client.read_input_registers(8, 1)
        client.write_coil(5, True)
        client.write_register(6, 777)
        client.write_coils(10, [True, False, True])
        client.write_registers(20, [10, 258])
        with pytest.raises(ModbusException):
            client.read_holding_registers(SIZE, 1)

    path = tmp_path / "frames.pcap"
    write_pcap(path, captured)

    def tshark(*args):
        return subprocess.run(["tshark", "-r", str(path), "-d", "tcp.port==502,mbtcp", *args],
                              capture_output=True, text=True, check=True, timeout=30).stdout

    rows = [line.split("\t") for line in tshark(
        "-T", "fields", "-e", "tcp.dstport", "-e", "mbtcp.trans_id", "-e", "modbus.func_code",
        "-e", "modbus.reference_num", "-e", "modbus.exception_code").splitlines()]
    requests = [r for r in rows if r[0] == "502"]
    assert [int(r[2]) for r in requests] == [1, 2, 3, 4, 5, 6, 15, 16, 3]
    assert [int(r[1]) for r in requests] == list(range(1, 10))
    assert [int(r[3]) for r in requests] == [0, 0, 107, 8, 5, 6, 10, 20, SIZE]
    assert rows[-1][4] == "2"
    details = tshark("-V")
    assert "Malformed" not in details
    assert "Register 107 (UINT16): %d" % HOLDING[107] in details
    assert "Register 8 (UINT16): 1008" in details
