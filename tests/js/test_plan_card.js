/**
 * The plan card is one part, and each step title sits in its own direction.
 * Run: node tests/js/test_plan_card.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(
  __dirname, "..", "..",
  "kazma-ui", "kazma_ui", "static", "js", "modules", "turn_document.js",
), "utf8");
const sandbox = { console, globalThis: {} };
sandbox.globalThis = sandbox;
vm.runInNewContext(src, sandbox);
const TD = sandbox.KazmaTurnDocument;

let fail = 0;
function assert(name, cond) {
  if (!cond) { console.error("FAIL", name); fail += 1; }
  else console.log("OK", name);
}

const words = {
  title: "Plan",
  count: function (n) { return n === 1 ? "1 step" : n + " steps"; },
  waiting: "Waiting",
  status: function (s) {
    return { pending: "Pending", running: "Running", done: "Done", blocked: "Blocked", failed: "Failed" }[s] || "";
  },
};
const arWords = {
  title: "الخطة",
  count: function (n) { return n === 1 ? "خطوة واحدة" : n + " خطوات"; },
  waiting: "بانتظارك",
  status: function (s) {
    return { pending: "بانتظار", running: "جارٍ", done: "تم", blocked: "موقوف", failed: "فشل" }[s] || "";
  },
};

let doc = TD.applyEvent(TD.empty("t"), {
  type: "task_plan",
  steps: [{ n: 1, id: "s1", title: "Check the date", status: "running" }],
  seq: 1,
});
doc = TD.applyEvent(doc, {
  type: "task_plan",
  steps: [
    { n: 1, id: "s1", title: "Check the date", status: "done" },
    { n: 2, id: "s2", title: "تحقق من الوقت", status: "running" },
  ],
  waiting: false,
  seq: 2,
});
const plans = doc.parts.filter(function (p) { return p.type === "plan"; });
assert("one plan part", plans.length === 1);
assert("the later frame replaces the first", plans[0].steps[0].status === "done" && plans[0].steps.length === 2);

const html = TD.planCardHtml(plans[0], words, function (t) {
  return /[\u0600-\u06FF]/.test(t) ? "rtl" : "ltr";
});
assert("english title is ltr", html.indexOf('<bdi dir="ltr">1. Check the date</bdi>') >= 0);
assert("arabic title is rtl", html.indexOf('<bdi dir="rtl">2. تحقق من الوقت</bdi>') >= 0);
assert("the heading counts the steps", html.indexOf("Plan · 2 steps") >= 0);
assert("done is a check, running is a spinner",
  html.indexOf('data-mark="done"') >= 0 && html.indexOf("task-plan-spin") >= 0);
assert("the status word is the visible label",
  html.indexOf('<span class="task-plan-status tone-success" translate="yes">Done</span>') >= 0
  && html.indexOf("sr-only") < 0);
assert("the mark shares the label colour",
  html.indexOf('class="task-plan-mark tone-success"') >= 0
  && html.indexOf('class="task-plan-mark tone-accent"') >= 0);
assert("one title in the real card", html.split("task-plan-title").length === 2);

const planted = html + html;
assert("a planted second card is not one", planted.split("task-plan-title").length !== 2);

const ar = TD.planCardHtml(
  { steps: [{ n: 1, title: "تحقق", status: "running" }], waiting: true },
  arWords,
  function () { return "rtl"; },
);
assert("arabic card", ar.indexOf("الخطة · خطوة واحدة") >= 0 && ar.indexOf("جارٍ") >= 0 && ar.indexOf("بانتظارك") >= 0);
assert("arabic running mark",
  ar.indexOf("task-plan-spin") >= 0
  && ar.indexOf('<span class="task-plan-status tone-accent" translate="yes">جارٍ</span>') >= 0
  && ar.indexOf("tone-warning") >= 0
  && ar.indexOf("sr-only") < 0);

const five = TD.planCardHtml({
  steps: [
    { n: 1, title: "Find the date", status: "done" },
    { n: 2, title: "Find the time", status: "running" },
    { n: 3, title: "Read the zone", status: "pending" },
    { n: 4, title: "Ask first", status: "blocked" },
    { n: 5, title: "Write the note", status: "failed" },
  ],
}, words, function () { return "ltr"; });
assert("five marks",
  five.indexOf('data-mark="done"') >= 0
  && five.indexOf('data-mark="running"') >= 0
  && five.indexOf('data-mark="pending"') >= 0
  && five.indexOf('data-mark="blocked"') >= 0
  && five.indexOf('data-mark="failed"') >= 0);
assert("five visible colour labels",
  five.indexOf('<span class="task-plan-status tone-success" translate="yes">Done</span>') >= 0
  && five.indexOf('<span class="task-plan-status tone-accent" translate="yes">Running</span>') >= 0
  && five.indexOf('<span class="task-plan-status tone-muted" translate="yes">Pending</span>') >= 0
  && five.indexOf('<span class="task-plan-status tone-danger" translate="yes">Blocked</span>') >= 0
  && five.indexOf('<span class="task-plan-status tone-danger" translate="yes">Failed</span>') >= 0);
assert("no second copy for screen readers", five.indexOf("sr-only") < 0);

if (fail) process.exit(1);
console.log("all ok");
