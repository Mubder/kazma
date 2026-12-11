/**
 * The turn header counts only the tools that are on screen.
 *
 * Live, 11 Dec 2026: the header read "5 tools" over 2 tool rows. Three of
 * the five were task_plan calls, drawn as the plan card and never as rows.
 * The header and the rows must read one rule
 * (KazmaTurnDocument.toolShown), so for every turn shape below the
 * header's count equals the tools the view places: rows in the flow plus
 * the tools folded under a plan step.
 *
 * Negative control: the old count (every tool part) disagrees on the live
 * shape, so this gate would have failed before the fix.
 *
 * Run: node tests/js/test_turn_header_counts_shown.js
 */
"use strict";

const path = require("path");

const ROOT = path.resolve(__dirname, "..", "..");
const MODS = path.join(ROOT, "kazma-ui", "kazma_ui", "static", "js", "modules");
global.window = global;
require(path.join(MODS, "turn_document.js"));
require(path.join(MODS, "turn_view.js"));
require(path.join(MODS, "turn_presentation.js"));

const TD = global.KazmaTurnDocument;
const TV = global.KazmaTurnView;
const TP = global.KazmaTurnPresentation;

let pass = 0;
function ok(name, cond, got) {
  if (cond) { pass++; console.log("OK   " + name); return; }
  console.log("FAIL " + name + (got === undefined ? "" : "  (got " + JSON.stringify(got) + ")"));
  process.exitCode = 1;
}

function tool(id, name, extra) {
  return Object.assign({ type: "tool", id: id, toolCallId: id, name: name, status: "done" }, extra || {});
}
const PLAN = { type: "plan", steps: [
  { id: "s1", n: 1, title: "Look", status: "done" },
  { id: "s2", n: 2, title: "Write", status: "running" },
] };
const TEXT = { type: "text", text: "The answer." };

/** Tools the view puts on screen for *doc* with host capabilities *has*. */
function shownByView(doc, has) {
  const plan = TV.slotPlan(doc, has, TD, null);
  const rows = plan.filter(function (e) { return e.kind === "tool"; }).length;
  const planEntry = plan.find(function (e) { return e.kind === "plan"; });
  if (!planEntry) return rows;
  const keys = {};
  (planEntry.part.steps || []).forEach(function (s) { keys[TD.planStepKey(s)] = 1; });
  const folded = (doc.parts || []).filter(function (p) {
    return p && p.type === "tool" && p.step && keys[String(p.step)] && String(p.name) !== "task_plan";
  }).length;
  return rows + folded;
}

const SHAPES = {
  "live 11 Dec: three plan calls, two tools": {
    parts: [tool("a", "task_plan"), tool("b", "web_search"), tool("c", "task_plan"),
            tool("d", "read_url"), tool("e", "task_plan"), PLAN, TEXT],
  },
  "no plan: a task_plan call stays a row": {
    parts: [tool("a", "task_plan"), tool("b", "web_search"), TEXT],
  },
  "plan with tools folded under steps": {
    parts: [PLAN, tool("a", "task_plan"), tool("b", "web_search", { step: "s1" }),
            tool("c", "read_url", { step: "s2" }), tool("d", "file_read"), TEXT],
  },
  "plain tools": { parts: [tool("a", "web_search"), tool("b", "read_url"), TEXT] },
  "nothing": { parts: [TEXT] },
};

const FULL = { header: true, plan: true, workbench: true, text: true, thinking: true };
Object.keys(SHAPES).forEach(function (name) {
  const doc = Object.assign({ turnId: "t1", status: "done" }, SHAPES[name]);
  const header = TP.header(doc, {});
  ok(name + ": header counts what the view shows", header.counts.tools === shownByView(doc, FULL),
     { header: header.counts.tools, shown: shownByView(doc, FULL) });
});

// A host that draws no plan card shows the task_plan rows: they count.
const noCardDoc = Object.assign({ turnId: "t2", status: "done" }, SHAPES["live 11 Dec: three plan calls, two tools"]);
const noCard = Object.assign({}, FULL, { plan: false });
ok("no plan card: plan calls are rows and are counted",
   TP.header(noCardDoc, { planShown: false }).counts.tools === shownByView(noCardDoc, noCard),
   TP.header(noCardDoc, { planShown: false }).counts.tools);

// The live number, said plainly.
const live = Object.assign({ turnId: "t3", status: "done" }, SHAPES["live 11 Dec: three plan calls, two tools"]);
ok("live shape reads 2 tools", TP.header(live, {}).counts.tools === 2, TP.header(live, {}).counts.tools);

// Negative control: counting every tool part (the old rule) disagrees.
const oldCount = live.parts.filter(function (p) { return p.type === "tool"; }).length;
ok("control: the old count differs from what is shown", oldCount !== shownByView(live, FULL), oldCount);

console.log(pass + " passed");
