"""The whole plant: model + logic + register image, then over real Modbus."""

import pytest

from miniscada.modbus.client import ModbusClient
from miniscada.modbus.server import ServerThread
from miniscada.plant import registers as R
from miniscada.plant.simulator import PlantSimulator


def read(sim, name):
    table, address = R.locate(name)
    return R.to_engineering(name, sim.store.read(table, address, 1)[0])


def write(sim, name, value):
    table, address = R.locate(name)
    sim.store.write(table, address, [R.to_raw(name, value)])


def test_register_map_has_no_clashes_and_round_trips():
    for table, points in R.TABLES.items():
        addresses = [p.address for p in points]
        assert len(addresses) == len(set(addresses)), table
    names = [p.name for points in R.TABLES.values() for p in points]
    assert len(names) == len(set(names))
    assert R.to_raw("LT101", 65.43) == 6543
    assert R.to_engineering("LT101", 6543) == pytest.approx(65.43)
    assert R.to_raw("LT101", -3.0) == 0 and R.to_raw("LT101", 1e9) == 65535


def test_unattended_day_stays_within_limits():
    """Sixteen plant hours in automatic, covering both demand peaks."""
    sim = PlantSimulator(seed=1)
    levels, chlorine, turbidity, backwashes, previous = [], [], [], 0, 0
    for second in range(16 * 3600):
        sim.run(1.0, dt=0.5)
        levels.append((read(sim, "LT101"), read(sim, "LT201")))
        step = read(sim, "BACKWASH_STEP")
        backwashes += step != 0 and previous == 0
        previous = step
        if second > 1800:
            chlorine.append(read(sim, "AT301"))
            turbidity.append(read(sim, "AT201"))
    assert all(20 < raw < 95 and 20 < clear < 97 for raw, clear in levels)
    assert 0.6 < min(chlorine) and max(chlorine) < 1.5
    assert sum(t > 1.0 for t in turbidity) / len(turbidity) < 0.02
    assert backwashes >= 3
    assert not read(sim, "BACKWASH_FAULT")
    assert sim.plant.totals["overflow"] == 0


def test_momentary_commands_reset_themselves():
    sim = PlantSimulator()
    sim.run(30)
    write(sim, "BACKWASH_START", True)
    sim.step(0.1)
    assert read(sim, "BACKWASH_START") is False
    assert read(sim, "BACKWASH_ACTIVE")


def test_setpoints_are_clamped_in_the_register_image():
    sim = PlantSimulator()
    write(sim, "SP_CL_SETPOINT", 9.0)
    sim.step(0.1)
    assert read(sim, "SP_CL_SETPOINT") == 2.0


@pytest.mark.parametrize("fault,expect", [
    ("P201A_TRIP", {"P201A_FAULT": True, "P201A_RUN": False, "P201B_RUN": True}),
    ("LT101_FAIL", {"LT101_BAD": True, "P201A_RUN": False, "P101_RUN": False}),
    ("P401_TRIP", {"P401_FAULT": True, "P401_RUN": False}),
])
def test_injected_faults_show_up_in_the_inputs(fault, expect):
    sim = PlantSimulator()
    write(sim, "SP_LT201_START", 85.0)       # make sure filtration is wanted
    sim.run(60)
    write(sim, f"SIM_{fault}", True)
    sim.run(20)
    assert {name: read(sim, name) for name in expect} == expect


def test_tripped_pump_needs_the_cause_removed_and_a_reset():
    sim = PlantSimulator()
    sim.run(20)
    write(sim, "SIM_P401_TRIP", True)
    sim.run(2)
    write(sim, "FAULT_RESET", True)
    sim.run(2)
    assert read(sim, "P401_FAULT")           # cause still present
    write(sim, "SIM_P401_TRIP", False)
    sim.run(2)
    assert read(sim, "P401_FAULT")           # latched
    write(sim, "FAULT_RESET", True)
    sim.run(10)
    assert not read(sim, "P401_FAULT") and read(sim, "P401_RUN")


def test_dosing_failure_lets_the_residual_fall():
    sim = PlantSimulator()
    sim.run(600)
    before = read(sim, "AT301")
    write(sim, "SIM_DOSING_FAILURE", True)
    sim.run(3600, dt=0.5)
    assert read(sim, "AT301") < before - 0.4


def test_operator_can_drive_the_plant_over_modbus():
    sim = PlantSimulator()
    sim.run(10)
    with ServerThread(sim.store, host="127.0.0.1", port=0) as server, \
            ModbusClient("127.0.0.1", server.port) as client:
        _, auto = R.locate("P401_AUTO")
        client.write_coils(auto, [False, False])      # manual, stop
        sim.run(5)
        _, run = R.locate("P401_RUN")
        assert client.read_discrete_inputs(run, 1) == [False]
        client.write_coil(auto + 1, True)             # manual start
        sim.run(5)
        assert client.read_discrete_inputs(run, 1) == [True]
        _, level = R.locate("LT201")
        assert 0 < client.read_input_registers(level, 1)[0] <= 10000


def test_same_seed_gives_the_same_history():
    a, b = PlantSimulator(seed=4), PlantSimulator(seed=4)
    a.run(120)
    b.run(120)
    assert a.store.read("inputs", 0, a.store.size("inputs")) == \
        b.store.read("inputs", 0, b.store.size("inputs"))


def test_a_five_minute_wash_completes_from_the_lowest_level_that_allows_it():
    from miniscada.plant.plc import backwash_start_level

    sim = PlantSimulator(seed=3, noise=False)
    table, address = R.locate("SP_BACKWASH_TIME")
    sim.store.write(table, address, [300])
    tank = sim.plant.clear_tank
    tank.volume = tank.capacity * (backwash_start_level(300) + 0.3) / 100
    sim.run(2)
    table, address = R.locate("BACKWASH_START")
    sim.store.write(table, address, [True])
    for _ in range(900):
        sim.run(1)
        assert not sim.plc.backwash_fault, sim.plant.clear_tank.level_pct
    assert sim.plc.backwash_step == 0 and sim.plc.duty == "P201B"
