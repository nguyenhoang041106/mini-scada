// The live connection, with a stand-in for the browser's EventSource.
import assert from "node:assert/strict";
import { test } from "node:test";

import { LiveSource } from "../../web/js/sources.js";

function install(t) {
  const streams = [];
  globalThis.EventSource = class {
    static CLOSED = 2;
    constructor() { this.readyState = 1; streams.push(this); }
    send(data) { this.onmessage({ data: JSON.stringify(data) }); }
  };
  globalThis.fetch = async () => ({ json: async () => ({}) });
  t.mock.timers.enable({ apis: ["setInterval", "setTimeout", "Date"] });
  return streams;
}

const update = (extra) => ({ frame: {}, events: [], history: [], ...extra });

test("a silent connection is reported as lost after five seconds", async (t) => {
  const streams = install(t);
  const states = [];
  await new LiveSource(() => {}, (ok) => states.push(ok)).start();
  streams[0].send(update());
  t.mock.timers.tick(4000);
  assert.deepEqual(states, [true]);
  t.mock.timers.tick(2000);
  assert.equal(states.at(-1), false);
});

test("a reset from the server throws away the old history and events", async (t) => {
  const streams = install(t);
  let view;
  await new LiveSource((latest) => { view = latest; }, () => {}).start();
  streams[0].send(update({ events: [{ id: 1 }], history: [{ t: 900 }] }));
  streams[0].send(update({ events: [{ id: 2 }], history: [{ t: 5 }], reset: true }));
  assert.deepEqual(view.history, [{ t: 5 }]);
  assert.deepEqual(view.events, [{ id: 2 }]);
});
