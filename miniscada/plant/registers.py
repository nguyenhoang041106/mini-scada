"""The register map: what lives at which Modbus address, and how it is scaled.

Both ends read this module: the plant publishes with it, and the SCADA uses it
as its tag database (on a real project this comes from the PLC documentation).
docs/register-map.md is generated from it.
"""

from typing import NamedTuple

from .physics import FAULTS, PUMPS, VALVES
from .plc import SETPOINT_LIMITS

DEVICES = PUMPS + VALVES


class Point(NamedTuple):
    table: str          # "coils", "discrete_inputs", "inputs" or "holding"
    address: int        # zero-based, as sent on the wire
    name: str
    scale: int = 1      # raw = engineering value * scale
    unit: str = ""
    description: str = ""


def _coils():
    points = []
    for index, device in enumerate(DEVICES):
        points.append(Point("coils", 2 * index, f"{device}_AUTO",
                            description=f"{device} in automatic mode"))
        points.append(Point("coils", 2 * index + 1, f"{device}_CMD",
                            description=f"{device} manual {'open' if device in VALVES else 'run'} command"))
    points.append(Point("coils", 30, "BACKWASH_START", description="start a backwash (resets itself)"))
    points.append(Point("coils", 31, "FAULT_RESET", description="reset latched faults (resets itself)"))
    for index, fault in enumerate(FAULTS):
        points.append(Point("coils", 40 + index, f"SIM_{fault}",
                            description="simulator only: inject this fault"))
    return points


def _discrete_inputs():
    names = []
    for pump in PUMPS:
        names += [(f"{pump}_RUN", "running feedback"), (f"{pump}_FAULT", "drive fault")]
    for valve in VALVES:
        names += [(f"{valve}_OPEN", "open limit switch"), (f"{valve}_CLOSED", "closed limit switch")]
    names += [(f"{tag}_BAD", "signal failure") for tag in ("LT101", "LT201", "AT201", "AT301")]
    names += [("BACKWASH_ACTIVE", "backwash sequence running"),
              ("BACKWASH_FAULT", "backwash sequence aborted")]
    names += [(f"{group}_INHIBIT", "a requested start is blocked by an interlock")
              for group in ("P101", "P201", "P202", "P301", "P401")]
    names += [(f"{d}_OUT", "controller is commanding it on or open") for d in DEVICES]
    names += [(f"{d}_PERMIT", "a start or open would be accepted now") for d in DEVICES]
    names += [(f"{valve}_FAULT", "did not reach its commanded position") for valve in VALVES]
    names += [("BACKWASH_READY", "a backwash would start if requested")]
    return [Point("discrete_inputs", i, name, description=text)
            for i, (name, text) in enumerate(names)]


def _inputs():
    rows = [
        ("LT101", 100, "%", "raw water tank level"),
        ("LT201", 100, "%", "clear water tank level"),
        ("FT101", 10, "m3/h", "intake flow"),
        ("FT201", 10, "m3/h", "filter flow"),
        ("FT401", 10, "m3/h", "distribution flow"),
        ("PDT201", 10, "kPa", "filter differential pressure"),
        ("AT201", 100, "NTU", "filtered water turbidity"),
        ("AT301", 100, "mg/L", "free chlorine residual"),
        ("P301_SPEED", 10, "%", "dosing pump speed"),
        ("BACKWASH_STEP", 1, "", "0 idle, 1-6 sequence step"),
        ("DUTY", 1, "", "duty filter pump: 1 = P201A, 2 = P201B"),
        ("TIME_HI", 1, "s", "plant time in seconds, high word"),
        ("TIME_LO", 1, "s", "plant time in seconds, low word"),
        ("HEARTBEAT", 1, "", "increments while the controller runs"),
        ("USE_LT201_START", 100, "%", "filtration start level actually in use"),
        ("USE_LT201_STOP", 100, "%", "filtration stop level actually in use"),
        ("SUPPLY_TRIP", 100, "%", "T-201 level below which P-401 may not run"),
    ]
    return [Point("inputs", i, *row) for i, row in enumerate(rows)]


# name: (scale, unit, title, note)
SETPOINT_INFO = {
    "LT101_START": (100, "%", "Intake starts below", "T-101 level"),
    "LT101_STOP": (100, "%", "Intake stops above", "T-101 level"),
    "LT201_START": (100, "%", "Filtration starts below", "T-201 level"),
    "LT201_STOP": (100, "%", "Filtration stops above", "T-201 level"),
    "CL_SETPOINT": (100, "mg/L", "Chlorine target", "automatic dosing"),
    "DOSE_MANUAL": (10, "%", "Dosing speed", "when P-301 is in manual"),
    "BACKWASH_DP": (10, "kPa", "Backwash starts at", "filter pressure drop"),
    "BACKWASH_TIME": (1, "s", "Wash duration", "per backwash"),
    "DEMAND_FACTOR": (1, "%", "Town demand", "percent of the normal daily pattern"),
}


def label(device):
    """P201A -> P-201A, the way it is written on a drawing."""
    letters = len(device) - len(device.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
    return f"{device[:letters]}-{device[letters:]}"


def _holding():
    points = []
    for index, (name, (default, low, high)) in enumerate(SETPOINT_LIMITS.items()):
        scale, unit, _, _ = SETPOINT_INFO[name]
        points.append(Point("holding", index, f"SP_{name}", scale, unit,
                            f"setpoint, {low:g} to {high:g}, default {default:g}"))
    return points


TABLES = {
    "coils": _coils(),
    "discrete_inputs": _discrete_inputs(),
    "inputs": _inputs(),
    "holding": _holding(),
}
POINTS = {point.name: point for points in TABLES.values() for point in points}


def size(table):
    return max(point.address for point in TABLES[table]) + 1


def locate(name):
    point = POINTS[name]
    return point.table, point.address


def to_raw(name, value):
    point = POINTS[name]
    if point.table in ("coils", "discrete_inputs"):
        return bool(value)
    return min(0xFFFF, max(0, int(round(value * point.scale))))


def to_engineering(name, raw):
    point = POINTS[name]
    if point.table in ("coils", "discrete_inputs"):
        return bool(raw)
    return raw / point.scale
