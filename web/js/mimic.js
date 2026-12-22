// The plant diagram. One set of parts, two arrangements: wide for desktops and
// tall for phones, so the labels stay readable on both.
import { DEVICES, alarmHome, deviceState, reading } from "./format.js";

const NS = "http://www.w3.org/2000/svg";

function svg(tag, attributes = {}, parent) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  if (parent) parent.append(node);
  return node;
}

function label(parent, x, y, text, cls = "", anchor = "middle") {
  const node = svg("text", { x, y, class: cls, "text-anchor": anchor }, parent);
  node.textContent = text;
  return node;
}

// Devices: [x, y, flow direction in degrees (0 = right), label offset x, label offset y]
const WIDE = {
  box: "0 0 1000 500",
  devices: {
    XV101: [80, 130, 0, 0, 34], P101: [150, 130, 0, 0, 38],
    P201A: [360, 130, 0, 0, -27], P201B: [360, 225, 0, 0, 38], XV201: [430, 130, 0, 0, -24],
    XV202: [610, 130, 0, 0, -24], P301: [665, 55, 90, -46, 4], XV401: [870, 265, 0, 0, -24],
    P401: [930, 265, 0, 0, 38], P202: [710, 390, 180, 0, 38], XV203: [610, 390, 180, 0, 34],
    XV204: [440, 390, 180, 0, 34],
  },
  tanks: { T101: [210, 75, 100, 170, "T-101 raw water"], T201: [715, 95, 110, 210, "T-201 clear water"] },
  filter: [480, 95, 90, 150],
  pipes: {
    intake: "M15 130 H210", feed: "M310 130 H480", standby: "M325 130 V225 H400 V130",
    filtered: "M570 130 H715", dose: "M665 55 V130", out: "M825 265 H985",
    washSupply: "M770 305 V390 H545 V245", drain: "M505 245 V390 H380 V450",
  },
  tags: { FT101: [150, 68], FT201: [430, 68], AT201: [628, 195], PDT201: [445, 298],
    AT301: [880, 130], FT401: [920, 195] },
  texts: [[15, 112, "River", "start"], [985, 247, "Town", "end"], [380, 468, "Drain", "middle"],
    [705, 26, "Chlorine", "start"]],
};

const TALL = {
  box: "0 0 400 1000",
  devices: {
    XV101: [200, 55, 90, 56, 5], P101: [200, 120, 90, 46, 5],
    P201A: [135, 340, 90, -48, 5], P201B: [265, 340, 90, 50, 5], XV201: [200, 400, 90, 46, 5],
    XV202: [200, 580, 90, -48, 5], P301: [315, 620, 180, 0, -28], XV401: [200, 815, 90, 46, 5],
    P401: [200, 885, 90, 46, 5], P202: [355, 725, 270, -52, 5], XV203: [355, 560, 270, -52, 5],
    XV204: [50, 480, 90, 2, -26],
  },
  tanks: { T101: [140, 165, 120, 125, "T-101 raw water"], T201: [135, 650, 130, 130, "T-201 clear water"] },
  filter: [150, 440, 100, 110],
  pipes: {
    intake: "M200 10 V165", feed: "M200 290 V308 H135 V372 H200 V440",
    standby: "M200 308 H265 V372 H200", filtered: "M200 550 V650", dose: "M315 620 H200",
    out: "M200 780 V950", washSupply: "M265 752 H355 V510 H250", drain: "M150 480 H50 V545",
  },
  tags: { FT101: [75, 120], FT201: [75, 400], AT201: [75, 618], PDT201: [320, 420],
    AT301: [65, 715], FT401: [95, 885] },
  texts: [[214, 18, "River", "start"], [200, 972, "Town", "middle"], [50, 565, "Drain", "middle"],
    [338, 650, "Chlorine", "middle"]],
};

const FLOWING = {
  intake: (f) => f.v.FT101 > 1,
  feed: (f) => f.v.FT201 > 1,
  standby: (f) => f.v.FT201 > 1 && f.d.P201B_RUN,
  filtered: (f) => f.v.FT201 > 1,
  dose: (f) => f.d.P301_RUN && f.v.P301_SPEED > 0,
  out: (f) => f.v.FT401 > 1,
  washSupply: (f) => f.d.P202_RUN && f.d.XV203_OPEN,
  drain: (f) => f.d.P202_RUN && f.d.XV204_OPEN,
};

export class Mimic {
  constructor(root, onSelect) {
    this.root = root;
    this.onSelect = onSelect;
    this.layout = null;
    this.frame = null;
    const host = root.parentElement;
    new ResizeObserver(() => this.build(host.clientWidth)).observe(host);
    this.build(host.clientWidth);
  }

