import socket
import time

import pytest

from miniscada.modbus.client import ModbusClient
from miniscada.modbus.datastore import DataStore
from miniscada.modbus.errors import FrameError, ModbusError, ModbusException
from miniscada.modbus.mbap import encode_frame
from miniscada.modbus.server import ServerThread


@pytest.fixture
def store():
    s = DataStore(coils=64, discrete_inputs=64, holding=200, inputs=200)
    s.write("inputs", 0, [11, 22, 33])
    s.write("discrete_inputs", 0, [True, False, True])
    return s


@pytest.fixture
def server(store):
    with ServerThread(store, host="127.0.0.1", port=0) as running:
        yield running


def test_client_and_server_round_trip(server, store):
    with ModbusClient("127.0.0.1", server.port) as client:
        client.write_register(5, 1234)
        client.write_registers(6, [1, 2, 3])
        client.write_coil(3, True)
        client.write_coils(4, [True, False, True])
        assert client.read_holding_registers(5, 4) == [1234, 1, 2, 3]
        assert client.read_coils(3, 4) == [True, True, False, True]
        assert client.read_input_registers(0, 3) == [11, 22, 33]
        assert client.read_discrete_inputs(0, 3) == [True, False, True]
        assert client.read_holding_registers(0, 125)[5] == 1234


def test_exception_keeps_the_connection_usable(server):
    with ModbusClient("127.0.0.1", server.port) as client:
        with pytest.raises(ModbusException) as info:
            client.read_holding_registers(199, 2)
        assert info.value.code == 2
        assert client.read_input_registers(0, 1) == [11]


def test_two_requests_in_one_segment(server):
    with socket.create_connection(("127.0.0.1", server.port), timeout=2) as sock:
        sock.sendall(encode_frame(7, 1, bytes.fromhex("04 00 00 00 01"))
                     + encode_frame(8, 1, bytes.fromhex("04 00 01 00 01")))
        reply = b""
        while len(reply) < 22:
            reply += sock.recv(100)
    assert reply == (bytes.fromhex("00 07 00 00 00 05 01 04 02 00 0b")
                     + bytes.fromhex("00 08 00 00 00 05 01 04 02 00 16"))


def test_server_drops_bad_frames_and_keeps_serving(server):
    with socket.create_connection(("127.0.0.1", server.port), timeout=2) as sock:
        sock.sendall(b"GET / HTTP/1.1\r\n\r\n")
        assert sock.recv(100) == b""  # closed
    with ModbusClient("127.0.0.1", server.port) as client:
        assert client.read_input_registers(0, 1) == [11]


def test_connection_limit(store):
    with ServerThread(store, host="127.0.0.1", port=0, max_clients=2) as server:
        first = ModbusClient("127.0.0.1", server.port)
        second = ModbusClient("127.0.0.1", server.port)
        third = ModbusClient("127.0.0.1", server.port, timeout=1)
        assert first.read_input_registers(0, 1) == [11]
        assert second.read_input_registers(0, 1) == [11]
        with pytest.raises(ModbusError):
            third.read_input_registers(0, 1)
        first.close()
        second.close()


def test_client_reconnects_after_the_server_restarts(store):
    server = ServerThread(store, host="127.0.0.1", port=0)
    server.start()
    port = server.port
    client = ModbusClient("127.0.0.1", port, timeout=1)
    assert client.read_input_registers(0, 1) == [11]
    server.stop()
    with pytest.raises(ModbusError):
        client.read_input_registers(0, 1)
    server = ServerThread(store, host="127.0.0.1", port=port)
    server.start()
    try:
        assert client.read_input_registers(0, 1) == [11]
    finally:
        client.close()
        server.stop()


def test_client_refuses_a_reply_for_another_transaction():
    """A stale reply must never be taken as the answer to a new request."""
    import threading

    listener = socket.create_server(("127.0.0.1", 0))

    def bad_server():
        conn, _ = listener.accept()
        conn.recv(100)
        conn.sendall(encode_frame(999, 1, bytes.fromhex("04 02 00 0b")))
        time.sleep(0.5)
        conn.close()

    thread = threading.Thread(target=bad_server, daemon=True)
    thread.start()
    with ModbusClient("127.0.0.1", listener.getsockname()[1], timeout=1) as client:
        with pytest.raises(FrameError):
            client.read_input_registers(0, 1)
        assert not client.connected
    listener.close()
