// Where frames come from: the running SCADA server, or a recording.
import { Replay } from "./replay.js";

const STALE_MS = 5000;

export class LiveSource {
  constructor(onUpdate, onStatus) {
    this.live = true;
    this.events = [];
    this.history = [];
    this.meta = null;
    this.onUpdate = onUpdate;
    this.onStatus = onStatus;
  }

  async start() {
    this.meta = await (await fetch("api/meta")).json();
    this.last = Date.now();
    this.connect();
    setInterval(() => { if (Date.now() - this.last > STALE_MS) this.onStatus(false); }, 1000);
  }

  connect() {
    const stream = new EventSource("api/stream");
    stream.onmessage = (message) => {
      this.last = Date.now();
      const data = JSON.parse(message.data);
      if (data.reset) { this.events = []; this.history = []; }
      this.events = this.events.concat(data.events).slice(-500);
      this.history = this.history.concat(data.history).slice(-2160);
      this.onStatus(true);
      this.onUpdate({ frame: data.frame, events: this.events, history: this.history });
    };
    stream.onerror = () => {
      this.onStatus(false);
      // The browser reconnects by itself after a dropped connection, but gives
      // up when the server refuses (all viewer places taken): try again.
      if (stream.readyState === EventSource.CLOSED) setTimeout(() => this.connect(), 3000);
    };
  }

  async post(path, body) {
    let response;
    try {
      response = await fetch(path, { method: "POST", body: JSON.stringify(body),
        headers: { "Content-Type": "application/json" } });
    } catch {
      throw new Error("The dashboard cannot reach the server.");
    }
    if (!response.ok) throw new Error((await response.json()).error);
  }

  command(request) { return this.post("api/command", request); }

  /** Acknowledge the alarms the operator was looking at. */
  acknowledge(shown) {
    const alarms = shown.map(({ id, occurrence }) => ({ id, occurrence }));
    return this.post("api/ack", { alarms });
  }
}

export class ReplaySource {
  constructor(onUpdate) {
    this.live = false;
    this.onUpdate = onUpdate;
    this.playing = true;
    this.speed = 60;               // plant seconds per real second
  }

  async start() {
    const response = await fetch("demo/recording.json");
    if (!response.ok) throw new Error("The recording could not be loaded.");
    const recording = await response.json();
    this.meta = recording.meta;
    this.chapters = recording.chapters;
    this.replay = new Replay(recording);
    this.emit();
    let before = performance.now();
    setInterval(() => {
      const now = performance.now();
      const elapsed = Math.min(1, (now - before) / 1000);
      before = now;
      if (this.playing && this.replay.advance(elapsed * this.speed)) this.emit();
      if (this.playing && this.replay.atEnd) { this.playing = false; this.emit(); }
    }, 100);
  }

  emit() { this.onUpdate(this.replay.view()); }

  play(on) {
    if (on && this.replay.atEnd) this.replay.seek(0);
    this.playing = on;
    this.emit();
  }

  seek(index) { this.replay.seek(index); this.emit(); }

  seekTime(time) { this.seek(this.replay.indexAt(time)); }

  async command() { throw new Error("This is a recording: plant controls are switched off."); }

  async acknowledge(shown) {
    for (const { id, occurrence } of shown) this.replay.acknowledge(id, occurrence);
    this.emit();
  }
}
