"""Static description of the plant for the dashboard (also stored in recordings)."""

from ..plant import registers as R
from ..plant.physics import FAULTS
from ..plant.plc import SETPOINT_LIMITS
from .alarm_list import DEFINITIONS


def meta(live):
    return {
        "live": live,
        "setpoints": {f"SP_{name}": {"min": low, "max": high, "unit": R.SETPOINT_INFO[name][1],
                                     "title": R.SETPOINT_INFO[name][2],
                                     "note": R.SETPOINT_INFO[name][3]}
                      for name, (_, low, high) in SETPOINT_LIMITS.items()},
        "faults": list(FAULTS),
        "alarms": {d.id: {"tag": d.tag, "kind": d.kind, "limit": d.limit,
                          "priority": d.priority, "message": d.message}
                   for d in DEFINITIONS},
    }
