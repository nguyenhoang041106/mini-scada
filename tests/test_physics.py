"""The process model against results that can be worked out by hand."""

import math
import random

import pytest

from miniscada.plant import physics


def test_tank_filled_at_constant_rate():
    tank = physics.Tank(area_m2=12.0, height_m=4.0, level_pct=25.0)
    for _ in range(6000):                       # 600 s at 0.1 s
        tank.add(36.0 * 0.1 / 3600)             # 36 m3/h
    # 36 m3/h for 600 s = 6 m3; 6 m3 / 12 m2 = 0.5 m = 12.5 % of 4 m
    assert tank.level_pct == pytest.approx(37.5, abs=1e-9)


def test_tank_cannot_overfill_or_go_negative():
    tank = physics.Tank(area_m2=10.0, height_m=2.0, level_pct=95.0)   # 19 of 20 m3
    assert tank.add(3.0) == pytest.approx(2.0)        # 2 m3 spilled
    assert tank.level_pct == pytest.approx(100.0)
    assert tank.take(25.0) == pytest.approx(20.0)     # only what was there
    assert tank.level_pct == 0.0


def test_valve_travel_time():
    valve = physics.Valve(travel_s=4.0)
    for _ in range(39):
        valve.step(0.1, True)
    assert not valve.is_open and not valve.is_closed
    valve.step(0.1, True)
    assert valve.is_open
    valve.stuck = True
    for _ in range(100):
        valve.step(0.1, False)
    assert valve.is_open


def test_motor_starts_after_a_delay_and_a_trip_latches():
    motor = physics.Motor(start_s=1.0)
    for _ in range(9):
        motor.step(0.1, True)
    assert not motor.running
    motor.step(0.1, True)
    assert motor.running
    motor.trip()
    motor.step(0.1, True)
    assert not motor.running and motor.tripped
    motor.step(0.1, False)
    motor.step(0.1, True)
    assert motor.tripped                     # stays until reset
    motor.reset()
    for _ in range(10):
        motor.step(0.1, True)
    assert motor.running


@pytest.mark.parametrize("fouling", [1.0, 2.0, 5.0, 20.0])
def test_filter_operating_point_satisfies_both_curves(fouling):
    resistance = physics.FILTER_CLEAN_RESISTANCE * fouling
    flow, dp = physics.filter_operating_point(resistance)
    pump_head = physics.PUMP_SHUTOFF_KPA * (1 - (flow / physics.PUMP_MAX_M3H) ** 2)
    system_head = physics.STATIC_HEAD_KPA + physics.PIPE_LOSS * flow ** 2 + dp
    assert dp == pytest.approx(resistance * flow)     # Darcy: dp grows linearly
    assert pump_head == pytest.approx(system_head)


def test_fouled_filter_passes_less_water_at_higher_pressure_drop():
    clean = physics.filter_operating_point(physics.FILTER_CLEAN_RESISTANCE)
    dirty = physics.filter_operating_point(4 * physics.FILTER_CLEAN_RESISTANCE)
    assert dirty[0] < clean[0] and dirty[1] > clean[1]
    assert clean[0] == pytest.approx(90, abs=3)
    assert clean[1] == pytest.approx(20, abs=2)


def test_chlorine_decay_matches_exponential():
    mass = 40.0
    for _ in range(36000):                       # 1 h at 0.1 s
        mass = physics.chlorine_step(mass, volume_m3=40, dose_g_h=0, out_m3h=0,
                                     decay_per_h=0.5, dt=0.1)
    assert mass == pytest.approx(40.0 * math.exp(-0.5), rel=1e-4)


def test_chlorine_in_a_stirred_tank_matches_the_analytical_solution():
    """V dC/dt = dose - Q C - k V C, so C(t) = Css + (C0 - Css) exp(-(Q/V + k) t)."""
    volume, dose, flow, decay, start = 40.0, 90.0, 80.0, 0.1, 0.2
    mass = start * volume
    for _ in range(18000):                       # 30 min
        mass = physics.chlorine_step(mass, volume, dose, flow, decay, 0.1)
    steady = dose / (flow + decay * volume)
    exact = steady + (start - steady) * math.exp(-(flow / volume + decay) * 0.5)
    assert mass / volume == pytest.approx(exact, rel=1e-4)


def test_daily_demand_has_morning_and_evening_peaks():
    hour = lambda h: physics.demand_m3h(h * 3600)
    assert hour(7) > hour(12) > hour(3)
    assert hour(19) > hour(12)
    assert hour(24 + 7) == pytest.approx(hour(7))


def all_off():
    return physics.Actuators()


def test_water_is_conserved_under_random_operation():
    plant = physics.Plant(seed=3)
    rng = random.Random(3)
    start = plant.stored_volume()
    commands = all_off()
    for step in range(200_000):                  # 5.5 h of plant time
        if step % 300 == 0:
            commands = physics.Actuators(
                pumps={name: rng.random() < 0.6 for name in physics.PUMPS},
                valves={name: rng.random() < 0.6 for name in physics.VALVES},
                dose_pct=rng.uniform(0, 100))
        plant.step(0.1, commands)
    totals = plant.totals
    assert totals["intake"] > 50 and totals["distributed"] > 50
    balance = (start + totals["intake"]
               - totals["distributed"] - totals["backwash"] - totals["overflow"])
    assert plant.stored_volume() == pytest.approx(balance, abs=1e-6)


def test_no_flow_through_a_closed_valve_or_stopped_pump():
    plant = physics.Plant(seed=0)
    commands = physics.Actuators(pumps={"P101": True, "P401": True})
    for _ in range(100):
        plant.step(0.1, commands)
    assert plant.flows == {"intake": 0.0, "filter": 0.0, "backwash": 0.0, "demand": 0.0}


def test_sensor_noise_is_repeatable_and_small():
    a, b = physics.Plant(seed=9), physics.Plant(seed=9)
    for _ in range(50):
        a.step(0.1, all_off())
        b.step(0.1, all_off())
        assert a.measurements() == b.measurements()
    assert a.measurements()["LT101"] == pytest.approx(a.raw_tank.level_pct, abs=0.3)


def test_flow_through_a_part_open_filter_valve_is_reduced_in_proportion():
    plant = physics.Plant(noise=False)
    feeding = physics.Actuators(pumps={"P201A": True}, valves={"XV201": True, "XV202": True})
    for _ in range(100):
        plant.step(0.5, feeding)
    full = plant.flows["filter"]
    assert full > 50, "test needs water flowing"
    plant.valves["XV202"].position = 0.5
    plant.faults.add("XV202_STUCK")
    plant.step(0.5, feeding)
    assert plant.flows["filter"] == pytest.approx(full / 2, rel=0.01)
