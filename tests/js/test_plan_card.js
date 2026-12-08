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
  waiting: "Waiting",
  status: function (s) {
    return { pending: "Pending", running: "Running", done: "Done" }[s] || "";
  },
};
const arWords = {
  title: "الخطة",
  waiting: "بانتظارك",
  status: function (s) {
    return { pending: "بانتظار", running: "جارٍ", done: "تم" }[s] || "";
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
assert("english title is ltr", html.indexOf('<bdi dir="ltr">Check the date</bdi>') >= 0);
assert("arabic title is rtl", html.indexOf('<bdi dir="rtl">تحقق من الوقت</bdi>') >= 0);
assert("status words", html.indexOf("Done") >= 0 && html.indexOf("Running") >= 0);
assert("one title in the real card", html.split("task-plan-title").length === 2);

const planted = html + html;
assert("a planted second card is not one", planted.split("task-plan-title").length !== 2);

const ar = TD.planCardHtml(
  { steps: [{ n: 1, title: "تحقق", status: "running" }], waiting: true },
  arWords,
  function () { return "rtl"; },
);
assert("arabic card", ar.indexOf("الخطة") >= 0 && ar.indexOf("جارٍ") >= 0 && ar.indexOf("بانتظارك") >= 0);

if (fail) process.exit(1);
console.log("all ok");
