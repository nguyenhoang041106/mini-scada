# Progress

| Milestone | State |
|---|---|
| M1 Modbus TCP frames, server, client | done, 58 tests pass |
| M2 Water plant simulation and control logic | not started |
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
