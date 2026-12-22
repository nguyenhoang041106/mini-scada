# Progress

| Milestone | State |
|---|---|
| M1 Modbus TCP frames, server, client | done |
| M2 Water plant simulation and control logic | done |
| M3 SCADA server (polling, alarms, events, history, HTTP) | not started |
| M4 Operator dashboard | not started |
| M5 Recorded demo mode | not started |
| M6 Docs, browser checks, independent review | not started |
| M7 Improvements | not started |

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
