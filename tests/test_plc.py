"""Control logic: sequences and interlocks, tested without the process model."""

import pytest

from miniscada.plant import plc
from miniscada.plant.physics import PUMPS, VALVES


class Rig:
    """A PLC wired to ideal equipment: devices follow commands after one scan."""

    def __init__(self):
        self.plc = plc.Plc()
        self.measure = {"LT101": 70.0, "LT201": 80.0, "FT101": 0.0, "FT201": 0.0,
                        "FT401": 0.0, "PDT201": 0.0, "AT201": 0.3, "AT301": 1.0}
        self.bad = set()
        self.pump_fault = set()
        self.stuck = set()
        self.dead = set()      # pumps that do not run yet report no fault
        self.running = {p: False for p in PUMPS}
        self.position = {v: "closed" for v in VALVES}
        self.operator = plc.Operator()
        self.out = None

    def sense(self):
        return plc.Sense(values=self.measure, bad=self.bad, running=self.running,
                         tripped=self.pump_fault,
                         open={v for v in VALVES if self.position[v] == "open"},
                         closed={v for v in VALVES if self.position[v] == "closed"})

    def scan(self, seconds=0.5, dt=0.5):
        for _ in range(int(round(seconds / dt))):
            self.out = self.plc.scan(self.sense(), self.operator, dt)
            for p in PUMPS:
                self.running[p] = self.out.actuators.pumps[p] and p not in self.pump_fault | self.dead
            for v in VALVES:
                if v not in self.stuck:
                    self.position[v] = "open" if self.out.actuators.valves[v] else "closed"
            self.operator.backwash_start = False
            self.operator.fault_reset = False
            for device in self.out.release:
                self.operator.command[device] = False
            flowing = self.running["P201A"] or self.running["P201B"]
            self.measure["FT201"] = 85.0 if flowing else 0.0
        return self.out

    def manual(self, device, command):
        self.operator.auto[device] = False
        self.operator.command[device] = command


def test_intake_uses_hysteresis():
    rig = Rig()
    rig.measure["LT101"] = 59.0
    rig.scan(3)
    assert rig.running["P101"] and rig.position["XV101"] == "open"
    rig.measure["LT101"] = 75.0            # between the limits: keep filling
    rig.scan(3)
    assert rig.running["P101"]
    rig.measure["LT101"] = 86.0
    rig.scan(3)
    assert not rig.running["P101"] and rig.position["XV101"] == "closed"
    rig.measure["LT101"] = 75.0            # between the limits: stay off
    rig.scan(3)
    assert not rig.running["P101"]


def test_pump_waits_for_its_valves_to_open():
    rig = Rig()
    rig.measure["LT201"] = 50.0
    rig.stuck.add("XV202")
    rig.scan(3)
    assert rig.position["XV201"] == "open"
    assert not rig.running["P201A"] and "P201" in rig.out.inhibits


@pytest.mark.parametrize("device,tag,value", [
    ("P101", "LT101", 96.0),     # raw tank nearly overflowing
    ("P201A", "LT101", 5.0),     # would run dry
    ("P201A", "LT201", 98.0),    # clear tank nearly overflowing
    ("P401", "LT201", 5.0),      # would run dry
])
def test_interlocks_apply_in_manual_too(device, tag, value):
    rig = Rig()
    for valve in ("XV101", "XV201", "XV202", "XV401"):
        rig.manual(valve, True)
    rig.scan(1)                              # the valves travel first
    rig.manual(device, True)
    rig.scan(3)
    assert rig.running[device]
    rig.measure[tag] = value
    rig.scan(3)
    assert not rig.running[device]


@pytest.mark.parametrize("sensor,device", [("LT101", "P201A"), ("LT101", "P101"),
                                           ("LT201", "P401"), ("LT201", "P201A")])
def test_failed_level_sensor_stops_the_pumps_that_rely_on_it(sensor, device):
    rig = Rig()
    rig.measure.update(LT101=50.0, LT201=50.0)
    rig.scan(5)
    assert rig.running[device]
    rig.bad.add(sensor)
    rig.scan(2)
    assert not rig.running[device]


