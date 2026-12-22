// Alarm lists, event log, control screen and the device faceplate.
import { ANALOG, DEVICES, clock, deviceState, el, reading } from "./format.js";

const STATE_TEXT = {
  unacked: "active, not acknowledged",
  acked: "active, acknowledged",
  returned: "cleared, not acknowledged",
};

/** Rebuild a list only when what it shows has changed, so buttons stay put. */
function once(node, signature, build) {
  if (node.dataset.signature === signature) return;
  node.dataset.signature = signature;
  build();
}

export function chip(alarm) {
  return el("span", { class: `mark-chip p${alarm.priority} ${alarm.state}`,
    title: `priority ${alarm.priority}`, text: alarm.priority });
}

export function renderAlarms(list, alarms, acknowledge, limit) {
  once(list, JSON.stringify(alarms.map((a) => [a.id, a.state, a.occurrence])), () => {
    // Rebuilding the list must not move a keyboard user onto another alarm's
    // button: follow the same alarm, or leave the buttons altogether.
    const held = list.contains(document.activeElement) ? document.activeElement.dataset.key : null;
    queueMicrotask(() => {
      if (!held) return;
      const same = [...list.querySelectorAll("button")].find((b) => b.dataset.key === held);
      if (same) same.focus();
      else { list.tabIndex = -1; list.focus(); }
    });
    if (!alarms.length) {
      list.replaceChildren(el("li", { class: "empty", text: "No alarms." }));
      return;
    }
    const rows = alarms.slice(0, limit).map((alarm) => el("li", { class: alarm.state },
      chip(alarm),
      el("span", { class: "what" },
        el("span", { class: "title", text: alarm.message }),
        el("span", { class: "meta", text: `${clock(alarm.raised)} · ${alarm.id} · ${STATE_TEXT[alarm.state]}` })),
      alarm.state === "acked" ? ""
        : el("button", { type: "button", "data-key": `${alarm.id}#${alarm.occurrence}`,
          onclick: () => acknowledge([alarm]), text: "Ack",
          "aria-label": `Acknowledge ${alarm.message}` })));
    if (alarms.length > rows.length) {
      rows.push(el("li", {}, el("a", { href: "#alarms", text: `${alarms.length - rows.length} more…` })));
    }
    list.replaceChildren(...rows);
  });
}

const READINGS = ["FT101", "FT201", "FT401", "PDT201", "AT201", "AT301", "P301_SPEED"];

export function renderReadings(list, frame) {
  if (!list.children.length) {
    for (const tag of READINGS) list.append(el("dt", { text: ANALOG[tag].label }), el("dd"));
  }
  READINGS.forEach((tag, i) => { list.children[2 * i + 1].textContent = reading(frame, tag); });
}

export function renderEvents(list, events, filter) {
  const shown = events.filter((e) => filter === "all" || e.kind === filter).slice(-200);
  once(list, `${filter}:${shown.length}:${shown.at(-1)?.id}:${shown[0]?.id}`, () => {
    list.replaceChildren(...shown.reverse().map((event) => el("li",
      { class: `${event.kind} p${event.priority || 0}` },
      el("time", { text: clock(event.t) }),
      el("span", { class: "kind", text: event.kind }),
      el("span", { class: "text", text: event.message }))));
    if (!shown.length) list.append(el("li", {}, el("span"), el("span"), el("span", { text: "Nothing yet." })));
  });
}

const FAULT_NAMES = {
  P201A_TRIP: "P-201A trips",
  XV202_STUCK: "XV-202 sticks",
  LT101_FAIL: "LT-101 fails",
  HIGH_TURBIDITY: "Muddy river",
  DOSING_FAILURE: "Dosing stops",
  DEMAND_SURGE: "Demand surge",
  P401_TRIP: "P-401 trips",
};

export function buildControl(meta, send) {
  const holder = document.getElementById("setpoints");
  holder.replaceChildren(...Object.entries(meta.setpoints).map(([name, info]) => {
    const id = `in-${name}`;
    const input = el("input", { type: "number", id, name, min: info.min, max: info.max, step: "any" });
    return el("form", { class: "setpoint", onsubmit: (event) => {
      event.preventDefault();
      if (input.value === "" || !input.reportValidity()) return;
      send({ type: "setpoint", name, value: Number(input.value) });
      delete input.dataset.edited;
      input.blur();
    } },
    el("label", { for: id }, `${info.title} (${info.unit})`,
      el("small", { text: `${info.note}, ${info.min} to ${info.max}` })),
    input, el("button", { type: "submit", text: "Set" }),
    el("small", { class: "in-use", id: `in-use-${name}`, hidden: true }));
  }));
  holder.querySelectorAll("input").forEach((input) =>
    input.addEventListener("input", () => { input.dataset.edited = "1"; }));

  document.getElementById("faults").replaceChildren(...meta.faults.map((name) =>
    el("button", { type: "button", "data-fault": name, "aria-pressed": "false", text: FAULT_NAMES[name] || name,
      onclick: (event) => send({ type: "fault", name,
        active: event.currentTarget.getAttribute("aria-pressed") !== "true" }) })));
}

