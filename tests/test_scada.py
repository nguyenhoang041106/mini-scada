"""The SCADA core talking to a real Modbus server in front of the simulator."""

import json

import pytest

from miniscada.modbus.client import ModbusClient
from miniscada.modbus.server import ServerThread
from miniscada.plant.simulator import PlantSimulator
from miniscada.scada import alarms as A
from miniscada.scada.core import CommandError, Scada


class Bench:
    def __init__(self, log_path=None):
        self.sim = PlantSimulator(seed=2)
        self.server = ServerThread(self.sim.store, host="127.0.0.1", port=0).start()
        self.client = ModbusClient("127.0.0.1", self.server.port, timeout=1)
        self.scada = Scada(self.client, log_path=log_path)

    def run(self, seconds, step=5.0):
        frame = None
        for _ in range(int(seconds / step)):
            self.sim.run(step, dt=0.5)
            frame = self.scada.poll()
        return frame

    def messages(self, kind=None):
        return [e["message"] for e in self.scada.events() if kind in (None, e["kind"])]

    def close(self):
        self.client.close()
        self.server.stop()


@pytest.fixture
def bench():
    b = Bench()
    b.run(120)
    yield b
    b.close()


def test_poll_reports_the_plant_as_read_over_modbus(bench):
    frame = bench.run(5)
    measured = bench.sim.plant.measurements()
    assert frame["comms"] is True
    assert frame["v"]["LT101"] == pytest.approx(measured["LT101"], abs=0.006)
    assert frame["v"]["AT301"] == pytest.approx(measured["AT301"], abs=0.006)
    assert frame["t"] == int(bench.sim.plant.time_s)
    assert frame["d"]["P401_RUN"] == 1
    assert frame["sp"]["SP_CL_SETPOINT"] == 1.0


def test_manual_transfer_is_bumpless_then_commands_work(bench):
    assert bench.sim.plant.pumps["P401"].running
    bench.scada.command({"type": "mode", "device": "P401", "auto": False})
    bench.run(10)
    assert bench.sim.plant.pumps["P401"].running, "switching to manual must not stop it"
    bench.scada.command({"type": "command", "device": "P401", "on": False})
    frame = bench.run(10)
    assert frame["d"]["P401_RUN"] == 0 and frame["d"]["P401_AUTO"] == 0
    assert "P401 stopped" in bench.messages("equipment")
    assert "P401 set to MANUAL" in bench.messages("operator")
    assert "P401 command: STOP" in bench.messages("operator")


@pytest.mark.parametrize("command", [
    {"type": "nonsense"},
    {"type": "mode", "device": "P999", "auto": True},
    {"type": "mode", "device": "P101", "auto": "yes"},
    {"type": "command", "device": "P401", "on": True},      # still in auto
    {"type": "setpoint", "name": "SP_NOPE", "value": 1},
    {"type": "setpoint", "name": "SP_CL_SETPOINT", "value": "1"},
    {"type": "setpoint", "name": "SP_CL_SETPOINT", "value": float("nan")},
    {"type": "setpoint", "name": "SP_CL_SETPOINT", "value": 99},
    {"type": "fault", "name": "MELTDOWN", "active": True},
    "not a dict",
])
def test_bad_commands_are_refused_and_change_nothing(bench, command):
    before = bench.sim.store.read("coils", 0, bench.sim.store.size("coils")), \
        bench.sim.store.read("holding", 0, bench.sim.store.size("holding"))
    with pytest.raises(CommandError):
        bench.scada.command(command)
    after = bench.sim.store.read("coils", 0, bench.sim.store.size("coils")), \
        bench.sim.store.read("holding", 0, bench.sim.store.size("holding"))
    assert before == after


def test_setpoint_change_is_written_and_logged(bench):
    bench.scada.command({"type": "setpoint", "name": "SP_CL_SETPOINT", "value": 1.25})
    frame = bench.run(5)
    assert frame["sp"]["SP_CL_SETPOINT"] == 1.25
    assert any("SP_CL_SETPOINT" in m and "1.25" in m for m in bench.messages("operator"))


def test_alarm_raise_acknowledge_and_clear(bench):
    bench.scada.command({"type": "fault", "name": "P401_TRIP", "active": True})
    frame = bench.run(10)
    row = next(a for a in frame["alarms"] if a["id"] == "XA-P401")
    assert row["state"] == A.UNACKED and row["priority"] == 1
    bench.scada.acknowledge("XA-P401")
    frame = bench.run(5)
    assert next(a for a in frame["alarms"] if a["id"] == "XA-P401")["state"] == A.ACKED
    bench.scada.command({"type": "fault", "name": "P401_TRIP", "active": False})
    bench.scada.command({"type": "reset"})
    frame = bench.run(10)
    assert all(a["id"] != "XA-P401" for a in frame["alarms"])
    assert [m for m in bench.messages("alarm") if "P-401" in m]


def test_lost_communication_raises_an_alarm_and_marks_data_stale(bench):
    bench.server.stop()
    frame = bench.scada.poll()
    frame = bench.scada.poll()
    assert frame["comms"] is False
    assert any(a["id"] == "COMMS" for a in frame["alarms"])
    with pytest.raises(CommandError):
        bench.scada.command({"type": "backwash"})
    bench.server = ServerThread(bench.sim.store, host="127.0.0.1", port=bench.client.port).start()
    frame = bench.run(5)
    assert frame["comms"] is True
    assert next(a for a in frame["alarms"] if a["id"] == "COMMS")["state"] == A.RETURNED


def test_stalled_controller_is_detected(bench):
    for _ in range(10):
        frame = bench.scada.poll()          # plant not stepping: heartbeat frozen
    assert any(a["id"] == "STALL" for a in frame["alarms"])


def test_history_and_event_cursor(bench):
    history = bench.scada.history()
    assert len(history) >= 10
    times = [row["t"] for row in history]
    assert times == sorted(times) and all(b - a >= 10 for a, b in zip(times, times[1:]))
    last = bench.scada.events()[-1]["id"]
    assert bench.scada.events(after=last) == []


def test_events_are_appended_to_a_file(tmp_path):
    bench = Bench(log_path=tmp_path / "events.jsonl")
    try:
        bench.run(10)
        bench.scada.command({"type": "backwash"})
        lines = (tmp_path / "events.jsonl").read_text().splitlines()
        assert any(json.loads(line)["kind"] == "operator" for line in lines)
    finally:
        bench.close()
