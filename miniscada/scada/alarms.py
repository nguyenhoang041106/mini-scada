"""Alarm evaluation and acknowledgement, following the ISA-18.2 state model.

    NORMAL --condition--> UNACKED --ack--> ACKED --clears--> NORMAL
                             |                               ^
                             +--clears--> RETURNED ----ack---+
    (RETURNED goes back to UNACKED if the condition comes back.)
"""

from typing import NamedTuple

NORMAL = "normal"
UNACKED = "unacked"        # condition present, nobody has seen it
ACKED = "acked"            # condition present, operator knows
RETURNED = "returned"      # condition gone before anybody acknowledged it


class Definition(NamedTuple):
    id: str
    tag: str
    kind: str              # "high", "low" (analog) or "on", "off" (discrete)
    limit: float
    deadband: float        # analog only: how far back before it clears
    delay: float           # seconds the condition must last before alarming
    priority: int          # 1 high, 2 medium, 3 low
    message: str


class Transition(NamedTuple):
    id: str
    change: str            # "raised", "cleared" or "acked"
    time: float
    definition: Definition


class _Alarm:
    def __init__(self, definition):
        self.definition = definition
        self.state = NORMAL
        self.pending_since = None
        self.raised = None
        self.cleared = None
        self.acked = None
        self.value = None
        self.occurrence = 0

    def condition(self, value):
        d = self.definition
        active = self.state in (UNACKED, ACKED)
        if d.kind == "high":
            return value > (d.limit - d.deadband if active else d.limit)
        if d.kind == "low":
            return value < (d.limit + d.deadband if active else d.limit)
        if d.kind == "on":
            return bool(value)
        if d.kind == "off":
            return not value
        raise ValueError(f"unknown alarm kind {d.kind}")


class AlarmEngine:
    def __init__(self, definitions):
        self._alarms = {d.id: _Alarm(d) for d in definitions}
        if len(self._alarms) != len(definitions):
            raise ValueError("alarm ids must be unique")

    def state(self, alarm_id):
        return self._alarms[alarm_id].state

    def occurrence(self, alarm_id):
        """How many times this alarm has been raised."""
        return self._alarms[alarm_id].occurrence

    def restart(self, now):
        """The controller's clock went back: forget times that are now ahead."""
        for alarm in self._alarms.values():
            alarm.pending_since = None
            for name in ("raised", "cleared", "acked"):
                if getattr(alarm, name) is not None:
                    setattr(alarm, name, min(getattr(alarm, name), now))

    def update(self, values, now, bad=frozenset()):
        """Evaluate every alarm whose tag has a trustworthy value."""
        transitions = []
        for alarm in self._alarms.values():
            d = alarm.definition
            if d.tag not in values or d.tag in bad:
                alarm.pending_since = None
                continue
            value = values[d.tag]
            active = alarm.state in (UNACKED, ACKED)
            if alarm.condition(value):
                if active:
                    continue
                if alarm.pending_since is None:
                    alarm.pending_since = now
                if now - alarm.pending_since >= d.delay:
                    alarm.state = UNACKED
                    alarm.raised, alarm.cleared, alarm.acked = now, None, None
                    alarm.value = value
                    alarm.occurrence += 1
                    transitions.append(Transition(d.id, "raised", now, d))
            else:
                alarm.pending_since = None
                if active:
                    alarm.state = RETURNED if alarm.state == UNACKED else NORMAL
                    alarm.cleared = now
                    transitions.append(Transition(d.id, "cleared", now, d))
        return transitions

    def acknowledge(self, alarm_id, now):
        alarm = self._alarms[alarm_id]
        if alarm.state == UNACKED:
            alarm.state = ACKED
        elif alarm.state == RETURNED:
            alarm.state = NORMAL
        else:
            return []
        alarm.acked = now
        return [Transition(alarm_id, "acked", now, alarm.definition)]

    def acknowledge_all(self, now):
        transitions = []
        for row in self.active():
            transitions += self.acknowledge(row["id"], now)
        return transitions

    def active(self):
        """Alarms that still need attention, most important and newest first."""
        rows = [a for a in self._alarms.values() if a.state != NORMAL]
        rows.sort(key=lambda a: (a.definition.priority, -a.raised))
        return [{"id": a.definition.id, "tag": a.definition.tag, "state": a.state,
                 "priority": a.definition.priority, "message": a.definition.message,
                 "raised": a.raised, "cleared": a.cleared, "value": a.value,
                 "occurrence": a.occurrence} for a in rows]