const STEP_TEXT = ["Filter in service or idle.", "Backwash: stopping filter pumps",
  "Backwash: closing filter valves", "Backwash: opening wash valves", "Backwash: washing",
  "Backwash: stopping wash pump", "Backwash: closing wash valves"];

export function renderControl(frame, enabled) {
  for (const input of document.querySelectorAll("#setpoints input")) {
    const value = frame.sp?.[input.name];
    if (value !== undefined && !input.dataset.edited && document.activeElement !== input) {
      input.value = value;
    }
  }
  // The controller may hold filtration levels above what was set.
  for (const name of ["LT201_START", "LT201_STOP"]) {
    const set = frame.sp?.[`SP_${name}`];
    const used = frame.sp?.[`USE_${name}`];
    const note = document.getElementById(`in-use-SP_${name}`);
    note.hidden = used === undefined || Math.abs(used - set) < 0.05;
    if (!note.hidden) note.textContent = `In use now: ${used.toFixed(1)} % (raised to keep water for a backwash).`;
  }
  for (const button of document.querySelectorAll("#faults button")) {
    button.setAttribute("aria-pressed", frame.d[`SIM_${button.dataset.fault}`] ? "true" : "false");
  }
  document.getElementById("backwash-state").textContent =
    frame.d.BACKWASH_FAULT ? "Backwash sequence aborted. Reset faults to continue." : STEP_TEXT[frame.step] || "";
  for (const node of document.querySelectorAll("#control button, #control input")) node.disabled = !enabled;
}

export class Faceplate {
  constructor(dialog, send) {
    this.dialog = dialog;
    this.send = send;
    this.device = null;
    dialog.addEventListener("close", () => { this.device = null; });
    dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
  }

  open(device, frame, enabled) {
    this.device = device;
    delete this.dialog.dataset.signature;
    this.update(frame, enabled);
    this.dialog.showModal();
  }

  update(frame, enabled) {
    const id = this.device;
    if (!id || !frame?.d) return;
    const info = DEVICES[id];
    const state = deviceState(frame, id);
    const known = `${id}_AUTO` in frame.d;
    const auto = Boolean(frame.d[`${id}_AUTO`]);
    enabled = enabled && known;
    const blocked = info.inhibit && frame.d[info.inhibit];
    const alarms = frame.alarms.filter((a) => a.tag.startsWith(`${id}_`));
    const needs = typeof info.needs === "function" ? info.needs(frame) : info.needs;
    const waiting = known && !auto && info.kind === "pump" && Boolean(
      frame.d[`${id}_CMD`] && !frame.d[`${id}_OUT`] && !frame.d[`${id}_PERMIT`]);
    once(this.dialog, JSON.stringify([id, state.text, auto, blocked, enabled, needs, waiting,
      alarms.map((a) => a.state)]), () => {
      const focused = document.activeElement?.dataset?.key;
      const button = (key, label, pressed, disabled, request) => el("button",
        { type: "button", "data-key": key, "aria-pressed": pressed === null ? null : String(pressed),
          disabled: disabled || !enabled, onclick: () => this.send(request), text: label });
      const valve = info.kind === "valve";
      this.dialog.replaceChildren(
        el("header", {}, el("h3", { id: "faceplate-title", text: info.name }),
          el("button", { type: "button", "data-key": "close", onclick: () => this.dialog.close(), text: "Close" })),
        el("p", { class: "state",
          text: known ? `${state.text} · ${auto ? "Automatic" : "Manual"}` : state.text }),
        el("div", { class: "row", role: "group", "aria-label": "Mode" },
          button("auto", "Auto", known ? auto : null, false, { type: "mode", device: id, auto: true }),
          button("manual", "Manual", known ? !auto : null, false, { type: "mode", device: id, auto: false })),
        el("div", { class: "row", role: "group", "aria-label": "Command" },
          button("on", valve ? "Open" : "Start", null, auto, { type: "command", device: id, on: true }),
          button("off", valve ? "Close" : "Stop", null, auto, { type: "command", device: id, on: false })),
        ...(waiting ? [el("p", { class: "note",
          text: "Waiting: it will start again by itself when the plant is ready. Press Stop to cancel." })] : []),
        ...(blocked ? [el("p", { class: "note", text: `Blocked by an interlock. It needs ${needs}` })]
          : needs ? [el("p", { class: "hint", text: `Interlock: needs ${needs}` })] : []),
        ...alarms.map((a) => el("p", {}, chip(a), ` ${a.message} (${STATE_TEXT[a.state]})`)),
        ...(enabled || !known ? []
          : [el("p", { class: "hint", text: "Controls are off in the recorded demo." })]));
      if (focused) this.dialog.querySelector(`[data-key="${focused}"]:not(:disabled)`)?.focus();
    });
  }
}
