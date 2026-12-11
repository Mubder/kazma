/**
 * Each tool records the plan step that was running when it started (the
 * owner's long-task steps, option B, 10 Dec), and the plan outline folds it
 * there: the running step open, a finished one folded with its tool count,
 * thin tool rows. Runs the REAL projector and card from
 * modules/turn_document.js. Mirrors tests/test_tool_plan_step.py.
 *
 * Run: node tests/js/test_tool_plan_step.js
 */
"use strict";

const path = require("path");
const ROOT = path.join(__dirname, "..", "..");
global.window = global;
require(path.join(ROOT, "kazma-ui", "kazma_ui", "static", "js", "modules", "turn_document.js"));
const TD = global.KazmaTurnDocument;

let fail = 0;
function ok(name, cond, detail) {
  if (cond) { console.log("OK " + name); return; }
  fail += 1;
  console.log("FAIL " + name + "  " + String(detail === undefined ? "" : detail).slice(0, 600));
}

let doc = TD.empty("t1");
doc = TD.applyEvent(doc, { type: "tool_call", tool_name: "web_search", tool_call_id: "c0", inputs: "{}" });
doc = TD.applyEvent(doc, { type: "task_plan", steps: [
  { n: 1, id: "s1", title: "Read", status: "done" },
  { n: 2, id: "s2", title: "Write", status: "running" },
  { n: 3, id: "s3", title: "Check", status: "pending" },
] });
doc = TD.applyEvent(doc, { type: "tool_call", tool_name: "file_write", tool_call_id: "c1", inputs: "{\"path\": \"a.txt\"}" });
doc = TD.applyEvent(doc, { type: "tool_result", tool_name: "file_write", tool_call_id: "c1", result: "ok" });
const tools = doc.parts.filter((p) => p.type === "tool");
ok("a tool started before the plan records no step", tools[0] && !tools[0].step, JSON.stringify(tools));
ok("a tool records the running step", tools[1] && tools[1].step === "s2", JSON.stringify(tools));
ok("its end keeps the step", tools[1] && tools[1].state === "done", JSON.stringify(tools));

// The outline, with a finished step that has tools.
const plan = doc.parts.filter((p) => p.type === "plan")[0];
const parts = doc.parts.concat([
  { type: "tool", name: "read_url", call_id: "c2", state: "done", step: "s1", summary: "https://example.com" },
  { type: "tool", name: "read_url", call_id: "c3", state: "done", step: "s1" },
]);
const words = {
  title: "Plan", status: (s) => s, toolName: (n) => n,
  tools: (n) => n + (n === 1 ? " tool" : " tools"),
};
const html = TD.planCardHtml(plan, words, () => "ltr", parts);
ok("the finished step folds, with its tool count",
  /<details class="task-plan-fold" data-step="s1"><summary[^]*2 tools/.test(html), html);
ok("the running step is open", /<details class="task-plan-fold" data-step="s2" open>/.test(html), html);
ok("a step without tools is a plain line",
  /<li class="task-plan-step" data-status="pending">/.test(html), html);
ok("a tool with no step is not in the outline", !/web_search/.test(html), html);
ok("each tool is a thin row", (html.match(/class="task-plan-tool"/g) || []).length === 3, html);
// Negative control: the card without the tools is the old flat list.
ok("without tools nothing folds", !/task-plan-fold/.test(TD.planCardHtml(plan, words, () => "ltr")));

process.exit(fail ? 1 : 0);
