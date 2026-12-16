"use strict";
// A turn's end reaches the socket as `done` and again as `turn_complete`. The
// second one ended the NEXT turn when a message was sent between the two: it
// ran on with no Stop, and pressing the button did nothing (2026-12-16).
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../../kazma-ui/kazma_ui/static/js/stores/agentStore.js"), "utf8");

function page(code = source) {
  let store;
  const ended = [];
  let gate = false;
  const chat = { hasLiveGate: () => gate, pauseForApproval() {}, endTurn: () => ended.push(1), ingestGateViews() {} };
  const Alpine = { store(name, value) { if (value) store = value; return store; } };
  vm.runInNewContext(code, {
    Alpine, window: { Alpine, KazmaChat: chat, location: { protocol: "http:", host: "localhost" } },
    document: { addEventListener() {} }, console: { log() {}, warn() {}, error() {}, debug() {} },
    setTimeout, clearTimeout,
  });
  store._chat = () => chat;
  store._applyTurnEvent = () => {};
  store._startLivenessTicker = () => {};
  const frame = (type, turn) => store.handleSocketMessage({ type, turn_id: turn, data: { turn_id: turn, content: "x" } });
  return { frame, ended, setGate: (v) => { gate = v; } };
}

const p = page();
p.frame("done", "t1");
assert.equal(p.ended.length, 1, "the turn ends");
p.frame("turn_complete", "t1");
assert.equal(p.ended.length, 1, "its second terminal frame ends nothing more");
p.frame("done", "t2");
p.frame("turn_complete", "t2");
assert.equal(p.ended.length, 2, "the next turn ends by its own frame");

// A turn that waits for an approval has not ended: its real end still counts.
p.setGate(true);
p.frame("done", "t3");
assert.equal(p.ended.length, 2);
p.setGate(false);
p.frame("turn_complete", "t3");
assert.equal(p.ended.length, 3, "the end after the approval");

// A frame that names no turn ends the running one, as before.
p.frame("done", "");
p.frame("done", "");
assert.equal(p.ended.length, 5);

// Control: the store as it was ended the next turn.
const old = page(source.replace("if (id && this._endedTurns.indexOf(id) !== -1) return;", ""));
old.frame("done", "t1");
old.frame("turn_complete", "t1");
assert.equal(old.ended.length, 2);
console.log("OK a turn ends once");
