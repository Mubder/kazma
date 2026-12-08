/**
 * The model's thinking text in the TurnDocument and the TurnView
 * (agent.show_thinking, kazma_core/agent/show_thinking.py).
 *
 * - mergeThinkingPart against the shared fixture (Python reads the same
 *   file: tests/test_thinking_part.py).
 * - A `thinking` frame appends to its stretch's part, never to the answer;
 *   the same frame from the second mouth (same seq) is a no-op.
 * - TurnView plans the `thinking` region right above the answer, only when
 *   the document holds thinking text and the host shows it.
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const MODULES = path.join(__dirname, "..", "..", "kazma-ui", "kazma_ui", "static", "js", "modules");
const sandbox = { console, globalThis: {} };
sandbox.globalThis = sandbox;
vm.runInNewContext(fs.readFileSync(path.join(MODULES, "turn_document.js"), "utf8"), sandbox);
vm.runInNewContext(fs.readFileSync(path.join(MODULES, "turn_view.js"), "utf8"), sandbox);
const TD = sandbox.KazmaTurnDocument;
const TV = sandbox.KazmaTurnView;

const fixture = JSON.parse(fs.readFileSync(path.join(
  __dirname, "..", "fixtures", "unified_turn", "merge", "thinking_merge.json",
), "utf8"));

let fail = 0;
function ok(name, cond, detail) {
  if (cond) { console.log("OK " + name); return; }
  fail += 1;
  console.log("FAIL " + name + "  " + String(detail || "").slice(0, 240));
}

ok("fixture has cases", fixture.cases.length >= 6);
for (const c of fixture.cases) {
  const got = TD.mergeThinkingPart(
    { type: "thinking", segment: "s1", text: c.old },
    { type: "thinking", segment: "s1", text: c.new },
  );
  ok(c.name, got.text === c.expect && got.segment === "s1" && got.type === "thinking", JSON.stringify(got));
}

// ── frames ──────────────────────────────────────────────────────────────
let doc = TD.empty("t1");
doc = TD.applyEvent(doc, { type: "thinking", content: "The user ", segment: "s1", seq: 1 });
doc = TD.applyEvent(doc, { type: "thinking", content: "asks when.", segment: "s1", seq: 2 });
doc = TD.applyEvent(doc, { type: "token", content: "Thursday.", seq: 3 });
const again = TD.applyEvent(doc, { type: "thinking", content: "asks when.", segment: "s1", seq: 2 });
ok("frames append to the stretch's part", TD.thinkingOf(doc.parts) === "The user asks when.", TD.thinkingOf(doc.parts));
ok("the answer is only the tokens", TD.textOf(doc.parts) === "Thursday." && doc.stream === "Thursday.", doc.stream);
ok("the second mouth's copy is a no-op", again === doc);
ok("no activity row", TD.activityOf(doc.parts).length === 0);
doc = TD.applyEvent(doc, { type: "thinking", content: "Now the reply.", segment: "s2", seq: 4 });
ok("a second stretch is its own part",
  doc.parts.filter((p) => p.type === "thinking").length === 2
  && TD.thinkingOf(doc.parts) === "The user asks when.\n\nNow the reply.", TD.thinkingOf(doc.parts));
// A reload's stored part (a shorter checkpoint) never cuts what the page holds.
const merged = TD.mergeParts(doc.parts, [{ type: "thinking", segment: "s1", text: "The user" }]);
ok("a shorter checkpoint never cuts it", TD.thinkingOf(merged) === "The user asks when.\n\nNow the reply.");
ok("an empty frame changes nothing",
  TD.applyEvent(doc, { type: "thinking", content: "", segment: "s1", seq: 9 }).parts.length === doc.parts.length);

// ── the region ──────────────────────────────────────────────────────────
const shown = { header: true, workbench: true, text: true, thinking: true };
const plan = TV.slotPlan(doc, shown, TD).map((e) => e.key);
ok("thinking sits where it happened, the answer in its own slot",
  plan.join(",") === "header,thinking:s1,text,thinking:s2", plan);
const off = TV.slotPlan(doc, { header: true, workbench: true, text: true, thinking: false }, TD).map((e) => e.key);
ok("negative control: the host shows none, no region",
  off.every(function (k) { return k.indexOf("thinking") !== 0; }), off);
const none = TD.applyEvent(TD.empty("t2"), { type: "token", content: "Hi.", seq: 1 });
const nonePlan = TV.slotPlan(none, shown, TD).map((e) => e.key);
ok("a model that sent no thinking has no region", nonePlan.indexOf("thinking") === -1, nonePlan);

process.exit(fail ? 1 : 0);
