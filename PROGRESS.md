# Progress

| Milestone | State |
|---|---|
| M1 Modbus TCP frames, server, client | done |
| M2 Water plant simulation and control logic | done |
| M3 SCADA server (polling, alarms, events, history, HTTP) | done |
| M4 Operator dashboard | done |
| M5 Recorded demo mode | done |
| M6 Docs, browser checks, independent review | done |
| M7 Improvements | done |

## M1
- Own PDU codec, MBAP framing, asyncio server, blocking client.
- Function codes 01, 02, 03, 04, 05, 06, 15, 16 and exception responses.
- Checked against the specification's worked examples, pymodbus (both
  directions and a 1500-request reply-by-reply comparison), mbpoll and the
  Wireshark dissector.

## M2
- Process model: two tanks, six pumps, six valves, sand filter, chlorine.
- Control logic: hysteresis, interlocks, duty/standby, backwash sequence,
  flow-paced chlorine dosing. Register map and a Modbus server process.
- Checked against analytical results (tank filling, chlorine mixing and decay,
  pump/filter operating point) and a water balance over 200 000 random steps.
- Found by the 16-hour scenario test and fixed: peak demand could drain the
  clear tank below the level a backwash needs, so the filter never recovered.

## M3
- Polls the plant over Modbus only; alarms with acknowledgement (ISA-18.2
  states), event log (also written to a JSON lines file), trend history.
- HTTP server with a live event stream, host and origin checks, size limits.

## M4
- Diagram (wide and tall layouts), trends, alarms, events, control screen,
  device faceplates.
- Browser tests in Google Chrome at desktop and phone widths.
- Found by looking at it and by the tests, then fixed: a blocked inline style,
  an instrument box over the filter, device names without hyphens, and a tab
  pushed off a phone screen when the alarm badge showed.

## M5
- `python -m tools.record_demo` records 2.9 plant hours with six incidents
  and one setpoint change from the real program (same plant, Modbus server and client, SCADA core).
- The demo is `web/` served as plain files; a test re-records the run and
  compares it with the committed file.
- GitHub Actions (2026-12-23): the test workflow passed on Ubuntu with Python
  3.12 (252 passed, 2 skipped because mbpoll and tshark are not installed there;
  9 JavaScript tests passed). The workflow that publishes `web/` needs GitHub
  Pages set to "GitHub Actions" in the repository settings.

## M6
- Documentation, generated register map, screenshots at both widths.
- A separate reviewer that had not seen the work being built looked for faults.
  Fixed, each with a test: two filter pumps in manual cycling each other; trends
  frozen after a controller restart; long washes aborting; idle Modbus
  connections locking out the SCADA; manual transfer and refused commands not
  behaving as described; a stuck valve raising no alarm; acknowledgement races;
  missing request timeout and cross-site stream check; a turned-away viewer never
  retrying; values shown before any had been read.
- The alarm list now has 29 alarms.

## M7
- The web page no longer stalls when the controller stops answering.
- Line endings pinned and test files read with an explicit encoding, with
  Windows in mind. Nothing has been run on Windows.
- A second review of the fixes found nine more faults, all fixed with tests: a
  manual dosing command erased by a routine pause, and the manual dose set to
  0 % by switching a stopped pump to manual (both caused by the first round of
  fixes); low raw-tank setpoints shutting filtration out for good; keyboard
  focus moving to another alarm; filtration levels silently overridden; a wrong
  interlock text; a slow controller shown as a lost server; an evicted Modbus
  client never closed; and the 5 % setpoint rule refusing exactly 5 %.

## Known limits
- With the backwash trigger near its 30 kPa minimum, muddy water or high demand
  causes a wash every few minutes and interrupts supply.
- Browsers allow about six connections to one server, so more than about six tabs
  on one machine will stall.
- Only one of the level and quality sensors, LT-101, can be made to fail in the
  simulator.