def test_dosing_needs_filter_flow_even_in_manual():
    rig = Rig()
    rig.measure.update(LT201=95.0)            # filtration off
    rig.manual("P301", True)
    rig.operator.setpoints["DOSE_MANUAL"] = 50.0
    rig.scan(3)
    assert not rig.running["P301"] and rig.out.actuators.dose_pct == 0
    rig.measure.update(LT201=50.0)
    rig.scan(5)
    assert not rig.running["P301"], "a refused start must not happen later by itself"
    rig.manual("P301", True)
    rig.scan(2)
    assert rig.running["P301"] and rig.out.actuators.dose_pct == 50.0


def test_automatic_dose_rises_when_residual_is_low():
    low, high = Rig(), Rig()
    for rig, residual in ((low, 0.6), (high, 1.4)):
        rig.measure.update(LT201=50.0, AT301=residual)
        rig.scan(20)
    assert low.out.actuators.dose_pct > high.out.actuators.dose_pct > 0


def test_standby_pump_takes_over_when_duty_pump_trips():
    rig = Rig()
    rig.measure["LT201"] = 50.0
    rig.scan(5)
    assert rig.running["P201A"] and not rig.running["P201B"]
    rig.pump_fault.add("P201A")
    rig.scan(3)
    assert rig.running["P201B"] and not rig.running["P201A"]
    rig.pump_fault.clear()                  # repaired: no immediate swap back
    rig.scan(3)
    assert rig.running["P201B"] and not rig.running["P201A"]


def test_backwash_sequence_runs_its_steps_in_order():
    rig = Rig()
    rig.measure["LT201"] = 80.0
    rig.measure["LT201"] = 70.0
    rig.scan(5)
    assert rig.running["P201A"]
    rig.operator.backwash_start = True
    steps = []
    for _ in range(400):
        out = rig.scan(0.5)
        if not steps or steps[-1] != out.backwash_step:
            steps.append(out.backwash_step)
        if out.backwash_step == plc.BW_WASH:
            assert rig.running["P202"]
            assert rig.position["XV201"] == rig.position["XV202"] == "closed"
            assert rig.position["XV203"] == rig.position["XV204"] == "open"
            assert not rig.running["P201A"] and not rig.running["P201B"]
        if out.backwash_step == plc.BW_IDLE and len(steps) > 1:
            break
    assert steps == [plc.BW_STOP_FEED, plc.BW_CLOSE_FILTER, plc.BW_OPEN_WASH, plc.BW_WASH,
                     plc.BW_STOP_WASH, plc.BW_CLOSE_WASH, plc.BW_IDLE]
    rig.scan(5)
    assert rig.running["P201B"], "duty alternates after each backwash"


def test_backwash_starts_by_itself_on_high_pressure_drop():
    rig = Rig()
    rig.measure["LT201"] = 70.0
    rig.scan(5)
    rig.measure["PDT201"] = 55.0
    rig.scan(5)                              # must persist before it counts
    assert rig.out.backwash_step == plc.BW_IDLE
    rig.scan(8)
    assert rig.out.backwash_step != plc.BW_IDLE


def test_stuck_valve_faults_the_sequence_and_reset_clears_it():
    rig = Rig()
    rig.measure["LT201"] = 70.0
    rig.scan(5)
    rig.stuck.add("XV202")                   # stuck open
    rig.operator.backwash_start = True
    rig.scan(40)
    assert rig.out.backwash_fault and rig.out.backwash_step == plc.BW_IDLE
    assert not rig.running["P202"]
    assert rig.position["XV203"] == "closed"
    assert not rig.running["P201A"], "filtration stays blocked until reset"
    rig.stuck.clear()
    rig.operator.fault_reset = True
    rig.scan(10)
    assert not rig.out.backwash_fault and rig.running["P201A"]


def test_wash_and_filter_valves_cannot_be_open_together():
    rig = Rig()
    for valve in ("XV201", "XV202"):
        rig.manual(valve, True)
    rig.scan(3)
    rig.manual("XV203", True)
    rig.manual("XV204", True)
    rig.scan(3)
    assert rig.position["XV203"] == "closed" and rig.position["XV204"] == "closed"


def test_setpoints_are_clamped_to_safe_ranges():
    values = plc.clamp_setpoints({"LT101_START": 99.0, "LT101_STOP": 10.0,
                                  "LT201_START": 75.0, "LT201_STOP": 90.0,
                                  "CL_SETPOINT": 9.0, "DOSE_MANUAL": 150.0,
                                  "BACKWASH_DP": 1.0, "BACKWASH_TIME": 0.0,
                                  "DEMAND_FACTOR": 500.0})
    assert values["LT101_START"] + 5 <= values["LT101_STOP"] <= 92
    assert values["CL_SETPOINT"] == 2.0 and values["DOSE_MANUAL"] == 100.0
    assert values["BACKWASH_DP"] == 30.0 and values["BACKWASH_TIME"] == 30.0
    assert values["DEMAND_FACTOR"] == 200.0


