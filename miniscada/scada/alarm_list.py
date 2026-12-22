"""The plant's alarm configuration.

Priorities: 1 = act now (safety of supply or water quality), 2 = act soon,
3 = for information. Delays are in plant seconds.
"""

from ..plant.physics import VALVES
from .alarms import Definition as D

DEFINITIONS = [
    # id         tag          kind   limit  dead delay pri  message
    D("LAH-101", "LT101", "high", 92, 2, 10, 2, "T-101 raw water level high"),
    D("LAL-101", "LT101", "low", 15, 2, 10, 2, "T-101 raw water level low"),
    D("LAH-201", "LT201", "high", 95, 2, 10, 2, "T-201 clear water level high"),
    D("LAL-201", "LT201", "low", 35, 3, 10, 2, "T-201 clear water level low"),
    D("LALL-201", "LT201", "low", 19, 2, 5, 1, "T-201 level very low, supply at risk"),
    D("PDAH-201", "PDT201", "high", 62, 5, 15, 3, "Filter F-201 differential pressure high"),
    D("AAH-AT201", "AT201", "high", 1.0, 0.1, 40, 1, "Filtered water turbidity high"),
    D("AAL-AT301", "AT301", "low", 0.5, 0.05, 30, 1, "Chlorine residual low, disinfection at risk"),
    D("AAH-AT301", "AT301", "high", 1.8, 0.1, 30, 2, "Chlorine residual high"),
    D("XA-P101", "P101_FAULT", "on", 0, 0, 0, 2, "P-101 intake pump fault"),
    D("XA-P201A", "P201A_FAULT", "on", 0, 0, 0, 2, "P-201A filter feed pump fault"),
    D("XA-P201B", "P201B_FAULT", "on", 0, 0, 0, 2, "P-201B filter feed pump fault"),
    D("XA-P202", "P202_FAULT", "on", 0, 0, 0, 2, "P-202 backwash pump fault"),
    D("XA-P301", "P301_FAULT", "on", 0, 0, 0, 1, "P-301 chlorine dosing pump fault"),
    D("XA-P401", "P401_FAULT", "on", 0, 0, 0, 1, "P-401 distribution pump fault"),
    *(D(f"YA-{v}", f"{v}_FAULT", "on", 0, 0, 0, 2,
        f"{v[:2]}-{v[2:]} did not reach its commanded position") for v in VALVES),
    D("XS-P401", "P401_RUN", "off", 0, 0, 30, 1, "No water supply: P-401 is stopped"),
    D("YA-BW", "BACKWASH_FAULT", "on", 0, 0, 0, 2, "Backwash sequence aborted"),
    D("SF-LT101", "LT101_BAD", "on", 0, 0, 0, 1, "LT-101 level signal failed"),
    D("SF-LT201", "LT201_BAD", "on", 0, 0, 0, 1, "LT-201 level signal failed"),
    D("SF-AT201", "AT201_BAD", "on", 0, 0, 0, 2, "AT-201 turbidity signal failed"),
    D("SF-AT301", "AT301_BAD", "on", 0, 0, 0, 2, "AT-301 chlorine signal failed"),
    # raised by the SCADA itself
    D("COMMS", "COMMS_LOST", "on", 0, 0, 0, 1, "Communication with the controller lost"),
    D("STALL", "PLC_STALLED", "on", 0, 0, 0, 1, "Controller heartbeat has stopped"),
]
