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
                self.running[p] = self.out.actuators.pumps[p] and p not in self.pump_fault
            for v in VALVES:
                if v not in self.stuck:
                    self.position[v] = "open" if self.out.actuators.valves[v] else "closed"
            self.operator.backwash_start = False
            self.operator.fault_reset = False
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
    rig.measure["LT201"] = 17.0
    rig.scan(3)
    assert not rig.running["P401"]
    rig.operator.backwash_start = True
    rig.scan(1)
    assert rig.out.backwash_step != plc.BW_IDLE
