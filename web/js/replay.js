// Playback of a recorded run. No DOM here, so it can be tested with node.

const NORMAL_GONE = "returned";

/** Expand one compact frame into the shape the live server sends. */
export function decodeFrame(recording, index) {
  const raw = recording.frames[index];
  const v = {};
  recording.keys.v.forEach((name, i) => { v[name] = raw.v[i]; });
  const d = {};
  recording.keys.d.forEach((name, i) => { d[name] = raw.d[i] === "1" ? 1 : 0; });
  let sp = raw.sp;
  for (let i = index - 1; !sp && i >= 0; i -= 1) sp = recording.frames[i].sp;
  return { t: raw.t, comms: true, v, d, sp, step: raw.step, duty: raw.duty, alarms: raw.a };
}

/**
 * Apply acknowledgements made in this browser on top of the recorded alarms,
 * with the same rules as the server: unacked -> acked, returned -> gone.
 */
export function overlayAcks(alarms, acks, now) {
  const result = [];
  for (const alarm of alarms) {
    const at = acks.get(`${alarm.id}#${alarm.occurrence}`);
    if (at === undefined || at > now) result.push(alarm);
    else if (alarm.state !== NORMAL_GONE) {
      result.push({ ...alarm, state: alarm.state === "unacked" ? "acked" : alarm.state });
    }
  }
  return result;
}

export class Replay {
  constructor(recording) {
    this.recording = recording;
    this.index = 0;
    this.carry = 0;                  // plant seconds not yet used by advance()
    this.acks = new Map();           // "id#occurrence" -> plant time
    this.localEvents = [];
  }

  get length() { return this.recording.frames.length; }

  get atEnd() { return this.index >= this.length - 1; }

  seek(index) {
    this.index = Math.min(this.length - 1, Math.max(0, Math.round(index)));
    this.carry = 0;
  }

  /** Index of the first frame at or after a plant time. */
  indexAt(time) {
    const i = this.recording.frames.findIndex((frame) => frame.t >= time);
    return i < 0 ? this.length - 1 : i;
  }

  /** Move forward by some plant seconds. Returns true if the frame changed. */
  advance(seconds) {
    const start = this.index;
    this.carry += seconds;
    const frames = this.recording.frames;
    while (!this.atEnd && frames[this.index + 1].t - frames[this.index].t <= this.carry) {
      this.carry -= frames[this.index + 1].t - frames[this.index].t;
      this.index += 1;
    }
    if (this.atEnd) this.carry = 0;
    return this.index !== start;
  }

  /** Acknowledge one alarm as it was shown, or every alarm when no id is given. */
  acknowledge(id, occurrence) {
    const now = this.recording.frames[this.index].t;
    for (const alarm of this.view().frame.alarms) {
      if (id && alarm.id !== id) continue;
      if (occurrence !== undefined && alarm.occurrence !== occurrence) continue;
      if (alarm.state !== "unacked" && alarm.state !== NORMAL_GONE) continue;
      const key = `${alarm.id}#${alarm.occurrence}`;
      this.acks.set(key, now);
      // after rewinding, the earlier entry for this alarm is replaced
      this.localEvents = this.localEvents.filter((event) => event.id !== `local-${key}`);
      this.localEvents.push({
        id: `local-${key}`, t: now, kind: "operator",
        priority: alarm.priority, message: `Acknowledged (in this browser): ${alarm.message}`,
      });
    }
  }

  view() {
    const frame = decodeFrame(this.recording, this.index);
    frame.alarms = overlayAcks(frame.alarms, this.acks, frame.t);
    const events = this.recording.events
      .concat(this.localEvents)
      .filter((event) => event.t <= frame.t)
      .sort((a, b) => a.t - b.t);
    const history = [];
    for (let i = 0; i <= this.index; i += 1) {
      const raw = this.recording.frames[i];
      const row = { t: raw.t };
      this.recording.keys.v.forEach((name, k) => { row[name] = raw.v[k]; });
      history.push(row);
    }
    return { frame, events, history };
  }
}
