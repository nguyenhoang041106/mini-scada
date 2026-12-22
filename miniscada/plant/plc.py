"""Control logic, written the way a small PLC program is: one scan reads the
inputs, updates internal state and writes all outputs.

Interlocks protect the equipment and apply in manual mode too. Automatic mode
only decides what is *requested*; an interlock can still refuse it.
"""

from dataclasses import dataclass, field

from .physics import (BACKWASH_M3H, CLEAR_TANK_AREA_M2, CLEAR_TANK_HEIGHT_M, DOSE_MAX_G_H, PUMPS,
                      VALVES, Actuators)

(BW_IDLE, BW_STOP_FEED, BW_CLOSE_FILTER, BW_OPEN_WASH, BW_WASH,
 BW_STOP_WASH, BW_CLOSE_WASH) = range(7)

BACKWASH_STEP_TIMEOUT_S = 20.0
BACKWASH_DP_DELAY_S = 10.0
BACKWASH_PUMP_PROOF_S = 5.0
VALVE_TRAVEL_TIMEOUT_S = 15.0
# Clear-water levels, %. These are the lowest values; a longer wash raises them,
# see backwash_start_level. Distribution always stops above the level a wash
# needs, so there is water left to clean a clogged filter.
DISTRIBUTION_STOP_PCT, DISTRIBUTION_TRIP_PCT = 18.0, 15.0
DISTRIBUTION_HYSTERESIS_PCT = 7.0
BACKWASH_START_PCT, BACKWASH_ABORT_PCT = 15.0, 10.0
BACKWASH_MARGIN_PCT = 2.0
MIN_DOSING_FLOW_M3H = 10.0
# The raw tank level below which the filter pumps stop, and the level from which
# they may run again (lower if the intake is set to stop below it).
RAW_LOW_PCT, RAW_RESUME_PCT = 10.0, 20.0
FILTER_VALVES = ("XV201", "XV202")
WASH_VALVES = ("XV203", "XV204")
BACKWASH_DEVICES = ("P202",) + FILTER_VALVES + WASH_VALVES

# name: (default, minimum, maximum)
SETPOINT_LIMITS = {
    "LT101_START": (60.0, 10.0, 80.0),
    "LT101_STOP": (85.0, 15.0, 92.0),
    "LT201_START": (75.0, 20.0, 85.0),
    "LT201_STOP": (90.0, 25.0, 95.0),
    "CL_SETPOINT": (1.0, 0.2, 2.0),
    "DOSE_MANUAL": (30.0, 0.0, 100.0),
    "BACKWASH_DP": (50.0, 30.0, 80.0),
    "BACKWASH_TIME": (90.0, 30.0, 300.0),
    "DEMAND_FACTOR": (100.0, 0.0, 200.0),
}


def backwash_start_level(wash_s):
    """Lowest clear-water level from which a wash of this length can finish."""
    used_m3 = BACKWASH_M3H * wash_s / 3600
    used_pct = 100 * used_m3 / (CLEAR_TANK_AREA_M2 * CLEAR_TANK_HEIGHT_M)
    return max(BACKWASH_START_PCT, BACKWASH_ABORT_PCT + used_pct + BACKWASH_MARGIN_PCT)


def default_setpoints():
    return {name: limits[0] for name, limits in SETPOINT_LIMITS.items()}


def clamp_setpoints(values):
    result = {}
    for name, (_, low, high) in SETPOINT_LIMITS.items():
        result[name] = min(high, max(low, values[name]))
    for tank in ("LT101", "LT201"):      # keep start at least 5 % below stop
        result[f"{tank}_STOP"] = max(result[f"{tank}_STOP"], result[f"{tank}_START"] + 5)
    return result


@dataclass
class Sense:
    values: dict          # analog readings by tag
    bad: set              # tags whose signal has failed
    running: dict         # pump name -> running feedback
    tripped: set          # pumps with a fault
    open: set             # valves proven open
    closed: set           # valves proven closed


