/**
 * mergeParts against the shared fixture (Python reads the same file:
 * tests/test_late_stretch_merge.py), and the live end of a turn. Live
 * 2026-12-16: the answer was drawn twice, and Stop left the turn "thinking".
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const sandbox = { console, globalThis: {} };
sandbox.globalThis = sandbox;
for (const name of ["turn_document.js", "turn_presentation.js"]) {
  vm.runInNewContext(fs.readFileSync(path.join(
    __dirname, "..", "..", "kazma-ui", "kazma_ui", "static", "js", "modules", name,
  ), "utf8"), sandbox);
}
const TD = sandbox.KazmaTurnDocument;
const TP = sandbox.KazmaTurnPresentation;

const fixture = JSON.parse(fs.readFileSync(path.join(
  __dirname, "..", "fixtures", "unified_turn", "merge", "late_stretch_merge.json",
), "utf8"));

let fail = 0;
function ok(name, cond, detail) {
  if (cond) { console.log("OK " + name); return; }
  fail += 1;
  console.log("FAIL " + name + "  " + String(detail || "").slice(0, 400));
}
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const texts = (parts) => parts.filter((p) => p.type === "text").map((p) => String(p.text).trim());

ok("fixture has cases", fixture.cases.length >= 5);
for (const c of fixture.cases) {
  let parts = [];
  for (const write of c.writes) parts = TD.mergeParts(parts, write);
  ok(c.name, same(texts(parts), c.texts) && same(parts.map((p) => p.type), c.order), JSON.stringify(parts));
}

// The live end: the stream after a tool starts with a blank line, and the
// terminal frame carries the same answer plus its file receipt.
let seq = 1;
let doc = TD.empty("t1");
const go = (ev) => { doc = TD.applyEvent(doc, Object.assign({ turn_id: "t1", seq: seq++ }, ev)); };
go({ type: "token", content: "Looking." });
go({ type: "tool_start", tool_call_id: "a", tool_name: "file_list" });
go({ type: "tool_call", tool_call_id: "a", tool_name: "file_list" });
go({ type: "token", content: "\n\nThe note is written." });
go({ type: "done", content: "The note is written.\n\nFiles written this turn: note.md." });
ok("the answer and its receipt are drawn once",
  same(texts(doc.parts), ["Looking.", "The note is written.\n\nFiles written this turn: note.md."]),
  JSON.stringify(doc.parts));

// Stop: asked, then answered by the server -- never claimed before it.
const phase = (d) => TP.header(d, {}).phase;
seq = 1;
doc = TD.empty("t2");
const at = (ev) => { doc = TD.applyEvent(doc, Object.assign({ turn_id: "t2" }, ev)); };
at({ type: "token", content: "Half an ans", seq: seq++ });
at({ type: "hitl", interrupt_id: "g1", tool: "file_write", state: "pending", seq: seq++ });
at({ type: "stop_requested" });
ok("asked to stop", phase(doc) === "stopping", phase(doc));
at({ type: "stopped" });
ok("the server says it took", phase(doc) === "cancelled" && doc.status === "done", phase(doc));
ok("none of its approvals is asking",
  doc.parts.every((p) => p.type !== "hitl" || p.state !== "pending"), JSON.stringify(doc.parts));
ok("what it had said stays", same(texts(doc.parts), ["Half an ans"]));

doc = TD.empty("t3");
doc = TD.applyEvent(doc, { type: "token", content: "Half", turn_id: "t3", seq: 1 });
doc = TD.applyEvent(doc, { type: "stop_requested", turn_id: "t3" });
doc = TD.applyEvent(doc, { type: "stop_refused", turn_id: "t3" });
ok("a refused stop leaves the turn as it was", phase(doc) === "working", phase(doc));

const row = { role: "assistant", turn_id: "t4", content: "Half", rev: 3, parts: [{ type: "text", text: "Half", stretch: 0 }] };
ok("a stored stopped turn reads stopped", phase(TD.fromMessage(Object.assign({ stopped: true }, row))) === "cancelled");
ok("control: without the mark it read completed", phase(TD.fromMessage(row)) === "completed");

process.exit(fail ? 1 : 0);
