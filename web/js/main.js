import { clock, el } from "./format.js";
import { Mimic } from "./mimic.js";
import { LiveSource, ReplaySource } from "./sources.js";
import { Trends } from "./trends.js";
import { Faceplate, buildControl, chip, renderAlarms, renderControl, renderEvents,
  renderReadings } from "./views.js";

const $ = (id) => document.getElementById(id);
const SCREENS = ["overview", "trends", "alarms", "events", "control"];

let source = null;
let view = null;
let filter = "all";
let screen = "overview";
let toastTimer = null;

function toast(message) {
  $("toast").textContent = message;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $("toast").textContent = ""; }, 4000);
}

const send = (request) => source.command(request).catch((error) => toast(error.message));
const acknowledge = (shown) => source.acknowledge(shown).catch((error) => toast(error.message));

// The banner changes by itself. A click that lands just after it changed was
// aimed at the alarm that was there before, so it is ignored.
const BANNER_SETTLE_MS = 600;
let banner = { key: "", since: 0, alarm: null };

const faceplate = new Faceplate($("faceplate"), send);
const mimic = new Mimic($("mimic"), (device) => {
  if (view) faceplate.open(device, view.frame, source.live);
});
const trends = new Trends($("charts"));

function render() {
  if (!view) return;
  const { frame, events, history } = view;
  const everRead = Object.keys(frame.d).length > 0;
  $("clock").textContent = everRead ? clock(frame.t) : "--:--:--";
  if (source.live) {
    const good = source.connected !== false && frame.comms;
    $("comms").textContent = source.connected === false ? "Server connection lost: values are old"
      : frame.comms ? "Controller connected"
        : everRead ? "Controller not responding: values are old" : "Controller not responding";
    $("comms").className = good ? "comms" : "comms bad";
    document.body.classList.toggle("stale", !good);
  }

  const open = frame.alarms.length;
  const unacked = frame.alarms.filter((a) => a.state !== "acked");
  $("alarm-count").hidden = !open;
  $("alarm-count").textContent = open;
  const top = unacked[0];
  $("banner").hidden = !top;
  const key = top ? `${top.id}#${top.occurrence}` : "";
  if (key !== banner.key) banner = { key, since: performance.now(), alarm: top };
  if (top) {
    $("banner").className = `banner p${top.priority}`;
    $("banner-mark").replaceChildren(chip(top));
    $("banner-text").textContent = `${clock(top.raised)}  ${top.message}` +
      (unacked.length > 1 ? `  (+${unacked.length - 1} more)` : "");
  }

  mimic.update(frame);
  faceplate.update(frame, source.live);
  if (screen === "overview") {
    renderAlarms($("overview-alarms"), frame.alarms, acknowledge, 6);
    renderReadings($("readings"), frame);
  } else if (screen === "trends") {
    trends.update(history, source.meta);
  } else if (screen === "alarms") {
    renderAlarms($("alarm-table"), frame.alarms, acknowledge);
    $("ack-all").disabled = !unacked.length;
  } else if (screen === "events") {
    renderEvents($("event-list"), events, filter);
  } else {
    renderControl(frame, source.live);
  }
  if (!source.live) {
    $("scrub").value = source.replay.index;
    $("play").textContent = source.playing ? "Pause" : "Play";
  }
}

function show() {
  const wanted = location.hash.slice(1);
  screen = SCREENS.includes(wanted) ? wanted : "overview";
  for (const name of SCREENS) $(name).hidden = name !== screen;
  for (const link of document.querySelectorAll(".tabs a")) {
    if (link.getAttribute("href") === `#${screen}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  render();
}

function pressOnly(buttons, chosen) {
  for (const button of buttons) button.setAttribute("aria-pressed", String(button === chosen));
}

function wire() {
  addEventListener("hashchange", () => { show(); scrollTo(0, 0); });
  $("ack-all").addEventListener("click",
    () => acknowledge(view.frame.alarms.filter((a) => a.state !== "acked")));
  $("banner-ack").addEventListener("click", () => {
    if (banner.alarm && performance.now() - banner.since >= BANNER_SETTLE_MS) {
      acknowledge([banner.alarm]);
    }
  });
  $("backwash").addEventListener("click", () => send({ type: "backwash" }));
  $("reset-faults").addEventListener("click", () => send({ type: "reset" }));
  const ranges = document.querySelectorAll("[data-range]");
  ranges.forEach((button) => button.addEventListener("click", () => {
    pressOnly(ranges, button);
    trends.setRange(Number(button.dataset.range));
  }));
  const filters = document.querySelectorAll("[data-filter]");
  filters.forEach((button) => button.addEventListener("click", () => {
    pressOnly(filters, button);
    filter = button.dataset.filter;
    render();
  }));
}

function wireReplay() {
  $("replay").hidden = false;
  $("scrub").max = source.replay.length - 1;
  $("chapter").append(...source.chapters.map((c) => el("option", { value: c.t, text: `${clock(c.t).slice(0, 5)} ${c.label}` })));
  $("play").addEventListener("click", () => source.play(!source.playing));
  $("speed").addEventListener("change", () => { source.speed = Number($("speed").value); });
  $("scrub").addEventListener("input", () => source.seek(Number($("scrub").value)));
  $("chapter").addEventListener("change", () => {
    if ($("chapter").value) source.seekTime(Number($("chapter").value));
    $("chapter").value = "";
  });
}

async function start() {
  let live = false;
  if (!new URLSearchParams(location.search).has("demo")) {
    try {
      live = (await (await fetch("mode.json")).json()).live === true;
    } catch { /* opened without a server: fall back to the recording */ }
  }
  const update = (next) => { view = next; render(); };
  source = live
    ? new LiveSource(update, (ok) => {
      if (source.connected !== ok) { source.connected = ok; render(); }
      if (!ok && !view) {
        $("comms").textContent = "Server unavailable or too many viewers: retrying";
        $("comms").className = "comms bad";
      }
    })
    : new ReplaySource(update);
  $("mode-badge").textContent = live ? "Live" : "Recorded demo";
  if (!live) $("comms").textContent = "";
  try {
    await source.start();
  } catch (error) {
    $("comms").textContent = error.message;
    $("comms").className = "comms bad";
    return;
  }
  buildControl(source.meta, send);
  if (!live) {
    wireReplay();
    $("control-note").hidden = false;
    $("control-note").textContent = "This is a recording, so these controls are switched off. Run the program locally to operate the plant.";
  }
  wire();
  show();
}

start();