def test_distribution_stops_early_enough_to_leave_water_for_a_backwash():
    """Without a reserve the clear tank can drain so far that the filter can
    never be washed again, and supply collapses."""
    rig = Rig()
    rig.measure["LT201"] = 40.0
    rig.scan(3)
    assert rig.running["P401"]
    rig.measure["LT201"] = 20.0
    rig.scan(3)
    assert not rig.running["P401"]
    rig.operator.backwash_start = True
    rig.scan(1)
    assert rig.out.backwash_step != plc.BW_IDLE


# -- manual operation cannot upset the plant ----------------------------------

def open_in_manual(rig, *valves):
    for valve in valves:
        rig.manual(valve, True)
    rig.scan(1)


def starts(rig, pump, seconds):
    count, was = 0, rig.running[pump]
    for _ in range(int(seconds / 0.5)):
        rig.scan()
        count += rig.running[pump] and not was
        was = rig.running[pump]
    return count


def test_two_manual_feed_pump_commands_give_one_running_pump():
    rig = Rig()
    rig.measure["LT201"] = 50.0
    open_in_manual(rig, "XV201", "XV202")
    rig.manual("P201A", True)
    rig.manual("P201B", True)
    assert starts(rig, "P201A", 60) + starts(rig, "P201B", 60) <= 1
    assert rig.running["P201A"] and not rig.running["P201B"]
    assert not rig.operator.command["P201B"], "the losing command is dropped"


def test_a_manual_command_is_dropped_when_an_interlock_stops_the_pump():
    rig = Rig()
    open_in_manual(rig, "XV401")
    rig.manual("P401", True)
    rig.scan(3)
    rig.measure["LT201"] = 5.0
    rig.scan(3)
    rig.measure["LT201"] = 60.0
    rig.scan(3)
    assert not rig.running["P401"] and not rig.operator.command["P401"]


def test_a_trip_drops_the_manual_command():
    rig = Rig()
    open_in_manual(rig, "XV401")
    rig.manual("P401", True)
    rig.scan(3)
    rig.pump_fault.add("P401")
    rig.scan(3)
    rig.pump_fault.clear()
    rig.scan(3)
    assert not rig.running["P401"], "repairing a pump must not restart it"


def test_permits_say_what_would_be_accepted():
    rig = Rig()
    rig.measure["LT201"] = 95.0              # filtration off, valves shut
    rig.scan(3)
    assert not rig.out.permits["P201A"] and rig.out.permits["XV203"]
    open_in_manual(rig, "XV203")
    assert not rig.out.permits["XV201"] and not rig.out.permits["XV202"]


def test_filter_valve_is_refused_while_a_wash_valve_is_open():
    rig = Rig()
    rig.measure["LT201"] = 95.0
    open_in_manual(rig, "XV204")
    open_in_manual(rig, "XV201")
    assert rig.position["XV201"] == "closed"


def test_backwash_pump_is_refused_while_the_filter_is_open():
    rig = Rig()
    rig.measure["LT201"] = 70.0
    open_in_manual(rig, "XV201", "XV202")
    rig.manual("P202", True)
    rig.scan(3)
    assert not rig.running["P202"]


def test_feed_pumps_are_refused_during_a_backwash():
    rig = Rig()
    rig.measure["LT201"] = 70.0
    rig.scan(5)
    rig.operator.backwash_start = True
    for _ in range(200):
        rig.scan()
        if rig.out.backwash_step == plc.BW_WASH:
            break
    rig.manual("P201A", True)
    rig.scan(3)
    assert not rig.running["P201A"] and not rig.out.permits["P201A"]


def test_backwash_aborts_when_the_clear_tank_runs_low():
    rig = Rig()
    rig.measure["LT201"] = 70.0
    rig.scan(5)
    rig.operator.backwash_start = True
    rig.scan(20)
    rig.measure["LT201"] = 9.0
    rig.scan(1)
    assert rig.out.backwash_fault and rig.out.backwash_step == plc.BW_IDLE


