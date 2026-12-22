"""Poll the controller, evaluate alarms, keep history and pass on commands."""

import math
import threading
from collections import deque

from ..modbus.errors import ModbusError
from ..plant import registers as R
from ..plant.physics import FAULTS, PUMPS, VALVES
from ..plant.plc import SETPOINT_LIMITS
from .alarm_list import DEFINITIONS
from .alarms import AlarmEngine
from .events import EventLog

ANALOGS = ("LT101", "LT201", "FT101", "FT201", "FT401", "PDT201", "AT201", "AT301",
           "P301_SPEED")
BAD_QUALITY_BITS = ("LT101", "LT201", "AT201", "AT301")
HISTORY_PERIOD_S = 10
HISTORY_ROWS = 2160                     # six plant hours
STALL_POLLS = 6
BACKWASH_STEPS = ("finished", "stopping filter pumps", "closing filter valves",
                  "opening wash valves", "washing", "stopping wash pump",
                  "closing wash valves")


class CommandError(Exception):
    """An operator request that was not carried out, with the reason."""


def clock(seconds):
    seconds = int(seconds)
    return f"{seconds // 3600 % 24:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


class Scada:
    """Thread safe: one lock covers the Modbus connection and all state."""

    def __init__(self, client, log_path=None):
        self.client = client
        self.alarms = AlarmEngine(DEFINITIONS)
        self.log = EventLog(path=log_path)
        self._history = deque(maxlen=HISTORY_ROWS)
        self._lock = threading.RLock()
        self._values = {}               # last good poll: analogs
        self._bits = {}                 # last good poll: coils and discrete inputs
        self._setpoints = {}
        self._time = 0
        self._step = 0
        self._duty = 1
        self._comms = None              # None until the first poll
        self._heartbeat = None
        self._frozen_polls = 0

    # -- reading ----------------------------------------------------------------
    def _read_table(self, table, reader):
        raw = reader(0, R.size(table))
        return {p.name: R.to_engineering(p.name, raw[p.address]) for p in R.TABLES[table]}

    def _read_controller(self):
        client = self.client
        return (self._read_table("inputs", client.read_input_registers),
                self._read_table("discrete_inputs", client.read_discrete_inputs),
                self._read_table("coils", client.read_coils),
                self._read_table("holding", client.read_holding_registers))

    def poll(self):
        with self._lock:
            try:
                inputs, discrete, coils, holding = self._read_controller()
            except ModbusError as error:
                if self._comms is not False:
                    self.log.add(self._time, "system", f"Communication lost: {error}", 1)
                self._comms = False
                self._apply(self.alarms.update({"COMMS_LOST": True}, self._time))
                return self.frame()

            now = int(inputs["TIME_HI"]) * 65536 + int(inputs["TIME_LO"])
            first = not self._bits
            if self._comms is False:
                self.log.add(now, "system", "Communication restored")
            self._comms = True

            heartbeat = inputs["HEARTBEAT"]
            self._frozen_polls = self._frozen_polls + 1 if heartbeat == self._heartbeat else 0
            self._heartbeat = heartbeat

            bits = {name: int(value) for name, value in {**discrete, **coils}.items()}
            if not first:
                self._log_changes(bits, inputs, now)
            else:
                self.log.add(now, "system", "Connected to the controller")
            self._time = now
            self._step = int(inputs["BACKWASH_STEP"])
            self._duty = int(inputs["DUTY"])
            self._bits = bits
            self._setpoints = holding
            self._values = {tag: inputs[tag] for tag in ANALOGS}

            values = {**self._values, **bits, "COMMS_LOST": False,
                      "PLC_STALLED": self._frozen_polls >= STALL_POLLS}
            bad = {tag for tag in BAD_QUALITY_BITS if bits[f"{tag}_BAD"]}
            self._apply(self.alarms.update(values, now, bad))

            if not self._history or now - self._history[-1]["t"] >= HISTORY_PERIOD_S:
                self._history.append({"t": now, **self._values})
            return self.frame()

    def _log_changes(self, bits, inputs, now):
        for device in PUMPS:
            key = f"{device}_RUN"
            if bits[key] != self._bits[key]:
                self.log.add(now, "equipment", f"{R.label(device)} {'started' if bits[key] else 'stopped'}")
        for device in VALVES:
            for limit, word in (("OPEN", "opened"), ("CLOSED", "closed")):
                key = f"{device}_{limit}"
                if bits[key] and not self._bits[key]:
                    self.log.add(now, "equipment", f"{R.label(device)} {word}")
        step = int(inputs["BACKWASH_STEP"])
        if step != self._step:
            self.log.add(now, "equipment", f"Backwash: {BACKWASH_STEPS[step]}")
        if int(inputs["DUTY"]) != self._duty:
            pump = "P201A" if int(inputs["DUTY"]) == 1 else "P201B"
            self.log.add(now, "equipment", f"Duty filter pump is now {R.label(pump)}")

    def _apply(self, transitions):
        words = {"raised": "ALARM", "cleared": "Cleared", "acked": "Acknowledged"}
        for t in transitions:
            kind = "operator" if t.change == "acked" else "alarm"
            self.log.add(t.time, kind, f"{words[t.change]}: {t.definition.message}",
                         t.definition.priority)

    # -- views ------------------------------------------------------------------
    def frame(self):
        with self._lock:
            return {
                "t": self._time,
                "comms": bool(self._comms),
                "v": dict(self._values),
                "d": dict(self._bits),
                "sp": dict(self._setpoints),
                "step": self._step,
                "duty": self._duty,
                "alarms": self.alarms.active(),
            }

    def history(self):
        with self._lock:
            return list(self._history)

    def events(self, after=0):
        with self._lock:
            return self.log.since(after)

    # -- operator actions ---------------------------------------------------------
    def acknowledge(self, alarm_id=None):
        with self._lock:
            if alarm_id is None:
                self._apply(self.alarms.acknowledge_all(self._time))
                return
            try:
                self._apply(self.alarms.acknowledge(alarm_id, self._time))
            except (KeyError, TypeError):
                raise CommandError(f"unknown alarm {alarm_id!r}") from None

    def command(self, request):
        """Validate an operator request and turn it into Modbus writes."""
        if not isinstance(request, dict):
            raise CommandError("a command must be a JSON object")
        handler = {
            "mode": self._set_mode,
            "command": self._set_command,
            "setpoint": self._set_setpoint,
            "backwash": lambda r: self._pulse("BACKWASH_START", "Backwash requested"),
            "reset": lambda r: self._pulse("FAULT_RESET", "Fault reset requested"),
            "fault": self._set_fault,
        }.get(request.get("type") if isinstance(request.get("type"), str) else None)
        if handler is None:
            raise CommandError("unknown command type")
        with self._lock:
            if not self._comms:
                raise CommandError("no communication with the controller")
            try:
                handler(request)
            except ModbusError as error:
                raise CommandError(f"the controller did not accept it: {error}") from error

    @staticmethod
    def _device(request):
        device = request.get("device")
        if device not in R.DEVICES:
            raise CommandError(f"unknown device {device!r}")
        return device

    @staticmethod
    def _boolean(request, key):
        value = request.get(key)
        if not isinstance(value, bool):
            raise CommandError(f"{key!r} must be true or false")
        return value

    def _log_operator(self, message):
        self.log.add(self._time, "operator", message)

    def _set_mode(self, request):
        device, auto = self._device(request), self._boolean(request, "auto")
        _, address = R.locate(f"{device}_AUTO")
        if auto:
            self.client.write_coil(address, True)
        else:
            # Bumpless transfer: the manual command starts at the present state.
            fresh = self._read_table("discrete_inputs", self.client.read_discrete_inputs)
            present = fresh[f"{device}_OPEN" if device in VALVES else f"{device}_RUN"]
            self.client.write_coils(address, [False, present])
        self._log_operator(f"{R.label(device)} set to {'AUTO' if auto else 'MANUAL'}")

    def _set_command(self, request):
        device, on = self._device(request), self._boolean(request, "on")
        _, address = R.locate(f"{device}_AUTO")
        if self.client.read_coils(address, 1)[0]:
            raise CommandError(f"{R.label(device)} is in automatic; switch it to manual first")
        self.client.write_coil(address + 1, on)
        words = ("OPEN", "CLOSE") if device in VALVES else ("RUN", "STOP")
        self._log_operator(f"{R.label(device)} command: {words[0] if on else words[1]}")

    def _set_setpoint(self, request):
        name, value = request.get("name"), request.get("value")
        if not isinstance(name, str) or name[:3] != "SP_" or name[3:] not in SETPOINT_LIMITS:
            raise CommandError(f"unknown setpoint {name!r}")
        _, low, high = SETPOINT_LIMITS[name[3:]]
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not math.isfinite(value) or not low <= value <= high:
            raise CommandError(f"{name} must be a number from {low:g} to {high:g}")
        _, address = R.locate(name)
        self.client.write_register(address, R.to_raw(name, value))
        _, unit, title, _ = R.SETPOINT_INFO[name[3:]]
        self._log_operator(f"{title}: changed to {value:g} {unit}")

    def _pulse(self, coil, message):
        _, address = R.locate(coil)
        self.client.write_coil(address, True)
        self._log_operator(message)

    def _set_fault(self, request):
        name, active = request.get("name"), self._boolean(request, "active")
        if name not in FAULTS:
            raise CommandError(f"unknown simulator fault {name!r}")
        _, address = R.locate(f"SIM_{name}")
        self.client.write_coil(address, active)
        self._log_operator(f"Simulator: {name} {'injected' if active else 'removed'}")
