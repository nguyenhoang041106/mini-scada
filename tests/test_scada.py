"""The SCADA core talking to a real Modbus server in front of the simulator."""

import json
import socket
import threading
import time

import pytest

from miniscada.modbus.client import ModbusClient
from miniscada.modbus.server import ServerThread
from miniscada.plant import registers as R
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
    assert "P-401 stopped" in bench.messages("equipment")
    assert "P-401 set to MANUAL" in bench.messages("operator")
    assert "P-401 command: STOP" in bench.messages("operator")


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
    assert "Chlorine target: changed to 1.25 mg/L" in bench.messages("operator")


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
        lines = (tmp_path / "events.jsonl").read_text(encoding="utf-8").splitlines()
        assert any(json.loads(line)["kind"] == "operator" for line in lines)
    finally:
        bench.close()


# -- controller restart, sensors, operator requests ---------------------------

def restart_controller(bench):
    port = bench.server.port
    bench.server.stop()
    bench.sim = PlantSimulator(seed=2)
    bench.server = ServerThread(bench.sim.store, host="127.0.0.1", port=port).start()


def test_trends_and_alarms_carry_on_after_the_controller_restarts(bench):
    bench.run(1200)
    before = bench.scada.generation
    restart_controller(bench)
    bench.run(60)
    now = bench.scada.frame()["t"]
    history = bench.scada.history()
    assert history[-1]["t"] >= now - 10 and all(row["t"] <= now for row in history)
    assert bench.scada.generation == before + 1
    assert "Controller restarted: trend history cleared" in bench.messages("system")
    assert all(a["raised"] <= now for a in bench.scada.frame()["alarms"])


def test_a_failed_level_signal_holds_the_level_alarms(bench):
    bench.scada.command({"type": "fault", "name": "LT101_FAIL", "active": True})
    frame = bench.run(60)
    ids = {a["id"] for a in frame["alarms"]}
    assert "SF-LT101" in ids and not ids & {"LAL-101", "LAH-101"}


def test_a_travelling_valve_stays_on_course_when_taken_to_manual(bench):
    valve = bench.sim.plant.valves["XV401"]
    bench.scada.command({"type": "mode", "device": "XV401", "auto": False})
    bench.scada.command({"type": "command", "device": "XV401", "on": False})
    bench.run(10)
    bench.scada.command({"type": "mode", "device": "XV401", "auto": True})
    bench.sim.run(2, dt=0.5)
    bench.scada.poll()
    assert 0 < valve.position < 1, "test needs a half open valve"
    bench.scada.command({"type": "mode", "device": "XV401", "auto": False})
    bench.run(10)
    assert valve.is_open


def test_dosing_speed_does_not_jump_when_taken_to_manual(bench):
    before = bench.run(30)["v"]["P301_SPEED"]
    bench.scada.command({"type": "mode", "device": "P301", "auto": False})
    after = bench.run(10)["v"]["P301_SPEED"]
    assert after == pytest.approx(before, abs=0.2)


@pytest.mark.parametrize("name,value", [("SP_LT101_STOP", 62), ("SP_LT101_START", 82),
                                        ("SP_LT201_STOP", 78), ("SP_CL_SETPOINT", 10 ** 400)])
def test_setpoints_the_controller_would_not_keep_are_refused(bench, name, value):
    if name == "SP_LT101_START":
        bench.scada.command({"type": "setpoint", "name": "SP_LT101_STOP", "value": 70})
        value = 66
        bench.run(5)
    before = bench.run(5)["sp"]
    with pytest.raises(CommandError):
        bench.scada.command({"type": "setpoint", "name": name, "value": value})
    assert bench.run(5)["sp"] == before


def test_a_refused_backwash_says_why_and_is_not_logged_as_requested(bench):
    bench.scada.command({"type": "mode", "device": "XV201", "auto": False})
    bench.run(5)
    with pytest.raises(CommandError, match="XV-201 is in manual"):
        bench.scada.command({"type": "backwash"})
    assert "Backwash requested" not in bench.messages("operator")


def test_a_start_the_interlock_would_refuse_is_refused_with_the_reason(bench):
    bench.scada.command({"type": "mode", "device": "P202", "auto": False})
    bench.run(5)
    with pytest.raises(CommandError, match="interlock"):
        bench.scada.command({"type": "command", "device": "P202", "on": True})


def test_a_stuck_valve_raises_an_alarm_outside_a_backwash(bench):
    bench.scada.command({"type": "fault", "name": "XV202_STUCK", "active": True})
    bench.scada.command({"type": "mode", "device": "XV202", "auto": False})
    valve_open = bench.sim.plant.valves["XV202"].is_open
    bench.run(5)
    bench.scada.command({"type": "command", "device": "XV202", "on": not valve_open})
    frame = bench.run(30)
    assert "YA-XV202" in {a["id"] for a in frame["alarms"]}