def test_backwash_is_not_started_while_one_of_its_devices_is_in_manual():
    rig = Rig()
    rig.measure["LT201"] = 70.0
    rig.manual("P202", False)
    rig.operator.backwash_start = True
    rig.scan(1)
    assert rig.out.backwash_step == plc.BW_IDLE and not rig.out.backwash_ready


def test_backwash_faults_if_the_wash_pump_never_runs():
    rig = Rig()
    rig.measure["LT201"] = 70.0
    rig.scan(5)
    rig.dead.add("P202")
    rig.operator.backwash_start = True
    rig.scan(60)
    assert rig.out.backwash_fault and rig.out.backwash_step == plc.BW_IDLE


def test_long_wash_needs_more_water_before_it_may_start():
    rig = Rig()
    rig.operator.setpoints["BACKWASH_TIME"] = 300.0
    rig.measure["LT201"] = 28.0
    rig.operator.backwash_start = True
    rig.scan(1)
    assert rig.out.backwash_step == plc.BW_IDLE
    rig.measure["LT201"] = 35.0
    rig.operator.backwash_start = True
    rig.scan(1)
    assert rig.out.backwash_step != plc.BW_IDLE


def test_distribution_keeps_the_water_a_long_wash_needs():
    rig = Rig()
    rig.operator.setpoints["BACKWASH_TIME"] = 300.0
    rig.measure["LT201"] = 60.0
    open_in_manual(rig, "XV401")
    rig.manual("P401", True)
    rig.scan(3)
    rig.measure["LT201"] = 30.0
    rig.scan(3)
    assert not rig.running["P401"]


def test_filtration_refills_the_reserve_even_with_low_level_setpoints():
    rig = Rig()
    rig.operator.setpoints.update(LT201_START=20.0, LT201_STOP=25.0, BACKWASH_TIME=300.0)
    rig.measure["LT201"] = 30.0              # above "stop", below what a wash needs
    rig.scan(5)
    assert rig.running["P201A"]


def test_duty_changes_only_once_after_a_wash_with_a_tripped_pump():
    rig = Rig()
    rig.measure["LT201"] = 70.0
    rig.pump_fault.add("P201A")
    rig.scan(10)
    rig.operator.backwash_start = True
    seen = []
    for _ in range(600):
        out = rig.scan()
        seen.append((out.backwash_step, out.duty))
    assert (plc.BW_IDLE, "P201A") not in seen


def test_a_valve_that_does_not_arrive_is_reported_as_a_fault():
    rig = Rig()
    rig.measure["LT201"] = 50.0
    rig.stuck.add("XV202")                   # stuck shut
    rig.scan(10)
    assert "XV202" not in rig.out.valve_faults, "still within its travel time"
    rig.scan(10)
    assert rig.out.valve_faults == {"XV202"}
    rig.stuck.clear()
    rig.scan(2)
    assert not rig.out.valve_faults


def rig_at_step(step):
    """A rig with a backwash running, stopped as it reaches the given step."""
    rig = Rig()
    rig.measure["LT201"] = 70.0
    rig.scan(5)
    rig.operator.backwash_start = True
    for _ in range(400):
        if rig.scan().backwash_step == step:
            return rig
    raise AssertionError(f"backwash never reached step {step}")


def test_the_standby_pump_does_not_take_over_from_one_running_in_manual():
    rig = Rig()
    rig.measure["LT201"] = 50.0
    rig.manual("P201A", False)
    rig.scan(3)
    rig.manual("P201B", True)
    rig.scan(3)
    assert rig.running["P201B"]
    rig.operator.auto["P201A"] = True
    rig.scan(5)                              # automatic now wants the duty pump
    assert rig.running["P201B"] and not rig.running["P201A"]


def test_backwash_pump_is_refused_until_the_wash_valves_are_open():
    rig = Rig()
    rig.measure["LT201"] = 90.0              # no filtering: filter valves shut
    rig.scan(3)
    assert rig.position["XV201"] == rig.position["XV203"] == "closed"
    rig.manual("P202", True)
    out = rig.scan()                         # refused at once, then forgotten
    assert not rig.running["P202"] and "P202" in out.inhibits


def test_backwash_aborts_if_the_clear_tank_runs_low_while_washing():
    rig = rig_at_step(plc.BW_WASH)
    rig.scan(2)
    rig.measure["LT201"] = 9.0
    out = rig.scan()
    assert out.backwash_fault and out.backwash_step == plc.BW_IDLE


