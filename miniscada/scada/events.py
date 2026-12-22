"""Time-stamped record of what happened, kept in memory and optionally on disk."""

import json
import logging
from collections import deque
from pathlib import Path

log = logging.getLogger(__name__)


class EventLog:
    def __init__(self, capacity=500, path=None):
        self._events = deque(maxlen=capacity)
        self._next_id = 1
        self._path = Path(path) if path else None
        if self._path:
            self._path.parent.mkdir(parents=True, exist_ok=True)

    def add(self, time, kind, message, priority=0):
        """kind is "alarm", "operator", "equipment" or "system"."""
        event = {"id": self._next_id, "t": time, "kind": kind,
                 "priority": priority, "message": message}
        self._next_id += 1
        self._events.append(event)
        if self._path:
            try:
                with self._path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(event) + "\n")
            except OSError as error:       # a full disk must not stop control
                log.error("cannot write the event log: %s", error)
        return event

    def since(self, after=0):
        return [e for e in self._events if e["id"] > after]
