"""Alarm behaviour, against the ISA-18.2 alarm state transitions."""

import pytest

from miniscada.scada import alarms as A


def definition(**changes):
    options = dict(id="LAH", tag="LT", kind="high", limit=90.0, deadband=2.0,
                   delay=0.0, priority=2, message="Level high")
    options.update(changes)
    return A.Definition(**options)


def drive(engine, state):
    """Put the single alarm of an engine into the named state."""
    steps = {A.NORMAL: [], A.UNACKED: [95], A.ACKED: [95, "ack"], A.RETURNED: [95, 50]}[state]
    for i, step in enumerate(steps):
        if step == "ack":
            engine.acknowledge("LAH", now=i)
        else:
            engine.update({"LT": step}, now=i)
    assert engine.state("LAH") == state


@pytest.mark.parametrize("start,event,end", [
    (A.NORMAL, "on", A.UNACKED),
    (A.NORMAL, "off", A.NORMAL),
    (A.NORMAL, "ack", A.NORMAL),
    (A.UNACKED, "ack", A.ACKED),
    (A.UNACKED, "off", A.RETURNED),       # returned to normal, still to be seen
    (A.UNACKED, "on", A.UNACKED),
    (A.ACKED, "off", A.NORMAL),
    (A.ACKED, "on", A.ACKED),
    (A.ACKED, "ack", A.ACKED),
    (A.RETURNED, "ack", A.NORMAL),
    (A.RETURNED, "on", A.UNACKED),
    (A.RETURNED, "off", A.RETURNED),
])
def test_state_table(start, event, end):
    engine = A.AlarmEngine([definition()])
    drive(engine, start)
    if event == "ack":
        engine.acknowledge("LAH", now=10)
    else:
        engine.update({"LT": 95 if event == "on" else 50}, now=10)
    assert engine.state("LAH") == end


def test_on_delay_ignores_short_excursions():
    engine = A.AlarmEngine([definition(delay=10)])
    for now, value in [(0, 95), (5, 95), (8, 50), (12, 95), (21, 95)]:
        assert engine.update({"LT": value}, now=now) == []
    assert [t.change for t in engine.update({"LT": 95}, now=22)] == ["raised"]


def test_deadband_stops_chattering():
    engine = A.AlarmEngine([definition()])
    changes = []
    for now, value in enumerate([91, 89.5, 90.5, 89, 91, 88.1, 87.9]):
        changes += [t.change for t in engine.update({"LT": value}, now=now)]
    assert changes == ["raised", "cleared"]      # cleared only below 90 - 2


def test_low_and_discrete_alarms():
    engine = A.AlarmEngine([
        definition(id="LAL", kind="low", limit=20.0, deadband=2.0),
        definition(id="TRIP", tag="FAULT", kind="on"),
        definition(id="STOP", tag="RUN", kind="off"),
    ])
    engine.update({"LT": 19, "FAULT": True, "RUN": False}, now=0)
    assert {engine.state(i) for i in ("LAL", "TRIP", "STOP")} == {A.UNACKED}
    engine.update({"LT": 21, "FAULT": False, "RUN": True}, now=1)
    assert engine.state("LAL") == A.UNACKED      # inside the deadband
    assert engine.state("TRIP") == engine.state("STOP") == A.RETURNED


def test_unknown_or_bad_values_hold_the_alarm_state():
    engine = A.AlarmEngine([definition()])
    engine.update({"LT": 95}, now=0)
    engine.update({"LT": 10}, now=1, bad={"LT"})
    engine.update({}, now=2)
    assert engine.state("LAH") == A.UNACKED


def test_listing_shows_only_alarms_that_need_attention():
    engine = A.AlarmEngine([definition(), definition(id="P1", priority=1, limit=80)])
    assert engine.active() == []
    engine.update({"LT": 85}, now=3)
    engine.update({"LT": 95}, now=4)
    rows = engine.active()
    assert [r["id"] for r in rows] == ["P1", "LAH"]          # priority first
    assert rows[1]["raised"] == 4 and rows[1]["value"] == 95 and rows[1]["occurrence"] == 1
    assert [t.id for t in engine.acknowledge_all(now=5)] == ["P1", "LAH"]
    engine.update({"LT": 50}, now=6)
    assert engine.active() == []
    engine.update({"LT": 95}, now=7)
    assert engine.active()[1]["occurrence"] == 2
