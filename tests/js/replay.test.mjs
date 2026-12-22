import test from "node:test";
import assert from "node:assert/strict";
import { decodeFrame, overlayAcks, Replay } from "../../web/js/replay.js";

const recording = {
  keys: { v: ["LT101", "AT301"], d: ["P101_RUN", "P101_AUTO"] },
  frames: [
    { t: 100, v: [50, 1.0], d: "11", sp: { SP_CL_SETPOINT: 1 }, step: 0, duty: 1, a: [] },
    { t: 110, v: [51, 0.4], d: "01", step: 0, duty: 1,
      a: [{ id: "AAL", state: "unacked", occurrence: 1, raised: 110 }] },
    { t: 120, v: [52, 0.9], d: "01", sp: { SP_CL_SETPOINT: 1.2 }, step: 2, duty: 2,
      a: [{ id: "AAL", state: "returned", occurrence: 1, raised: 110 }] },
    { t: 130, v: [53, 0.4], d: "01", step: 0, duty: 1,
      a: [{ id: "AAL", state: "unacked", occurrence: 2, raised: 130 }] },
  ],
  events: [
    { id: 1, t: 100, kind: "system", message: "a" },
    { id: 2, t: 110, kind: "alarm", message: "b" },
    { id: 3, t: 130, kind: "alarm", message: "c" },
  ],
};

test("a compact frame expands to the same shape as a live one", () => {
  const frame = decodeFrame(recording, 1);
  assert.deepEqual(frame.v, { LT101: 51, AT301: 0.4 });
  assert.deepEqual(frame.d, { P101_RUN: 0, P101_AUTO: 1 });
  assert.equal(frame.comms, true);
  assert.equal(frame.sp.SP_CL_SETPOINT, 1, "setpoints carry over until they change");
  assert.equal(decodeFrame(recording, 3).sp.SP_CL_SETPOINT, 1.2);
});

test("acknowledging follows the same state rules as the server", () => {
  const acks = new Map([["AAL#1", 110]]);
  const unacked = [{ id: "AAL", state: "unacked", occurrence: 1 }];
  assert.equal(overlayAcks(unacked, acks, 110)[0].state, "acked");
  const returned = [{ id: "AAL", state: "returned", occurrence: 1 }];
  assert.deepEqual(overlayAcks(returned, acks, 120), []);
  assert.equal(overlayAcks(unacked, acks, 105)[0].state, "unacked", "not before it happened");
  const again = [{ id: "AAL", state: "unacked", occurrence: 2 }];
  assert.equal(overlayAcks(again, acks, 130)[0].state, "unacked", "a new occurrence is new");
});

test("events and history never run ahead of the playback position", () => {
  const replay = new Replay(recording);
  replay.seek(1);
  const view = replay.view();
  assert.deepEqual(view.events.map((e) => e.id), [1, 2]);
  assert.deepEqual(view.history.map((h) => [h.t, h.LT101]), [[100, 50], [110, 51]]);
});

test("a viewer can acknowledge, and rewinding undoes what had not happened yet", () => {
  const replay = new Replay(recording);
  replay.seek(1);
  replay.acknowledge("AAL", 1);
  assert.equal(replay.view().frame.alarms[0].state, "acked");
  assert.match(replay.view().events.at(-1).message, /Acknowledged/);
  replay.seek(0);
  assert.equal(replay.view().events.length, 1);
  replay.seek(2);
  assert.deepEqual(replay.view().frame.alarms, [], "returned and acknowledged: gone");
});

test("stepping stops at the last frame and seeking is clamped", () => {
  const replay = new Replay(recording);
  replay.seek(99);
  assert.equal(replay.index, 3);
  assert.equal(replay.advance(1000), false);
  replay.seek(-5);
  assert.equal(replay.index, 0);
  assert.equal(replay.advance(25), true);
  assert.equal(replay.index, 2, "25 plant seconds later");
  replay.advance(5);
  assert.equal(replay.index, 3, "left-over time is kept");
});

test("acknowledging again after rewinding does not log it twice", () => {
  const replay = new Replay(recording);
  replay.seek(1);
  replay.acknowledge("AAL", 1);
  replay.seek(1);
  replay.seek(0);
  replay.seek(1);
  replay.acknowledge("AAL", 1);
  const logged = replay.view().events.filter((e) => /Acknowledged/.test(e.message));
  assert.equal(logged.length, 1);
});

test("acknowledging an occurrence that is not showing does nothing", () => {
  const replay = new Replay(recording);
  replay.seek(3);
  replay.acknowledge("AAL", 1);
  assert.equal(replay.view().frame.alarms[0].state, "unacked");
});