def test_a_manual_feed_pump_is_stopped_as_soon_as_a_backwash_begins():
    rig = Rig()
    rig.measure["LT201"] = 70.0
    rig.scan(5)
    rig.manual("P201A", True)
    rig.scan(1)
    assert rig.running["P201A"]
    rig.operator.backwash_start = True
    rig.scan(1)                              # filter valves are still open here
    assert not rig.running["P201A"]


# -- a routine pause is not a refusal -----------------------------------------

def test_manual_dosing_resumes_after_filtration_pauses():
    rig = Rig()
    rig.measure["LT201"] = 50.0
    rig.scan(5)
    rig.manual("P301", True)
    rig.operator.setpoints["DOSE_MANUAL"] = 50.0
    rig.scan(3)
    assert rig.running["P301"]
    rig.measure["LT201"] = 95.0              # tank full: filtration pauses
    rig.scan(60)
    assert not rig.running["P301"] and rig.out.actuators.dose_pct == 0
    rig.measure["LT201"] = 50.0
    rig.scan(10)
    assert rig.running["P301"] and rig.out.actuators.dose_pct == 50.0


def test_a_manual_feed_pump_comes_back_after_a_backwash():
    rig = Rig()
    rig.measure["LT201"] = 70.0
    rig.scan(5)
    rig.manual("P201A", True)
    rig.scan(2)
    rig.operator.backwash_start = True
    rig.scan(200)
    assert rig.out.backwash_step == plc.BW_IDLE and not rig.out.backwash_fault
    rig.scan(5)
    assert rig.running["P201A"]


def test_a_paused_command_is_still_dropped_if_something_then_goes_wrong():
    rig = Rig()
    rig.measure["LT201"] = 50.0
    rig.scan(5)
    rig.manual("P201A", True)
    rig.scan(2)
    rig.measure["LT201"] = 95.0              # filtration pauses the pump
    rig.scan(5)
    assert not rig.running["P201A"] and rig.operator.command["P201A"]
    rig.measure["LT101"] = 5.0               # then the raw tank runs dry
    rig.scan(2)
    assert not rig.operator.command["P201A"]


def test_a_pump_stopped_by_a_valve_the_operator_closed_stays_stopped():
    rig = Rig()
    open_in_manual(rig, "XV401")
    rig.manual("P401", True)
    rig.scan(3)
    rig.manual("XV401", False)
    rig.scan(3)
    rig.manual("XV401", True)
    rig.scan(3)
    assert not rig.running["P401"] and not rig.operator.command["P401"]


@pytest.mark.parametrize("start, stop", [(10.0, 15.0), (12.0, 17.0), (10.0, 92.0)])
def test_low_raw_tank_setpoints_cannot_shut_filtration_out_for_good(start, stop):
    rig = Rig()
    rig.operator.setpoints.update(LT101_START=start, LT101_STOP=stop)
    rig.measure.update(LT101=9.0, LT201=50.0)
    rig.scan(5)
    assert not rig.running["P201A"]
    rig.measure["LT101"] = min(stop, 25.0)   # as full as intake will make it
    rig.scan(10)
    assert rig.running["P201A"]


def test_the_levels_actually_in_use_are_reported():
    rig = Rig()
    rig.operator.setpoints.update(LT201_START=20.0, LT201_STOP=25.0, BACKWASH_TIME=300.0)
    rig.scan()
    levels = rig.out.levels
    assert levels["SUPPLY_TRIP"] == pytest.approx(plc.backwash_start_level(300.0))
    assert levels["USE_LT201_START"] > 40 and levels["USE_LT201_STOP"] >= levels["USE_LT201_START"] + 5
    rig.operator.setpoints.update(LT201_START=75.0, LT201_STOP=90.0, BACKWASH_TIME=90.0)
    rig.scan()
    assert (rig.out.levels["USE_LT201_START"], rig.out.levels["USE_LT201_STOP"]) == (75.0, 90.0)


@pytest.mark.parametrize("duty, standby", [("P201A", "P201B"), ("P201B", "P201A")])
def test_a_manual_start_of_the_standby_does_not_knock_out_the_running_pump(duty, standby):
    rig = Rig()
    rig.plc.duty = duty
    rig.measure["LT201"] = 50.0
    rig.scan(5)
    assert rig.running[duty]
    rig.manual(standby, True)                # written straight to the coil
    rig.scan(3)
    assert rig.running[duty] and not rig.running[standby]
    assert not rig.operator.command[standby]
