# Decisions

The build ran unattended, so each choice that would normally be asked about is
recorded here with its reason.

## Shape of the system

**Plant and SCADA are separate programs that talk only over Modbus TCP.**
`python -m miniscada` starts both in one process for convenience, but all plant
data crosses a real TCP socket. Either side can be replaced, or run on another
machine. They share one Python file, the register map, which plays the part of
the tag list a real project gets from the PLC documentation.

**Python standard library only at run time.** Nothing to install to run it, and
the Modbus code is all visible. pymodbus, mbpoll and Wireshark are used only to
check it.

**Plain JavaScript and SVG, no framework and no build step.** The same files are
served by the program and by any static host.

**Server-sent events for live data, ordinary POST requests for commands.** Data
flows one way most of the time, and the standard library can serve it, which is
not true of WebSocket. A browser reconnects a dropped event stream by itself but
gives up when the server refuses it, so the page also retries after a refusal.

## Modbus

**Eight function codes: 01, 02, 03, 04, 05, 06, 15, 16.** They cover all four
data tables. Anything else gets exception 01.

**The server answers any unit id and echoes it.** Over TCP it is one device
reached directly, not a gateway to a serial line.

**When all places are taken, the connection that has been silent longest is
closed.** Turning newcomers away would let forgotten connections lock the SCADA
out of its own plant.

**A bad header closes the connection.** With a wrong protocol id or length there
is no reliable way to find where the next frame starts.

**Port 5020, not 502.** Ports below 1024 need administrator rights on Linux.

**An out-of-range setpoint written over Modbus is clamped by the controller, not
refused.** The specification's exception 03 is about the structure of a request,
not about whether a value suits the application. The SCADA checks the range
before writing, so an operator gets a clear refusal.

## Plant and control

**Interlocks live in the controller and apply in manual too.** The dashboard can
only ask. Automatic mode decides what is requested; an interlock can still say no.

**Switching to manual keeps the present state** (bumpless transfer): the manual
command, and the dosing speed, are first set to what the device is doing.

**A refused command is forgotten; a paused one is kept.** If a fault or a
protective interlock stops a manual device, its command is cleared and logged,
so it cannot start by surprise when the cause goes away. A pump that was running
and is only waiting for the plant's own routine (filtration pausing, a backwash,
an automatic valve closing) starts again afterwards, and its faceplate says it
is waiting. Forgetting those too left the water without chlorine after the next
pause.

**The duty filter pump alternates after each backwash**, and changes over if the
duty pump trips.

**Water is reserved for backwashing.** A 16-hour test showed that peak demand
could drain the clear tank below the level a backwash needs; the filter then
stayed blocked for good. Distribution now stops at 18 % or higher, and a wash
starts at 15 % or higher; both levels rise for a longer wash time, so that a
wash that starts can finish.

**Only one filter pump may run.** The one already running keeps going. When both
are free to start, a manual command comes before the automatic choice, and
otherwise the duty pump is preferred.

**Filtration levels are held above the supply reserve.** A lower setpoint is
accepted, but the level in use is higher; the control screen shows both.

**Invented plant, plausible numbers.** Sizes and rates are chosen so that things
happen within minutes. It is not a design for a real works.

## SCADA and dashboard

**Alarm states follow ISA-18.2**: unacknowledged, acknowledged, returned to
normal but not yet acknowledged. Analog alarms have a deadband and a delay so
that noise does not chatter.

**A failed sensor freezes its process alarms** and raises a signal-failure alarm
instead, because its value can no longer be trusted.

**All times are plant time**, taken from the controller, so alarm delays and
logged times mean the same at any simulation speed. The SCADA still polls every
half second of real time, so at high speeds a very short event can fall between
two polls. A restarted controller clears the trend history.

**The screen never waits for the controller.** One lock takes turns on the
Modbus connection and another guards the SCADA's state, so a slow or silent
controller delays polls and commands but not the display or acknowledgements.

**An acknowledgement names the alarm as it was shown** (its id and which
occurrence). An alarm that changed in the meantime is not silently acknowledged,
and the banner ignores clicks for 0.6 s after it changes.

**Grey screens, colour for abnormal states** (the ISA-101 idea). Running and
stopped differ by fill, not by red and green. Alarm priority has a shape and a
number as well as a colour.

**One light theme.** Control-room screens are normally fixed, and one theme can
be checked properly.

**No login, so it listens on this machine only.** It refuses unknown host names
and cross-origin posts, so another web page cannot operate the plant through
your browser. It must not be exposed to a network as it stands.

## Demo

**The static demo replays a recording of the real program.** The alternative was
a second copy of the plant and alarm logic in JavaScript, which could drift from
the Python one. The price: the demo cannot be operated, only watched, scrubbed
and acknowledged.

**The recording is scripted and seeded**, so it can be made again, and a test
fails if the committed file no longer matches the code.