@dataclass
class Operator:
    auto: dict = field(default_factory=lambda: dict.fromkeys(PUMPS + VALVES, True))
    command: dict = field(default_factory=lambda: dict.fromkeys(PUMPS + VALVES, False))
    setpoints: dict = field(default_factory=default_setpoints)
    backwash_start: bool = False
    fault_reset: bool = False


@dataclass
class Outputs:
    actuators: Actuators
    backwash_step: int
    backwash_fault: bool
    inhibits: set
    duty: str
    permits: dict         # device -> a start or open would be accepted now
    release: set          # manual commands to forget: the device is not obeying
    valve_faults: set     # valves that did not arrive in time
    backwash_ready: bool
    levels: dict          # clear-water levels actually in use, %


class Plc:
    def __init__(self):
        self.intake_wanted = False
        self.filtration_wanted = False
        self.distribution_wanted = False
        self.raw_water_ok = True
        self.duty = "P201A"
        self.backwash_step = BW_IDLE
        self.backwash_fault = False
        self._step_time = 0.0
        self._dp_time = 0.0
        self._dose_integral = 0.0
        self._travel = dict.fromkeys(VALVES, 0.0)
        self._obeying = set()   # manual pumps that are running, or only paused

    # -- sequence ------------------------------------------------------------
    def _backwash(self, sense, operator, dt):
        setpoints = operator.setpoints
        if operator.fault_reset:
            self.backwash_fault = False
        level = sense.values["LT201"]
        all_auto = all(operator.auto[d] for d in BACKWASH_DEVICES)

        feeding = sense.running["P201A"] or sense.running["P201B"]
        high = feeding and sense.values["PDT201"] > setpoints["BACKWASH_DP"]
        self._dp_time = self._dp_time + dt if high else 0.0

        if self.backwash_step == BW_IDLE:
            requested = operator.backwash_start or self._dp_time >= BACKWASH_DP_DELAY_S
            if requested and self._can_wash(sense, operator):
                self._go(BW_STOP_FEED)
            return

        self._step_time += dt
        step = self.backwash_step
        done = {
            BW_STOP_FEED: not feeding,
            BW_CLOSE_FILTER: all(v in sense.closed for v in FILTER_VALVES),
            BW_OPEN_WASH: all(v in sense.open for v in WASH_VALVES),
            BW_WASH: self._step_time >= setpoints["BACKWASH_TIME"],
            BW_STOP_WASH: not sense.running["P202"],
            BW_CLOSE_WASH: all(v in sense.closed for v in WASH_VALVES),
        }[step]

        low = "LT201" in sense.bad or level < BACKWASH_ABORT_PCT
        stuck = step != BW_WASH and self._step_time > BACKWASH_STEP_TIMEOUT_S
        dead = (step == BW_WASH and self._step_time > BACKWASH_PUMP_PROOF_S
                and not sense.running["P202"])
        if not all_auto or "P202" in sense.tripped or low or dead or (stuck and not done):
            self.backwash_fault = True
            self._go(BW_IDLE)
        elif done:
            if step == BW_CLOSE_WASH:
                self.duty = "P201B" if self.duty == "P201A" else "P201A"
                self._go(BW_IDLE)
            else:
                self._go(step + 1)

    def _can_wash(self, sense, operator):
        return ("LT201" not in sense.bad and not self.backwash_fault
                and sense.values["LT201"] > backwash_start_level(operator.setpoints["BACKWASH_TIME"])
                and all(operator.auto[d] for d in BACKWASH_DEVICES))

    def _go(self, step):
        self.backwash_step = step
        self._step_time = 0.0
        self._dp_time = 0.0

    # -- scan ----------------------------------------------------------------
    def scan(self, sense, operator, dt):
        setpoints = operator.setpoints
        value, bad = sense.values, sense.bad
        raw, clear = value["LT101"], value["LT201"]

        # clear-water levels that depend on how long a wash takes
        reserve = backwash_start_level(setpoints["BACKWASH_TIME"])
        stop_supply = max(DISTRIBUTION_STOP_PCT, reserve + 3)
        restart_supply = stop_supply + DISTRIBUTION_HYSTERESIS_PCT
        trip_supply = max(DISTRIBUTION_TRIP_PCT, reserve)
        filter_from = max(setpoints["LT201_START"], restart_supply + 2)
        filter_to = max(setpoints["LT201_STOP"], filter_from + 5)

        # demands with hysteresis
        if raw < setpoints["LT101_START"]:
            self.intake_wanted = True
        elif raw > setpoints["LT101_STOP"]:
            self.intake_wanted = False
        if clear < filter_from:
            self.filtration_wanted = True
        elif clear > filter_to:
            self.filtration_wanted = False
        if clear > restart_supply:
            self.distribution_wanted = True
        elif clear < stop_supply:
            self.distribution_wanted = False
        resume = min(RAW_RESUME_PCT, max(RAW_LOW_PCT + 2, setpoints["LT101_STOP"] - 2))
        if raw < RAW_LOW_PCT:
            self.raw_water_ok = False
        elif raw > resume:
            self.raw_water_ok = True

        self._backwash(sense, operator, dt)

        # duty / standby
        other = "P201B" if self.duty == "P201A" else "P201A"
        if self.duty in sense.tripped and other not in sense.tripped:
            self.duty = other
        other = "P201B" if self.duty == "P201A" else "P201A"
        step = self.backwash_step
        washing = step != BW_IDLE

        filtering = (self.filtration_wanted and self.raw_water_ok
                     and not washing and not self.backwash_fault)
        auto = {
            "P101": self.intake_wanted,
            "XV101": self.intake_wanted,
            "XV201": filtering or step == BW_STOP_FEED,
            "XV202": filtering or step == BW_STOP_FEED,
            "P201A": filtering and self.duty == "P201A",
            "P201B": filtering and self.duty == "P201B",
            "XV203": step in (BW_OPEN_WASH, BW_WASH, BW_STOP_WASH),
            "XV204": step in (BW_OPEN_WASH, BW_WASH, BW_STOP_WASH),
            "P202": step == BW_WASH,
            "P301": value["FT201"] > MIN_DOSING_FLOW_M3H,
            "P401": self.distribution_wanted,
            "XV401": self.distribution_wanted,
        }
        wanted = {d: auto[d] if operator.auto[d] else operator.command[d]
                  for d in PUMPS + VALVES}

        # valves: filter side and wash side must never be open together
        valves = dict((v, wanted[v]) for v in VALVES)
        filter_shut = all(v in sense.closed for v in FILTER_VALVES)
        wash_shut = all(v in sense.closed for v in WASH_VALVES)
        for v in FILTER_VALVES:
            valves[v] = wanted[v] and wash_shut
        for v in WASH_VALVES:
            valves[v] = wanted[v] and filter_shut and not any(valves[f] for f in FILTER_VALVES)

        # pump interlocks
        def proven(*names):
            return all(n in sense.open for n in names)

        def good(*tags):
            return not bad.intersection(tags)

        # A pump may run if nothing threatens it (safe) and the plant is lined
        # up for it (ready): its valves open, water flowing, no wash going on.
        feed_safe = (good("LT101", "LT201") and raw > 8 and clear < 97
                     and not self.backwash_fault)
        safe = {
            "P101": good("LT101") and raw < 95,
            "P201A": feed_safe and not sense.running["P201B"],
            "P201B": feed_safe and not sense.running["P201A"],
            "P202": good("LT201") and clear > BACKWASH_ABORT_PCT,
            "P301": True,
            "P401": good("LT201") and clear > trip_supply,
        }
        needs = {"P101": ("XV101",), "P201A": FILTER_VALVES, "P201B": FILTER_VALVES,
                 "P202": WASH_VALVES, "P301": (), "P401": ("XV401",)}
        ready = {p: proven(*needs[p]) for p in PUMPS}
        ready["P201A"] = ready["P201B"] = proven(*FILTER_VALVES) and not washing
        ready["P202"] = proven(*WASH_VALVES) and filter_shut
        ready["P301"] = value["FT201"] > MIN_DOSING_FLOW_M3H
        permit = {p: safe[p] and ready[p] for p in PUMPS}
        # Both filter pumps asked for at once: only one may be let through.
        if wanted[self.duty] and wanted[other] and permit[self.duty] and permit[other]:
            automatic = [p for p in (self.duty, other) if operator.auto[p]]
            if len(automatic) == 1:          # the operator's choice comes first
                loser = automatic[0]
            else:
                loser = self.duty if self.duty in sense.tripped else other
            permit[loser] = False
        inhibits = {p[:4] for p in PUMPS if wanted[p] and not permit[p]}
        permits = {p: permit[p] and p not in sense.tripped for p in PUMPS}
        pumps = {p: wanted[p] and permits[p] for p in PUMPS}

        for v in VALVES:
            permits[v] = True
        for v in FILTER_VALVES:
            permits[v] = wash_shut
        for v in WASH_VALVES:
            permits[v] = filter_shut and not any(valves[f] for f in FILTER_VALVES)

        energised = {**pumps, **valves}
        # A manual command that cannot be obeyed is forgotten, so that nothing
        # starts by surprise later. The exception: a pump that was running and
        # is only waiting for the plant's own routine (filtration pausing, a
        # backwash, an automatic valve closing) carries on afterwards.
        commanded = {d for d in PUMPS + VALVES if not operator.auto[d] and operator.command[d]}

        def only_paused(p):
            return (safe[p] and p not in sense.tripped and p != "P202" and all(
                v in sense.open or (operator.auto[v] and self._travel[v] <= VALVE_TRAVEL_TIMEOUT_S)
                for v in needs[p]))

        paused = {p for p in PUMPS if p in commanded and not energised[p]
                  and p in self._obeying and only_paused(p)}
        self._obeying = {p for p in PUMPS if p in commanded and energised[p]} | paused
        release = {d for d in commanded if not energised[d]} - paused

        for v in VALVES:
            arrived = v in (sense.open if valves[v] else sense.closed)
            self._travel[v] = 0.0 if arrived else self._travel[v] + dt
        valve_faults = {v for v in VALVES if self._travel[v] > VALVE_TRAVEL_TIMEOUT_S}

        dose = self._dose(value, bad, operator, pumps["P301"], dt)
        return Outputs(Actuators(pumps, valves, dose), step, self.backwash_fault,
                       inhibits, self.duty, permits, release, valve_faults,
                       step == BW_IDLE and self._can_wash(sense, operator),
                       {"USE_LT201_START": filter_from, "USE_LT201_STOP": filter_to,
                        "SUPPLY_TRIP": trip_supply})

    def _dose(self, value, bad, operator, running, dt):
        """Flow-paced dosing with PI trim on the chlorine residual."""
        if not running:
            return 0.0
        if not operator.auto["P301"]:
            return operator.setpoints["DOSE_MANUAL"]
        setpoint = operator.setpoints["CL_SETPOINT"]
        feed_forward = 100 * value["FT201"] * setpoint / DOSE_MAX_G_H
        if "AT301" in bad:
            return min(100.0, feed_forward)
        error = setpoint - value["AT301"]
        output = feed_forward + 40 * error + self._dose_integral
        if 0 < output < 100:                       # anti-windup
            self._dose_integral = min(30.0, max(-30.0, self._dose_integral + 0.02 * error * dt))
        return min(100.0, max(0.0, output))