def test_acknowledging_an_old_occurrence_does_not_acknowledge_the_new_one(bench):
    def trip(active):
        bench.scada.command({"type": "fault", "name": "P401_TRIP", "active": active})
        if not active:
            bench.scada.command({"type": "reset"})
        return bench.run(10)

    first = next(a for a in trip(True)["alarms"] if a["id"] == "XA-P401")["occurrence"]
    trip(False)
    trip(True)
    with pytest.raises(CommandError, match="changed"):
        bench.scada.acknowledge("XA-P401", occurrence=first)
    row = next(a for a in bench.scada.frame()["alarms"] if a["id"] == "XA-P401")
    assert row["state"] == A.UNACKED


def test_a_value_marked_bad_cannot_raise_a_process_alarm(bench):
    """A controller may report nonsense along with its failed-signal bit."""
    def put(name, value):
        table, address = R.locate(name)
        bench.sim.store.write(table, address, [R.to_raw(name, value)])

    put("LT101", 0.0)
    put("LT101_BAD", True)
    started = bench.scada.poll()["t"]
    put("TIME_LO", (started + 60) % 65536)
    put("TIME_HI", (started + 60) // 65536)
    ids = {a["id"] for a in bench.scada.poll()["alarms"]}
    assert "SF-LT101" in ids and "LAL-101" not in ids


def test_the_screen_stays_responsive_while_the_controller_does_not_answer():
    silent = socket.create_server(("127.0.0.1", 0))      # accepts, never replies
    client = ModbusClient("127.0.0.1", silent.getsockname()[1], timeout=2)
    scada = Scada(client)
    polling = threading.Thread(target=scada.poll)
    polling.start()
    try:
        time.sleep(0.3)
        assert polling.is_alive(), "test needs the poll to be waiting"
        started = time.monotonic()
        scada.frame(), scada.events(), scada.history(), scada.acknowledge()
        assert time.monotonic() - started < 0.5
    finally:
        polling.join()
        client.close()
        silent.close()
    assert scada.frame()["comms"] is False


def test_taking_a_stopped_dosing_pump_to_manual_keeps_the_chosen_speed(bench):
    bench.scada.command({"type": "setpoint", "name": "SP_DOSE_MANUAL", "value": 50})
    for valve in ("XV201", "XV202"):
        bench.scada.command({"type": "mode", "device": valve, "auto": False})
        bench.scada.command({"type": "command", "device": valve, "on": False})
    bench.run(30)
    assert not bench.sim.plant.pumps["P301"].running
    bench.scada.command({"type": "mode", "device": "P301", "auto": False})
    assert bench.run(5)["sp"]["SP_DOSE_MANUAL"] == 50.0


def test_pressing_manual_again_changes_nothing(bench):
    bench.scada.command({"type": "mode", "device": "P301", "auto": False})
    bench.scada.command({"type": "setpoint", "name": "SP_DOSE_MANUAL", "value": 61})
    before = bench.run(10)["d"]["P301_CMD"]
    bench.scada.command({"type": "mode", "device": "P301", "auto": False})
    frame = bench.run(5)
    assert frame["sp"]["SP_DOSE_MANUAL"] == 61.0 and frame["d"]["P301_CMD"] == before


def test_the_log_says_when_a_manual_command_is_cancelled(bench):
    bench.scada.command({"type": "mode", "device": "P401", "auto": False})
    bench.run(10)
    bench.scada.command({"type": "fault", "name": "P401_TRIP", "active": True})
    bench.run(10)
    assert "P-401 manual command cancelled by a fault or interlock" in bench.messages()


def test_a_deliberate_stop_is_not_logged_as_cancelled(bench):
    bench.scada.command({"type": "mode", "device": "P401", "auto": False})
    bench.run(10)
    bench.scada.command({"type": "command", "device": "P401", "on": False})
    bench.run(10)
    assert not any("cancelled" in m for m in bench.messages())


def test_start_and_stop_exactly_five_apart_are_accepted(bench):
    bench.scada.command({"type": "setpoint", "name": "SP_LT101_START", "value": 30})
    bench.scada.command({"type": "setpoint", "name": "SP_LT101_STOP", "value": 64.1})
    bench.scada.command({"type": "setpoint", "name": "SP_LT101_START", "value": 59.1})
    assert bench.run(5)["sp"]["SP_LT101_START"] == 59.1


def test_the_frame_carries_the_levels_in_use(bench):
    frame = bench.run(5)
    assert frame["sp"]["SUPPLY_TRIP"] == pytest.approx(17.9, abs=0.05)
    assert frame["sp"]["USE_LT201_START"] == 75.0
