"""Process model: tanks, pumps, valves, the sand filter and chlorine.

Units: volume m3, flow m3/h, pressure kPa, time s (chlorine mass in g, and
1 g/m3 = 1 mg/L). The model is deliberately simple but conserves water and
chlorine, and every relation in it can be checked by hand.
"""

import math
import random
from dataclasses import dataclass, field

PUMPS = ("P101", "P201A", "P201B", "P202", "P301", "P401")
VALVES = ("XV101", "XV201", "XV202", "XV203", "XV204", "XV401")
FAULTS = ("P201A_TRIP", "XV202_STUCK", "LT101_FAIL", "HIGH_TURBIDITY",
          "DOSING_FAILURE", "DEMAND_SURGE", "P401_TRIP")

INTAKE_M3H = 120.0
BACKWASH_M3H = 150.0
DISTRIBUTION_MAX_M3H = 130.0
DOSE_MAX_G_H = 250.0
CHLORINE_DECAY_PER_H = 0.3
CLEAR_TANK_AREA_M2, CLEAR_TANK_HEIGHT_M = 16.0, 4.0

# Filter feed pump curve  H = shutoff * (1 - (Q / max)^2)
PUMP_SHUTOFF_KPA = 150.0
PUMP_MAX_M3H = 130.0
# System curve  H = static + pipe * Q^2 + filter resistance * Q  (Darcy)
STATIC_HEAD_KPA = 40.0
PIPE_LOSS = 0.0022
FILTER_CLEAN_RESISTANCE = 0.222          # kPa per m3/h
FILTER_CAPACITY = 200.0                  # NTU*m3 of solids that doubles resistance
BACKWASH_TAU_S = 30.0

RAW_TURBIDITY_NTU = 8.0
STORM_TURBIDITY_NTU = 60.0


def filter_operating_point(resistance):
    """Where the pump curve crosses the system curve: (flow m3/h, dp kPa)."""
    a = PUMP_SHUTOFF_KPA / PUMP_MAX_M3H ** 2 + PIPE_LOSS
    b = resistance
    c = -(PUMP_SHUTOFF_KPA - STATIC_HEAD_KPA)
    flow = (-b + math.sqrt(b * b - 4 * a * c)) / (2 * a)
    return flow, resistance * flow


def chlorine_step(mass_g, volume_m3, dose_g_h, out_m3h, decay_per_h, dt):
    """Perfectly mixed tank: dM/dt = dose - outflow * C - k * M."""
    concentration = mass_g / volume_m3 if volume_m3 > 0 else 0.0
    rate = dose_g_h - out_m3h * concentration - decay_per_h * mass_g
    return max(0.0, mass_g + rate * dt / 3600)


def demand_m3h(time_of_day_s):
    """Town water demand: night base load with morning, noon and evening peaks."""
    hour = (time_of_day_s / 3600) % 24

    def peak(centre, width, height):
        distance = min(abs(hour - centre), 24 - abs(hour - centre))
        return height * math.exp(-0.5 * (distance / width) ** 2)

    return 32 + peak(7.0, 1.2, 42) + peak(12.5, 1.5, 20) + peak(19.0, 1.8, 36)


class Tank:
    def __init__(self, area_m2, height_m, level_pct):
        self.capacity = area_m2 * height_m
        self.volume = self.capacity * level_pct / 100

    @property
    def level_pct(self):
        return 100 * self.volume / self.capacity

    def add(self, volume):
        """Return the volume that overflowed."""
        total = self.volume + volume
        self.volume = min(total, self.capacity)
        return total - self.volume

    def take(self, volume):
        """Return the volume actually drawn; a tank cannot give what it lacks."""
        taken = min(volume, self.volume)
        self.volume -= taken
        return taken


class Valve:
    """Motorised on/off valve that takes time to travel."""

    def __init__(self, travel_s=4.0):
        self.travel_s = travel_s
        self.position = 0.0
        self.stuck = False

    def step(self, dt, open_command):
        if not self.stuck:
            change = dt / self.travel_s if open_command else -dt / self.travel_s
            self.position = min(1.0, max(0.0, self.position + change))

    @property
    def is_open(self):
        return self.position > 1 - 1e-6

    @property
    def is_closed(self):
        return self.position < 1e-6


class Motor:
    """Pump drive with a start delay and a latching trip."""

    def __init__(self, start_s=1.0):
        self.start_s = start_s
        self.running = False
        self.tripped = False
        self._timer = 0.0

    def step(self, dt, command):
        if command and not self.tripped:
            self._timer += dt
            self.running = self._timer >= self.start_s - 1e-9
        else:
            self._timer = 0.0
            self.running = False

    def trip(self):
        self.tripped = True
        self.running = False
        self._timer = 0.0

    def reset(self):
        self.tripped = False


@dataclass
class Actuators:
    """What the controller drives. A device that is not listed is off."""

    pumps: dict = field(default_factory=dict)
    valves: dict = field(default_factory=dict)
    dose_pct: float = 0.0


