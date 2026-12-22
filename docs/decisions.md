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
flows one way most of the time. A browser reconnects an event stream by itself,
and the standard library can serve it, which is not true of WebSocket.

## Modbus

**Eight function codes: 01, 02, 03, 04, 05, 06, 15, 16.** They cover all four
data tables. Anything else gets exception 01.

**The server answers any unit id and echoes it.** Over TCP it is one device
reached directly, not a gateway to a serial line.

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

**Switching to manual keeps the present state** (bumpless transfer), so nothing
starts or stops just because the mode changed.

**The duty filter pump alternates after each backwash**, and changes over if the
duty pump trips.

**Water is reserved for backwashing.** A 16-hour test showed that peak demand
could drain the clear tank below the level a backwash needs; the filter then
stayed blocked for good. Distribution now stops at 18 %, above the 15 % a
backwash needs to start, and the tank and demand curve were resized.

**Invented plant, plausible numbers.** Sizes and rates are chosen so that things
happen within minutes. It is not a design for a real works.

## SCADA and dashboard

**Alarm states follow ISA-18.2**: unacknowledged, acknowledged, returned to
normal but not yet acknowledged. Analog alarms have a deadband and a delay so
that noise does not chatter.

**A failed sensor freezes its process alarms** and raises a signal-failure alarm
instead, because its value can no longer be trusted.

**All times are plant time**, taken from the controller, so the program behaves
the same at any simulation speed.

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
