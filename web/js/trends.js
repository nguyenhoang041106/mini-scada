// Line charts drawn as SVG. One unit per chart, never two scales on one plot.
import { ANALOG, clock, el } from "./format.js";

const NS = "http://www.w3.org/2000/svg";
const HEIGHT = 190;
const MARGIN = { left: 38, right: 10, top: 10, bottom: 20 };

const CHARTS = [
  { title: "Tank levels", unit: "%", max: 100,
    series: [["LT101", "T-101 raw"], ["LT201", "T-201 clear"]], limits: ["LALL-201"] },
  { title: "Flows", unit: "m³/h",
    series: [["FT101", "intake"], ["FT201", "filter"], ["FT401", "distribution"]], limits: [] },
  { title: "Free chlorine", unit: "mg/L", series: [["AT301", "residual"]],
    limits: ["AAL-AT301", "AAH-AT301"] },
  { title: "Filtered water turbidity", unit: "NTU", series: [["AT201", "turbidity"]],
    limits: ["AAH-AT201"] },
  { title: "Filter pressure drop", unit: "kPa", series: [["PDT201", "F-201"]],
    limits: ["PDAH-201"] },
];

function svg(tag, attributes = {}, parent) {
  const node = document.createElementNS(NS, tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  if (parent) parent.append(node);
  return node;
}

function text(parent, x, y, content, anchor = "middle") {
  svg("text", { x, y, "text-anchor": anchor }, parent).textContent = content;
}

/** A round step so that the axis has about four intervals. */
export function niceStep(span) {
  const rough = span / 4;
  const power = 10 ** Math.floor(Math.log10(rough));
  return [1, 2, 2.5, 5, 10].map((m) => m * power).find((step) => step >= rough * 0.999);
}

export class Trends {
  constructor(container) {
    this.container = container;
    this.range = 3600;
    this.data = null;
    this.cards = CHARTS.map((chart) => this.card(chart));
    new ResizeObserver(() => this.draw()).observe(container);
  }

  card(chart) {
    const legend = el("div", { class: "legend" });
    if (chart.series.length > 1) {
      chart.series.forEach(([, name], i) => legend.append(el("span", {},
        el("i"), name)));
      legend.querySelectorAll("i").forEach((node, i) => {
        node.style.background = `var(--series-${i + 1})`;
      });
    }
    const plot = svg("svg", { height: HEIGHT, role: "img", "aria-label": `${chart.title} trend` });
    const readout = el("p", { class: "readout" });
    const table = el("table");
    const details = el("details", {}, el("summary", { text: "Show values as a table" }), table);
    details.addEventListener("toggle", () => this.draw());
    this.container.append(el("article", { class: "panel chart" },
      el("h3", {}, `${chart.title} `, el("small", { text: chart.unit })),
      legend, plot, readout, details));
    const card = { chart, plot, readout, table, details, hover: null };
    const move = (event) => {
      card.hover = event.clientX - plot.getBoundingClientRect().left;
      this.drawCard(card);
    };
    plot.addEventListener("pointermove", move);
    plot.addEventListener("pointerdown", move);
    plot.addEventListener("pointerleave", () => { card.hover = null; this.drawCard(card); });
    return card;
  }

  setRange(seconds) { this.range = seconds; this.draw(); }

  update(history, meta) {
    this.data = { history, meta };
    this.draw();
  }

  draw() {
    if (!this.data || this.container.clientWidth === 0) return;
    this.cards.forEach((card) => this.drawCard(card));
  }

  drawCard(card) {
    const { chart, plot, readout } = card;
    const { history, meta } = this.data;
    const width = plot.clientWidth || plot.parentElement.clientWidth - 24;
    plot.replaceChildren();
    if (!history.length || width < 80) return;
    const end = history.at(-1).t;
    // until there is enough history, fit the axis to what exists (at least 5 min)
    const span = Math.min(this.range, Math.max(300, end - history[0].t));
    const start = end - span;
    const rows = history.filter((row) => row.t >= start);

    const limits = chart.limits.map((id) => meta.alarms[id]).filter(Boolean);
    const values = rows.flatMap((row) => chart.series.map(([tag]) => row[tag]));
    const highest = Math.max(...values, ...limits.map((limit) => limit.limit));
    const step = niceStep(chart.max ?? Math.max(highest * 1.05, 1));
    const top = chart.max ?? Math.ceil(Math.max(highest * 1.05, 1) / step) * step;

    const x = (t) => MARGIN.left + (t - start) / span * (width - MARGIN.left - MARGIN.right);
    const y = (v) => HEIGHT - MARGIN.bottom - v / top * (HEIGHT - MARGIN.top - MARGIN.bottom);

    for (let v = 0; v <= top + step / 1000; v += step) {
      svg("line", { x1: MARGIN.left, x2: width - MARGIN.right, y1: y(v), y2: y(v), class: "grid" }, plot);
      text(plot, MARGIN.left - 5, y(v) + 4, String(Math.round(v * 100) / 100), "end");
    }
    const ticks = width < 420 ? 2 : 4;
    for (let i = 0; i <= ticks; i += 1) {
      const t = start + span * i / ticks;
      if (t < 0) continue;
      const anchor = i === 0 ? "start" : i === ticks ? "end" : "middle";
      text(plot, x(t), HEIGHT - 5, clock(t).slice(0, 5), anchor);
    }
    for (const limit of limits) {
      svg("line", { x1: MARGIN.left, x2: width - MARGIN.right, y1: y(limit.limit), y2: y(limit.limit),
        class: "limit" }, plot);
      text(plot, width - MARGIN.right, y(limit.limit) - 3,
        `${limit.kind === "low" ? "low" : "high"} alarm ${limit.limit}`, "end");
    }
    chart.series.forEach(([tag], i) => {
      const points = rows.map((row) => `${x(row.t).toFixed(1)},${y(row[tag]).toFixed(1)}`).join(" ");
      const line = svg("polyline", { points, class: "series" }, plot);
      line.style.stroke = `var(--series-${i + 1})`;
    });

    let shown = rows.at(-1);
    if (card.hover !== null) {
      const time = start + (card.hover - MARGIN.left) / (width - MARGIN.left - MARGIN.right) * span;
      shown = rows.reduce((best, row) => Math.abs(row.t - time) < Math.abs(best.t - time) ? row : best);
      svg("line", { x1: x(shown.t), x2: x(shown.t), y1: MARGIN.top, y2: HEIGHT - MARGIN.bottom, class: "cross" }, plot);
      chart.series.forEach(([tag], i) => {
        const dot = svg("circle", { cx: x(shown.t), cy: y(shown[tag]), r: 4, stroke: "#f7f8f9", "stroke-width": 2 }, plot);
        dot.style.fill = `var(--series-${i + 1})`;
      });
    }
    readout.textContent = `${card.hover === null ? "Latest" : "At"} ${clock(shown.t)}  ·  ` +
      chart.series.map(([tag, name]) => `${name} ${shown[tag].toFixed(ANALOG[tag].digits)} ${chart.unit}`).join("  ·  ");

    if (card.details.open) {
      const every = Math.max(1, Math.floor(rows.length / 20));
      const picked = rows.filter((_, i) => (rows.length - 1 - i) % every === 0).reverse();
      card.table.replaceChildren(
        el("tr", {}, el("th", { text: "Time" }), ...chart.series.map(([, name]) => el("th", { text: name }))),
        ...picked.map((row) => el("tr", {}, el("td", { text: clock(row.t) }),
          ...chart.series.map(([tag]) => el("td", { text: row[tag].toFixed(ANALOG[tag].digits) })))));
    }
  }
}
