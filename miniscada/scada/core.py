"""Poll the controller, evaluate alarms, keep history and pass on commands."""

import threading
from collections import deque

from ..modbus.errors import ModbusError
from ..plant import registers as R
from ..plant.physics import FAULTS, PUMPS, VALVES
from ..plant.plc import BACKWASH_DEVICES, SETPOINT_LIMITS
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
    """Thread safe. One lock takes turns on the Modbus connection; a second
    guards the state and is never held while waiting for the network, so the
    screen stays usable when the controller is slow or silent."""

    def __init__(self, client, log_path=None):
        self.client = client
        self.alarms = AlarmEngine(DEFINITIONS)
        self.log = EventLog(path=log_path)
        self._history = deque(maxlen=HISTORY_ROWS)
        self._io = threading.Lock()     # taken before _lock, never after it
        self._lock = threading.RLock()
        self.generation = 0             # goes up when the history is thrown away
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
        with self._io:
            try:
                reading = self._read_controller()
            except ModbusError as error:
                reading = error
            with self._lock:
                return self._take_in(reading)

    def _take_in(self, reading):
        """Fold one poll (the four tables, or why it failed) into the state."""
        if isinstance(reading, ModbusError):
            if self._comms is not False:
                self.log.add(self._time, "system", f"Communication lost: {reading}", 1)
            self._comms = False
            self._apply(self.alarms.update({"COMMS_LOST": True}, self._time))
            return self.frame()
        inputs, discrete, coils, holding = reading

        now = int(inputs["TIME_HI"]) * 65536 + int(inputs["TIME_LO"])
        first = not self._bits
        if self._comms is False:
            self.log.add(now, "system", "Communication restored")
        self._comms = True

        if not first and now < self._time:
            self.generation += 1
            self._history.clear()
            self.alarms.restart(now)
            self._heartbeat = None
            self.log.add(now, "system", "Controller restarted: trend history cleared")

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
        levels = ("USE_LT201_START", "USE_LT201_STOP", "SUPPLY_TRIP")
        self._setpoints = {**holding, **{name: inputs[name] for name in levels}}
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

        for device in PUMPS + VALVES:
            manual = not self._bits[f"{device}_AUTO"] and not bits[f"{device}_AUTO"]
            dropped = self._bits[f"{device}_CMD"] and not bits[f"{device}_CMD"]
            if manual and dropped and not bits[f"{device}_PERMIT"]:
                self.log.add(now, "equipment", f"{R.label(device)} manual command cancelled "
                                               "by a fault or interlock")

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
    def acknowledge(self, alarm_id=None, occurrence=None):
        """Acknowledge one alarm, or all. With an occurrence, only that one."""
        with self._lock:
            if alarm_id is None:
                self._apply(self.alarms.acknowledge_all(self._time))
            elif occurrence is None:
                self._check_alarm(alarm_id)
                self._apply(self.alarms.acknowledge(alarm_id, self._time))
            else:
                self.acknowledge_shown([(alarm_id, occurrence)])

    def _check_alarm(self, alarm_id):
        try:
            return self.alarms.occurrence(alarm_id)
        except (KeyError, TypeError):
            raise CommandError(f"unknown alarm {alarm_id!r}") from None

    def acknowledge_shown(self, shown):
        """Acknowledge what an operator actually saw: (id, occurrence) pairs."""
        with self._lock:
            current = [self._check_alarm(alarm_id) == seen for alarm_id, seen in shown]
            for (alarm_id, _), same in zip(shown, current):
                if same:
                    self._apply(self.alarms.acknowledge(alarm_id, self._time))
            if not all(current):
                raise CommandError("an alarm has changed since it was shown; check the list")

    def command(self, request):
        """Validate an operator request and turn it into Modbus writes."""
        if not isinstance(request, dict):
            raise CommandError("a command must be a JSON object")
        handler = {
            "mode": self._set_mode,
            "command": self._set_command,
            "setpoint": self._set_setpoint,
            "backwash": self._start_backwash,
            "reset": lambda r: self._pulse("FAULT_RESET", "Fault reset requested"),
            "fault": self._set_fault,
        }.get(request.get("type") if isinstance(request.get("type"), str) else None)
        if handler is None:
            raise CommandError("unknown command type")
        with self._io:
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
        with self._lock:
            self.log.add(self._time, "operator", message)

    def _set_mode(self, request):
        device, auto = self._device(request), self._boolean(request, "auto")
        _, address = R.locate(f"{device}_AUTO")
        if bool(self.client.read_coils(address, 1)[0]) == auto:
            return                      # already there: change nothing
        if auto:
            self.client.write_coil(address, True)
        else:
            # Bumpless transfer: the manual command starts at what the
            # controller is commanding now, and a running dosing pump keeps its
            # speed. A stopped one keeps the speed the operator chose for it.
            fresh = self._read_table("discrete_inputs", self.client.read_discrete_inputs)
            if device == "P301" and fresh["P301_OUT"]:
                speed = self._read_table("inputs", self.client.read_input_registers)["P301_SPEED"]
                _, dose = R.locate("SP_DOSE_MANUAL")
                self.client.write_register(dose, R.to_raw("SP_DOSE_MANUAL", speed))
                self._log_operator(f"Dosing speed in manual set to the present {speed:g} %")
            self.client.write_coils(address, [False, fresh[f"{device}_OUT"]])
        self._log_operator(f"{R.label(device)} set to {'AUTO' if auto else 'MANUAL'}")

    def _set_command(self, request):
        device, on = self._device(request), self._boolean(request, "on")
        _, address = R.locate(f"{device}_AUTO")
        if self.client.read_coils(address, 1)[0]:
            raise CommandError(f"{R.label(device)} is in automatic; switch it to manual first")
        if on:
            bits = self._read_table("discrete_inputs", self.client.read_discrete_inputs)
            if not bits[f"{device}_PERMIT"]:
                raise CommandError(f"{R.label(device)} is blocked by an interlock or a fault")
        self.client.write_coil(address + 1, on)
        with self._lock:                # so a deliberate stop is not read as a cancellation
            self._bits[f"{device}_CMD"] = int(on)
        words = ("OPEN", "CLOSE") if device in VALVES else ("RUN", "STOP")
        self._log_operator(f"{R.label(device)} command: {words[0] if on else words[1]}")

    def _set_setpoint(self, request):
        name, value = request.get("name"), request.get("value")
        if not isinstance(name, str) or name[:3] != "SP_" or name[3:] not in SETPOINT_LIMITS:
            raise CommandError(f"unknown setpoint {name!r}")
        _, low, high = SETPOINT_LIMITS[name[3:]]
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not low <= value <= high:          # also refuses NaN and infinity
            raise CommandError(f"{name} must be a number from {low:g} to {high:g}")
        _, address = R.locate(name)
        raw = R.to_raw(name, value)
        tank, _, end = name[3:].partition("_")
        if tank in ("LT101", "LT201"):
            # compared as the whole numbers on the wire, so exactly 5 % apart passes
            other = f"SP_{tank}_{'STOP' if end == 'START' else 'START'}"
            present = self.client.read_holding_registers(R.locate(other)[1], 1)[0]
            gap = R.to_raw(name, 5)
            if end == "START" and raw > present - gap:
                raise CommandError("the start level must be at least 5 % below the stop level")
            if end == "STOP" and raw < present + gap:
                raise CommandError("the stop level must be at least 5 % above the start level")
        self.client.write_register(address, raw)
        _, unit, title, _ = R.SETPOINT_INFO[name[3:]]
        self._log_operator(f"{title}: changed to {value:g} {unit}")

    def _start_backwash(self, request):
        bits = self._read_table("discrete_inputs", self.client.read_discrete_inputs)
        if bits["BACKWASH_ACTIVE"]:
            raise CommandError("a backwash is already running")
        if bits["BACKWASH_FAULT"]:
            raise CommandError("the last backwash was aborted: reset faults first")
        if not bits["BACKWASH_READY"]:
            coils = self._read_table("coils", self.client.read_coils)
            manual = [R.label(d) for d in BACKWASH_DEVICES if not coils[f"{d}_AUTO"]]
            if manual:
                raise CommandError(f"{', '.join(manual)} is in manual; a backwash needs automatic")
            raise CommandError("not enough water in T-201 for a wash of this length")
        self._pulse("BACKWASH_START", "Backwash requested")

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
