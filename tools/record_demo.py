"""Record a scripted run of the real program for the static demo.

    python -m tools.record_demo

The plant simulator, the Modbus TCP server and client and the SCADA core are the
same code as in a live run. Only the passing of time is driven by this script,
so the same code always produces the same recording.
"""

import json
from pathlib import Path

from miniscada.modbus.client import ModbusClient
from miniscada.modbus.server import ServerThread
from miniscada.plant.simulator import PlantSimulator
from miniscada.scada.core import Scada
from miniscada.scada.meta import meta

OUTPUT = Path(__file__).resolve().parents[1] / "web" / "demo" / "recording.json"
FRAME_S = 5                              # plant seconds between frames
WARM_UP_S = 600
SEED = 7

# (name in the "Jump to" menu, the alarm that incident must raise)
CHAPTERS = [
    ("Operator raises the chlorine target", None),
    ("Filter pump P-201A trips", "XA-P201A"),
    ("Muddy river water", "AAH-AT201"),
    ("Chlorine dosing stops", "AAL-AT301"),
    ("Town demand surges", "LAL-201"),
    ("Level transmitter LT-101 fails", "SF-LT101"),
    ("Valve XV-202 sticks during a backwash", "YA-BW"),
]


class Recorder:
    def __init__(self, sim, scada):
        self.sim = sim
        self.scada = scada
        self.frames = []
        self.chapters = []
        self.frame = None
        self._setpoints = None

    def poll(self):
        self.sim.run(FRAME_S, dt=0.5)
        self.frame = self.scada.poll()
        return self.frame

    def tick(self):
        frame = self.poll()
        row = {"t": frame["t"], "v": [frame["v"][k] for k in self.keys["v"]],
               "d": "".join(str(frame["d"][k]) for k in self.keys["d"]),
               "step": frame["step"], "duty": frame["duty"], "a": frame["alarms"]}
        if frame["sp"] != self._setpoints:
            self._setpoints = row["sp"] = frame["sp"]
        self.frames.append(row)

    def start(self):
        for _ in range(WARM_UP_S // FRAME_S):
            self.poll()
        self.keys = {"v": list(self.frame["v"]), "d": sorted(self.frame["d"])}
        self.tick()

    def run(self, seconds):
        for _ in range(seconds // FRAME_S):
            self.tick()

    def run_until(self, condition, limit, what):
        for _ in range(limit // FRAME_S):
            if condition(self.frame):
                return
            self.tick()
        raise RuntimeError(f"the script expected: {what}")

    def wait_for_alarm(self, alarm_id, limit=3600):
        self.run_until(lambda f: any(a["id"] == alarm_id and a["state"] != "returned"
                                     for a in f["alarms"]), limit, f"alarm {alarm_id}")

    def chapter(self):
        label = CHAPTERS[len(self.chapters)][0]
        self.chapters.append({"t": self.frame["t"], "label": label})

    def fault(self, name, active=True):
        self.scada.command({"type": "fault", "name": name, "active": active})

    def operator(self, **request):
        self.scada.command(request)

    def acknowledge(self, alarm_id=None):
        self.scada.acknowledge(alarm_id)


def script(r):
    """One morning at the plant. Some alarms are acknowledged, some are left."""
    r.run(120)
    r.chapter()
    r.operator(type="setpoint", name="SP_CL_SETPOINT", value=1.2)
    r.run(600)

    r.chapter()
    r.fault("P201A_TRIP")
    r.wait_for_alarm("XA-P201A")
    r.run(60)
    r.acknowledge("XA-P201A")
    r.run(480)
    r.fault("P201A_TRIP", False)
    r.operator(type="reset")
    r.run(300)

    r.chapter()
    r.fault("HIGH_TURBIDITY")
    r.wait_for_alarm("AAH-AT201")
    r.run(120)
    r.acknowledge("AAH-AT201")
    r.run(780)
    r.fault("HIGH_TURBIDITY", False)
    r.run(600)

    r.chapter()
    r.fault("DOSING_FAILURE")
    r.wait_for_alarm("AAL-AT301")
    r.run(180)
    r.acknowledge()
    r.run(120)
    r.fault("DOSING_FAILURE", False)
    r.run(900)

    r.chapter()
    r.fault("DEMAND_SURGE")
    r.wait_for_alarm("LAL-201", limit=7200)
    r.run(300)
    r.fault("DEMAND_SURGE", False)
    r.run(900)
    r.acknowledge()

    r.chapter()
    r.fault("LT101_FAIL")
    r.wait_for_alarm("SF-LT101")
    r.run(90)
    r.acknowledge("SF-LT101")
    r.run(210)
    r.fault("LT101_FAIL", False)
    r.run(600)

    r.chapter()
    r.run_until(lambda f: f["step"] == 0 and f["d"]["XV202_OPEN"] == 1, 3600,
                "the filter in service")
    r.fault("XV202_STUCK")
    r.operator(type="backwash")
    r.wait_for_alarm("YA-BW", limit=600)
    r.run(180)
    r.fault("XV202_STUCK", False)
    r.operator(type="reset")
    r.run(600)


def record():
    sim = PlantSimulator(seed=SEED)
    server = ServerThread(sim.store, host="127.0.0.1", port=0).start()
    client = ModbusClient("127.0.0.1", server.port, timeout=5)
    try:
        recorder = Recorder(sim, Scada(client))
        recorder.start()
        first_event = len(recorder.scada.events())
        script(recorder)
        events = recorder.scada.events()[max(0, first_event - 12):]
    finally:
        client.close()
        server.stop()
    result = {"meta": meta(live=False), "chapters": recorder.chapters, "keys": recorder.keys,
              "events": events, "frames": recorder.frames}
    return json.loads(json.dumps(result))


def main():
    recording = record()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(recording, separators=(",", ":")), encoding="utf-8")
    hours = (recording["frames"][-1]["t"] - recording["frames"][0]["t"]) / 3600
    print(f"{OUTPUT}: {len(recording['frames'])} frames, {hours:.1f} plant hours, "
          f"{OUTPUT.stat().st_size / 1000:.0f} kB")


if __name__ == "__main__":
    main()
