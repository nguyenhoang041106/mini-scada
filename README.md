# Mini SCADA: a water treatment plant

A Modbus TCP server that simulates a small water treatment plant, and an
operator dashboard with a live diagram, trends, alarms with acknowledgement and
an event log. The Modbus frames are implemented here, without a Modbus library.

**[Try the recorded demo](https://nguyenhoang041106.github.io/mini-scada/)**: it replays a
run of the real program in the browser. Plant controls are switched off; alarms
can be acknowledged.

![Overview screen](docs/screenshots/overview-desktop.png)

## Run it

Needs Python 3.11 or newer and nothing else.

```
python -m miniscada
```

Open http://127.0.0.1:8000/. The plant runs ten times faster than real time
(`--speed 1` to `--speed 60`). Under **Control** you can change setpoints and
inject faults; select a pump or valve on the diagram to operate it.

While it runs, any Modbus TCP tool can talk to the plant on 127.0.0.1:5020.
See the [register map](docs/register-map.md).

To run the two halves separately:

```
python -m miniscada.plant
python -m miniscada.scada --plc 127.0.0.1:5020
```

## Recorded demo

The `web/` folder is a static site that replays a recorded run, with no program
behind it:

```
python -m http.server --directory web 8001
```

The workflow in `.github/workflows/pages.yml` publishes it to GitHub Pages.

## Test it

```
pip install pytest "pymodbus>=3.10" pyserial playwright
python -m pytest
node --test tests/js/*.test.mjs
```

The comparisons with mbpoll and Wireshark are skipped if `mbpoll` or `tshark`
is not installed, and the browser tests if Google Chrome is not.

## Layout

| Path | What it is |
|---|---|
| `miniscada/modbus/` | frames, server, client |
| `miniscada/plant/` | process model, control logic, register map |
| `miniscada/scada/` | polling, alarms, event log, web server |
| `web/` | dashboard and recorded demo |
| `tools/` | demo recorder, document generators |
| `docs/` | [how it works](docs/how-it-works.md), [decisions](docs/decisions.md) |

## Limits

A teaching project, not for controlling real equipment. No login, no
encryption; it listens on the local machine only.
