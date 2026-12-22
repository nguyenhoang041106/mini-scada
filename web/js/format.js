export function clock(seconds) {
  const s = Math.floor(seconds);
  const two = (n) => String(n).padStart(2, "0");
  return `${two(Math.floor(s / 3600) % 24)}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)}`;
}

export const ANALOG = {
  LT101: { label: "T-101 raw water level", unit: "%", digits: 1 },
  LT201: { label: "T-201 clear water level", unit: "%", digits: 1 },
  FT101: { label: "Intake flow", unit: "m³/h", digits: 1 },
  FT201: { label: "Filter flow", unit: "m³/h", digits: 1 },
  FT401: { label: "Distribution flow", unit: "m³/h", digits: 1 },
  PDT201: { label: "Filter pressure drop", unit: "kPa", digits: 1 },
  AT201: { label: "Turbidity", unit: "NTU", digits: 2 },
  AT301: { label: "Free chlorine", unit: "mg/L", digits: 2 },
  P301_SPEED: { label: "Dosing pump speed", unit: "%", digits: 0 },
};

/** A reading as text; "---" when the signal cannot be trusted. */
export function reading(frame, tag, withUnit = true) {
  const info = ANALOG[tag];
  if (!frame || frame.v[tag] === undefined || frame.d[`${tag}_BAD`]) return "---";
  const text = frame.v[tag].toFixed(info.digits);
  return withUnit ? `${text} ${info.unit}` : text;
}

export const DEVICES = {
  P101: { name: "P-101 intake pump", kind: "pump", inhibit: "P101_INHIBIT",
    needs: "XV-101 open, T-101 below 95 % and a healthy level signal." },
  P201A: { name: "P-201A filter feed pump", kind: "pump", inhibit: "P201_INHIBIT",
    needs: "XV-201 and XV-202 open, water in T-101, room in T-201, no backwash, P-201B stopped." },
  P201B: { name: "P-201B filter feed pump (standby)", kind: "pump", inhibit: "P201_INHIBIT",
    needs: "XV-201 and XV-202 open, water in T-101, room in T-201, no backwash, P-201A stopped." },
  P202: { name: "P-202 backwash pump", kind: "pump", inhibit: "P202_INHIBIT",
    needs: "XV-203 and XV-204 open, XV-201 and XV-202 closed, T-201 above 10 %." },
  P301: { name: "P-301 chlorine dosing pump", kind: "pump", inhibit: "P301_INHIBIT",
    needs: "water flowing through the filter (never dose into still water)." },
  P401: { name: "P-401 distribution pump", kind: "pump", inhibit: "P401_INHIBIT",
    needs: (frame) => `XV-401 open and T-201 above ${(frame.sp?.SUPPLY_TRIP ?? 15).toFixed(1)} %.` },
  XV101: { name: "XV-101 intake valve", kind: "valve" },
  XV201: { name: "XV-201 filter inlet valve", kind: "valve", needs: "both wash valves closed." },
  XV202: { name: "XV-202 filter outlet valve", kind: "valve", needs: "both wash valves closed." },
  XV203: { name: "XV-203 backwash inlet valve", kind: "valve", needs: "both filter valves closed." },
  XV204: { name: "XV-204 backwash drain valve", kind: "valve", needs: "both filter valves closed." },
  XV401: { name: "XV-401 outlet valve", kind: "valve" },
};

export function deviceState(frame, id) {
  const d = frame.d;
  if (!(`${id}_AUTO` in d)) return { cls: "unknown", text: "No data" };
  if (DEVICES[id].kind === "pump") {
    if (d[`${id}_FAULT`]) return { cls: "fault", text: "Fault" };
    return d[`${id}_RUN`] ? { cls: "on", text: "Running" } : { cls: "off", text: "Stopped" };
  }
  if (d[`${id}_FAULT`]) return { cls: "fault", text: "Fault" };
  if (d[`${id}_OPEN`]) return { cls: "on", text: "Open" };
  if (d[`${id}_CLOSED`]) return { cls: "off", text: "Closed" };
  return { cls: "moving", text: "Travelling" };
}

/** Which symbol on the diagram an alarm belongs to. */
export function alarmHome(alarm) {
  const tag = alarm.tag.split("_")[0];
  return { LT101: "T101", LT201: "T201", PDT201: "F201", BACKWASH: "F201" }[tag] || tag;
}

export function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children);
  return node;
}