  build(width) {
    const layout = width > 0 && width < 640 ? TALL : WIDE;
    if (layout === this.layout) return;
    this.layout = layout;
    const root = this.root;
    root.replaceChildren();
    root.setAttribute("viewBox", layout.box);
    root.style.maxWidth = layout === TALL ? "460px" : "none";
    root.style.margin = "0 auto";

    this.pipes = {};
    for (const [name, d] of Object.entries(layout.pipes)) {
      this.pipes[name] = svg("path", { d, class: "pipe" }, root);
    }
    for (const [x, y, text, anchor] of layout.texts) label(root, x, y, text, "small", anchor);

    this.tanks = {};
    for (const [id, [x, y, w, h, name]] of Object.entries(layout.tanks)) {
      const group = svg("g", {}, root);
      svg("rect", { x, y, width: w, height: h, class: "vessel" }, group);
      const water = svg("rect", { x: x + 2, width: w - 4, class: "water", y: y + h - 2, height: 0 }, group);
      label(group, x + w / 2, y + 20, name.split(" ")[0], "name");
      label(group, x + w / 2, y + 36, name.slice(name.indexOf(" ") + 1), "small");
      const value = label(group, x + w / 2, y + h / 2 + 18, "---", "value");
      this.tanks[id] = { water, value, y, h, mark: [x + w, y] };
    }

    const [fx, fy, fw, fh] = layout.filter;
    svg("rect", { x: fx, y: fy, width: fw, height: fh, class: "vessel" }, root);
    svg("rect", { x: fx + 2, y: fy + fh * 0.4, width: fw - 4, height: fh * 0.4, class: "media" }, root);
    label(root, fx + fw / 2, fy + 20, "F-201", "name");
    label(root, fx + fw / 2, fy + 36, "sand filter", "small");
    this.washText = label(root, fx + fw / 2, fy + fh - 10, "", "value");
    this.filterMark = [fx + fw, fy];

    this.tags = {};
    for (const [tag, [x, y]] of Object.entries(layout.tags)) {
      const group = svg("g", { class: "tagbox" }, root);
      svg("rect", { x: x - 48, y: y - 20, width: 96, height: 40, rx: 4 }, group);
      label(group, x, y - 5, tag, "small");
      this.tags[tag] = { value: label(group, x, y + 13, "---", "value"), mark: [x + 48, y - 20] };
    }

    this.devices = {};
    for (const [id, [x, y, angle, dx, dy]] of Object.entries(layout.devices)) {
      const group = svg("g", { class: "device", tabindex: 0, role: "button", "data-device": id }, root);
      svg("rect", { x: x - 24, y: y - 22, width: 48, height: 44, rx: 6, class: "hit" }, group);
      const symbol = svg("g", { transform: `translate(${x} ${y}) rotate(${angle})` }, group);
      if (DEVICES[id].kind === "pump") {
        svg("circle", { r: 17, class: "shape" }, symbol);
        svg("path", { d: "M-6 -10 L12 0 L-6 10 Z", class: "mark" }, symbol);
      } else {
        svg("path", { d: "M-15 -11 L15 11 V-11 L-15 11 Z", class: "shape" }, symbol);
      }
      label(group, x + dx, y + dy, id.replace(/^([A-Z]+)/, "$1-"), "name");
      group.setAttribute("class", "device unknown");
      group.setAttribute("aria-label", `${DEVICES[id].name}: no data`);
      const manual = svg("g", { class: "manual" }, group);
      manual.style.display = "none";
      svg("rect", { x: x + 11, y: y + 6, width: 16, height: 15, rx: 2 }, manual);
      label(manual, x + 19, y + 18, "M");
      const open = () => this.onSelect(id);
      group.addEventListener("click", open);
      group.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") { event.preventDefault(); open(); }
      });
      this.devices[id] = { group, manual, mark: [x + 14, y - 16] };
    }
    this.marks = svg("g", {}, root);
    if (this.frame) this.update(this.frame);
  }

  update(frame) {
    this.frame = frame;
    if (!frame.v || frame.v.LT101 === undefined) return;
    for (const [name, path] of Object.entries(this.pipes)) {
      path.classList.toggle("flowing", Boolean(FLOWING[name](frame)));
    }
    for (const [id, tank] of Object.entries(this.tanks)) {
      const tag = id === "T101" ? "LT101" : "LT201";
      const height = Math.max(0, (tank.h - 4) * Math.min(100, frame.v[tag]) / 100);
      tank.water.setAttribute("y", tank.y + tank.h - 2 - height);
      tank.water.setAttribute("height", height);
      tank.value.textContent = reading(frame, tag);
    }
    for (const [tag, item] of Object.entries(this.tags)) item.value.textContent = reading(frame, tag);
    this.washText.textContent = frame.step ? "BACKWASH" : "";
    for (const [id, device] of Object.entries(this.devices)) {
      const state = deviceState(frame, id);
      const auto = Boolean(frame.d[`${id}_AUTO`]);
      device.group.setAttribute("class", `device ${state.cls}`);
      device.group.setAttribute("aria-label",
        `${DEVICES[id].name}: ${state.text}, ${auto ? "automatic" : "manual"}`);
      device.manual.style.display = auto ? "none" : "";
    }
    this.drawAlarms(frame.alarms);
  }

  drawAlarms(alarms) {
    this.marks.replaceChildren();
    const seen = new Set();
    for (const alarm of alarms) {          // already sorted: highest priority first
      const home = alarmHome(alarm);
      if (seen.has(home) || alarm.state === "returned") continue;
      const target = this.devices[home] || this.tanks[home] || this.tags[home]
        || (home === "F201" ? { mark: this.filterMark } : null);
      if (!target) continue;
      seen.add(home);
      const [x, y] = target.mark;
      const group = svg("g", { class: `alarm-mark ${alarm.state}` }, this.marks);
      const shape = { 1: `M${x - 10} ${y - 10}h20v20h-20z`,
        2: `M${x} ${y - 12}L${x + 12} ${y + 10}H${x - 12}Z`,
        3: `M${x} ${y - 12}L${x + 12} ${y}L${x} ${y + 12}L${x - 12} ${y}Z` }[alarm.priority];
      svg("path", { d: shape, class: `p${alarm.priority}` }, group);
      label(group, x, y + (alarm.priority === 2 ? 7 : 4), String(alarm.priority), `t${alarm.priority}`);
    }
  }
}
