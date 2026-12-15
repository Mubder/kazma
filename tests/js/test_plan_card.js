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

// A finished turn shows no step running (live 2026-12-15: step 1 "Running"
// under a "Completed" header after its tool was declined).
const declined = {
  steps: [
    { n: 1, title: "Add 17 and 25", status: "running" },
    { n: 2, title: "Multiply the result by 3", status: "pending" },
    { n: 3, title: "Write the number in words", status: "done" },
    { n: 4, title: "Ask first", status: "blocked" },
  ],
  waiting: false,
};
const ended = TD.planAtTurnEnd(declined);
assert("open steps of a finished turn are not done",
  ended.steps.map(function (s) { return s.status; }).join(",") === "unfinished,unfinished,done,blocked");
assert("the stored part is not changed", declined.steps[0].status === "running");
const endedHtml = TD.planCardHtml(ended, {
  title: "Plan",
  count: words.count,
  status: function (s) { return s === "unfinished" ? "Not done" : words.status(s); },
}, function () { return "ltr"; });
assert("no spinner under a finished turn", endedHtml.indexOf("task-plan-spin") < 0
  && endedHtml.indexOf('data-status="running"') < 0);
assert("not done is a quiet dash with its word",
  endedHtml.indexOf('data-mark="unfinished"') >= 0
  && endedHtml.indexOf('<span class="task-plan-status tone-muted" translate="yes">Not done</span>') >= 0);
// Control: a task waiting for the person keeps its running step.
const waitingPart = { steps: [{ n: 1, title: "Write", status: "running" }], waiting: true };
assert("a waiting task keeps its running step", TD.planAtTurnEnd(waitingPart) === waitingPart);

if (fail) process.exit(1);
console.log("all ok");
