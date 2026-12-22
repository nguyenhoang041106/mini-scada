# How it works

## In one paragraph

A program pretends to be a small water treatment plant and its controller. It
offers its data over Modbus TCP, a common industrial protocol. A second part,
the SCADA, asks for that data twice a second, decides which alarms are active,
writes down what happens, and shows it all in a web page where an operator can
start and stop equipment.

```
 simulated plant + controller          SCADA                    browser
 (physics.py, plc.py)                  (scada/)                 (web/)
          |          Modbus TCP          |    HTTP: event stream    |
   register table  <------------------>  poll, alarms, log  ----->  screens
                                         <----------------------  commands
```

## The water's journey

1. Pump P-101 lifts river water into the raw water tank T-101.
2. Pump P-201A (or its standby P-201B) pushes it through the sand filter F-201.
3. Pump P-301 adds chlorine to the filtered water.
4. The clear water tank T-201 stores it.
5. Pump P-401 sends it to the town, which uses more in the morning and evening.

The filter slowly clogs, and the pressure drop across it rises. At 50 kPa the
controller **backwashes** it: stop filtering, close the filter valves, open the
wash valves, pump clean water backwards through the sand, then put it back.

## Modbus in plain words

The controller keeps four numbered lists:

| List | Size of an item | Can the SCADA write it? |
|---|---|---|
| Coils | one bit | yes |
| Discrete inputs | one bit | no |
| Input registers | 16 bits | no |
| Holding registers | 16 bits | yes |

A request says "give me 14 input registers starting at 0" or "set coil 30".
On TCP each message starts with a 7-byte header:

| Bytes | Field | Meaning |
|---|---|---|
| 2 | transaction id | copied into the reply, so the two can be matched |
| 2 | protocol id | always 0 |
| 2 | length | how many bytes follow |
| 1 | unit id | which device, when a gateway serves several |

Then comes the function code (one byte) and its data. Example, reading two
holding registers starting at address 0:

```
00 01  00 00  00 06  01  03  00 00  00 02
tid    proto  len    unit fc  start  count
```

If a request cannot be done, the reply is the function code plus 0x80 and one
byte of reason: 01 unknown function, 02 address out of range, 03 bad value or
quantity.

Registers hold whole numbers from 0 to 65535, so decimals are scaled: a tank
level of 67.53 % travels as 6753. The full list is in
[register-map.md](register-map.md).

The code: `modbus/pdu.py` (requests and replies), `modbus/mbap.py` (the header
and cutting a TCP byte stream into frames), `modbus/server.py`,
`modbus/client.py`.

## The controller

`plant/plc.py` runs like a PLC: again and again it reads the inputs, decides,
and writes the outputs.

- **Hysteresis**: intake starts below 60 % and stops above 85 %, so the pump
  does not switch on and off around a single level.
- **Interlocks**: conditions that must hold before something may run. A pump
  needs its valve open and water to pump. These apply in manual mode too. A
  manual pump that is only waiting for the plant (no flow to dose, a backwash
  running) carries on afterwards; one stopped by a fault stays stopped.
- **Faults**: a pump that trips, or a valve that does not arrive within 15
  seconds, raises an alarm.
- **Sequence**: the backwash is a list of steps. Each waits for proof (the valve
  reports closed) and gives up after 20 seconds, or after 5 if the wash pump
  never starts.
- **Dosing**: chlorine is added in proportion to the flow, then trimmed by a PI
  controller that watches the measured residual.

## The SCADA

`scada/core.py` polls all four lists, compares them with the previous poll to
log what changed, and feeds the alarm engine.

An alarm has four states:

```
normal -> unacknowledged -> acknowledged -> normal (when the cause goes)
              |
              +-> returned (cause gone, nobody saw it) -> normal when acknowledged
```

## The recorded demo

`tools/record_demo.py` runs the same plant, Modbus server and SCADA, but drives
the clock itself and follows a script of incidents. It saves one snapshot every
5 plant seconds. The web page replays that file and needs no program behind it.

## How it was checked

- Modbus: the specification's examples; pymodbus in both directions, including
  1500 requests answered identically byte for byte; mbpoll; Wireshark's
  dissector.
- Plant: answers that can be worked out by hand, such as how fast a tank fills
  and how chlorine mixes, and water balance over 200 000 random steps.
- Dashboard: tests that drive Google Chrome at desktop and phone widths.

## Likely interview questions

**What is SCADA, and how does it differ from a PLC?**
The PLC controls the process and must work even with no screen attached. SCADA
supervises: it collects data, shows it, alarms, records and passes on operator
commands. Run the two programs separately and stop the SCADA: the controller
carries on.

**Why is there a length field in Modbus TCP but not a checksum?**
TCP is a byte stream with no message boundaries, so the length says where a
frame ends. TCP has its own checksum, which catches most corrupted data. Modbus RTU, on serial lines,
has a CRC and uses silent gaps to separate frames; this project does not
implement RTU.

**What happens if two reads arrive in one packet, or one is split in two?**
The decoder keeps a buffer and takes a frame out only when the header says it is
complete. There are tests for both.

**What is the difference between exception 02 and 03?**
02: the address range does not exist. 03: the request itself is wrong, for
example asking for 126 registers when the limit is 125.

**Why can the operator not start a pump against its interlock?**
Because the interlock is in the controller, not in the screen. A screen can be
wrong or bypassed; the controller has the final say.

**What is bumpless transfer?**
On changing from automatic to manual the manual command is first set to the
present state (for the dosing pump, its speed too), so nothing jumps.

**Why do alarms need a deadband and a delay?**
A noisy value near the limit would raise and clear many times a second. The
deadband asks it to go back further before clearing; the delay ignores spikes.

**What would you change to use this on a real plant?**
Modbus has no authentication or encryption, so the network would need
segmentation or a secure gateway. The SCADA needs user accounts, a proper
historian, redundancy and alarms that survive a restart. Safety functions would
belong in separate certified hardware.

**What was the hardest bug?**
Peak demand drained the clear tank below the level needed to backwash, so the
clogged filter could never be washed and the plant never recovered. A long
scenario test found it; reserving water for the backwash fixed it.

**What did a review find that your tests had missed?**
Cases where two things happen together: both filter pumps asked for by hand
switched each other on and off, the trends froze after the controller
restarted, and idle connections could lock the SCADA out. Each now has a test.

**How do you know your Modbus is correct?**
It agrees with implementations written by other people, and a deliberate bug
(reversing the bit order) made several tests fail.