class Plant:
    def __init__(self, seed=0, noise=True, start_time_s=6 * 3600):
        self.raw_tank = Tank(area_m2=12.0, height_m=4.0, level_pct=65.0)
        self.clear_tank = Tank(CLEAR_TANK_AREA_M2, CLEAR_TANK_HEIGHT_M, level_pct=78.0)
        self.pumps = {name: Motor() for name in PUMPS}
        self.valves = {name: Valve() for name in VALVES}
        self.time_s = float(start_time_s)
        self.chlorine_g = 1.0 * self.clear_tank.volume
        self.solids = 0.0
        self.ripening_ntu = 0.0
        self.turbidity_ntu = 0.32
        self.faults = set()
        self.flows = dict.fromkeys(("intake", "filter", "backwash", "demand"), 0.0)
        self.totals = dict.fromkeys(("intake", "distributed", "backwash", "overflow"), 0.0)
        self.dose_pct = 0.0
        self.filter_dp = 0.0
        self._noise = noise
        self._random = random.Random(seed)
        self._measured = {}
        self._measure()

    def stored_volume(self):
        return self.raw_tank.volume + self.clear_tank.volume

    @property
    def bad_sensors(self):
        return {"LT101"} if "LT101_FAIL" in self.faults else set()

    def measurements(self):
        return dict(self._measured)

    def step(self, dt, actuators, demand_factor=1.0):
        for name, fault in (("P201A", "P201A_TRIP"), ("P401", "P401_TRIP")):
            if fault in self.faults:
                self.pumps[name].trip()
        self.valves["XV202"].stuck = "XV202_STUCK" in self.faults

        for name, motor in self.pumps.items():
            motor.step(dt, actuators.pumps.get(name, False))
        for name, valve in self.valves.items():
            valve.step(dt, actuators.valves.get(name, False))

        hours = dt / 3600
        running = {name: motor.running for name, motor in self.pumps.items()}
        position = {name: valve.position for name, valve in self.valves.items()}

        # intake
        intake = INTAKE_M3H * position["XV101"] * hours if running["P101"] else 0.0
        spilled = self.raw_tank.add(intake)

        # filtration
        resistance = FILTER_CLEAN_RESISTANCE * (1 + self.solids / FILTER_CAPACITY)
        filtered = 0.0
        if running["P201A"] or running["P201B"]:
            opening = min(position["XV201"], position["XV202"])
            flow = filter_operating_point(resistance)[0] * opening
            filtered = self.raw_tank.take(flow * hours)
        turbidity_in = STORM_TURBIDITY_NTU if "HIGH_TURBIDITY" in self.faults else RAW_TURBIDITY_NTU
        self.solids += turbidity_in * filtered
        self.filter_dp = resistance * filtered / hours
        clear_spill = self.clear_tank.add(filtered)

        # backwash: clean water flows backwards through the filter to drain
        washed = 0.0
        if running["P202"]:
            opening = min(position["XV203"], position["XV204"])
            washed = self.clear_tank.take(BACKWASH_M3H * opening * hours)
        if washed > 0:
            self.solids *= math.exp(-dt / BACKWASH_TAU_S)
            self.ripening_ntu = 0.5
            self.filter_dp = 0.0

        # distribution
        surge = 1.8 if "DEMAND_SURGE" in self.faults else 1.0
        sent = 0.0
        if running["P401"]:
            wanted = demand_m3h(self.time_s) * demand_factor * surge
            sent = self.clear_tank.take(min(wanted, DISTRIBUTION_MAX_M3H)
                                        * position["XV401"] * hours)

        # chlorine leaves with every litre that leaves the clear water tank
        self.dose_pct = actuators.dose_pct if running["P301"] else 0.0
        dose = DOSE_MAX_G_H * self.dose_pct / 100
        if "DOSING_FAILURE" in self.faults:
            dose = 0.0
        out_m3h = (sent + washed + clear_spill) / hours
        self.chlorine_g = chlorine_step(self.chlorine_g, self.clear_tank.volume, dose,
                                        out_m3h, CHLORINE_DECAY_PER_H, dt)

        # filtered-water turbidity: breakthrough when fouled, a spike after washing
        if filtered > 0:
            fouling = resistance / FILTER_CLEAN_RESISTANCE
            removal_left = 0.04 + 0.06 * max(0.0, fouling - 3.5)
            target = turbidity_in * removal_left + self.ripening_ntu
            self.turbidity_ntu += (target - self.turbidity_ntu) * min(1.0, dt / 20)
            self.ripening_ntu *= math.exp(-dt / 40)

        self.flows = {"intake": intake / hours, "filter": filtered / hours,
                      "backwash": washed / hours, "demand": sent / hours}
        self.totals["intake"] += intake
        self.totals["distributed"] += sent
        self.totals["backwash"] += washed
        self.totals["overflow"] += spilled + clear_spill
        self.time_s += dt
        self._measure()

    def _measure(self):
        def reading(value, sigma, low=0.0, high=None):
            if self._noise:
                value += self._random.gauss(0.0, sigma)
            value = max(low, value)
            return value if high is None else min(high, value)

        def flow(name):
            return reading(self.flows[name], 0.4) if self.flows[name] > 0 else 0.0

        volume = self.clear_tank.volume
        measured = {
            "LT101": reading(self.raw_tank.level_pct, 0.05, high=100.0),
            "LT201": reading(self.clear_tank.level_pct, 0.05, high=100.0),
            "FT101": flow("intake"),
            "FT201": flow("filter"),
            "FT401": flow("demand"),
            "PDT201": reading(self.filter_dp, 0.2) if self.filter_dp > 0 else 0.0,
            "AT201": reading(self.turbidity_ntu, 0.008),
            "AT301": reading(self.chlorine_g / volume if volume > 0 else 0.0, 0.006),
        }
        if "LT101_FAIL" in self.faults and "LT101" in self._measured:
            measured["LT101"] = self._measured["LT101"]        # signal frozen
        self._measured = measured
