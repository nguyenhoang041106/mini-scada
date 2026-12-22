"""Join process model, control logic and the Modbus data tables."""

from ..modbus.datastore import DataStore
from . import registers as R
from .physics import FAULTS, PUMPS, VALVES, Plant
from .plc import Operator, Plc, Sense, clamp_setpoints, default_setpoints


class PlantSimulator:
    def __init__(self, seed=0, noise=True):
        self.plant = Plant(seed=seed, noise=noise)
        self.plc = Plc()
        self.store = DataStore(**{table: R.size(table) for table in
                                  ("coils", "discrete_inputs", "holding")},
                               inputs=R.size("inputs"))
        self.heartbeat = 0
        for device in R.DEVICES:
            self._write(f"{device}_AUTO", True)
        for name, value in default_setpoints().items():
            self._write(f"SP_{name}", value)
        self._outputs = self.plc.scan(self._sense(), self._operator(), 0.0)
        self._publish()

    # -- register access ------------------------------------------------------
    def _read(self, name):
        table, address = R.locate(name)
        return R.to_engineering(name, self.store.read(table, address, 1)[0])

    def _write(self, name, value):
        table, address = R.locate(name)
        self.store.write(table, address, [R.to_raw(name, value)])

    # -- one scan ---------------------------------------------------------------
    def _operator(self):
        setpoints = clamp_setpoints({n: self._read(f"SP_{n}") for n in default_setpoints()})
        for name, value in setpoints.items():
            self._write(f"SP_{name}", value)
        operator = Operator(
            auto={d: self._read(f"{d}_AUTO") for d in R.DEVICES},
            command={d: self._read(f"{d}_CMD") for d in R.DEVICES},
            setpoints=setpoints,
            backwash_start=self._read("BACKWASH_START"),
            fault_reset=self._read("FAULT_RESET"),
        )
        self._write("BACKWASH_START", False)
        self._write("FAULT_RESET", False)
        return operator

    def _sense(self):
        plant = self.plant
        return Sense(
            values=plant.measurements(),
            bad=plant.bad_sensors,
            running={name: m.running for name, m in plant.pumps.items()},
            tripped={name for name, m in plant.pumps.items() if m.tripped},
            open={name for name, v in plant.valves.items() if v.is_open},
            closed={name for name, v in plant.valves.items() if v.is_closed},
        )

    def step(self, dt=0.1):
        plant = self.plant
        plant.faults = {f for f in FAULTS if self._read(f"SIM_{f}")}
        operator = self._operator()
        if operator.fault_reset:
            for name, motor in plant.pumps.items():
                if f"{name}_TRIP" not in plant.faults:
                    motor.reset()
        self._outputs = self.plc.scan(self._sense(), operator, dt)
        for device in self._outputs.release:
            self._write(f"{device}_CMD", False)
        plant.step(dt, self._outputs.actuators,
                   demand_factor=operator.setpoints["DEMAND_FACTOR"] / 100)
        self.heartbeat = (self.heartbeat + 1) & 0xFFFF
        self._publish()

    def run(self, seconds, dt=0.1):
        for _ in range(int(round(seconds / dt))):
            self.step(dt)

    # -- outputs ----------------------------------------------------------------
    def _publish(self):
        plant, out = self.plant, self._outputs
        for tag, value in plant.measurements().items():
            self._write(tag, value)
        for name in PUMPS:
            self._write(f"{name}_RUN", plant.pumps[name].running)
            self._write(f"{name}_FAULT", plant.pumps[name].tripped)
        for name in VALVES:
            self._write(f"{name}_OPEN", plant.valves[name].is_open)
            self._write(f"{name}_CLOSED", plant.valves[name].is_closed)
        for name, on in {**out.actuators.pumps, **out.actuators.valves}.items():
            self._write(f"{name}_OUT", on)
        for name, permitted in out.permits.items():
            self._write(f"{name}_PERMIT", permitted)
        for name in VALVES:
            self._write(f"{name}_FAULT", name in out.valve_faults)
        self._write("BACKWASH_READY", out.backwash_ready)
        for tag in ("LT101", "LT201", "AT201", "AT301"):
            self._write(f"{tag}_BAD", tag in plant.bad_sensors)
        self._write("BACKWASH_ACTIVE", out.backwash_step != 0)
        self._write("BACKWASH_FAULT", out.backwash_fault)
        for group in ("P101", "P201", "P202", "P301", "P401"):
            self._write(f"{group}_INHIBIT", group in out.inhibits)
        time_s = int(plant.time_s)
        self._write("TIME_HI", time_s >> 16)
        self._write("TIME_LO", time_s & 0xFFFF)
        self._write("P301_SPEED", plant.dose_pct)
        self._write("BACKWASH_STEP", out.backwash_step)
        self._write("DUTY", 1 if out.duty == "P201A" else 2)
        self._write("HEARTBEAT", self.heartbeat)
        for name, level in out.levels.items():
            self._write(name, level)
