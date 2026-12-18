/**
 * The settle card a move or fork refusal offers (review 7, R7-2), as
 * modules/settle_card.js builds it on the chat page and the Time Travel page.
 *
 * 1. It lists each unknown outcome by its tool and when, escaped, each value
 *    in its own direction, in the page's language (Arabic here).
 * 2. It is bound to exactly the receipts the reader may answer; a reader who
 *    may answer none is told who may and offered no answer at all.
 * 3. Its answers are "It went out" and "Skip", then Cancel last (Enter never
 *    settles); each posts {receipts, answer} to the thread's route.
 * 4. Negative controls: Cancel posts nothing; a refused answer says why.
 *
 * Run: node tests/js/test_settle_card.js
 */
"use strict";

const fs = require("fs");
const path = require("path");

const SRC = fs.readFileSync(path.join(__dirname, "..", "..", "kazma-ui", "kazma_ui", "static", "js", "modules",
  "settle_card.js"), "utf8");

let fail = 0;
function ok(name, cond, detail) {
  if (cond) { console.log("OK   " + name); return; }
  fail += 1;
  console.log("FAIL " + name + "  " + String(detail === undefined ? "" : JSON.stringify(detail)));
}

function load(words, io) {
  const window = {
    kazmaT: words ? function (key, fallback, vars) {
      let text = Object.prototype.hasOwnProperty.call(words, key) ? words[key] : fallback;
      for (const k in (vars || {})) text = text.split("{" + k + "}").join(String(vars[k]));
      return text;
    } : undefined,
    kazmaGetJson: io && io.get,
    kazmaSave: io && io.save,
    Alpine: io && io.modal ? { store: function (name) { return name === "modal" ? io.modal : null; } } : undefined,
  };
  // eslint-disable-next-line no-new-func
  new Function("window", SRC)(window);
  return window.KazmaSettleCard;
}

const CARD = {
  ok: true, kind: "settle", answers: ["went_out", "skip"],
  items: [
    { receipt: "r1", tool: "email_send", when: "2026-12-17 09:00 UTC", at: "", may_answer: true, answered_by_names: [] },
    { receipt: "r2", tool: "<b>x_post</b>", when: "2026-12-17 09:05 UTC", at: "", may_answer: false,
      answered_by_names: ["Reem", "Owner"] },
  ],
};

// ── 1. what it lists ─────────────────────────────────────────────────────
const en = load(null);
const html = en.bodyHtml(CARD);
ok("each outcome is listed by tool and when", html.includes("email_send") && html.includes("2026-12-17 09:00 UTC"),
   html);
ok("a tool name is escaped", html.includes("&lt;b&gt;x_post&lt;/b&gt;") && !html.includes("<b>x_post"), html);
ok("each value keeps its own direction", html.includes("\u2068email_send\u2069") &&
   html.includes('dir="auto"'), html);
ok("who may settle what the reader may not is said", html.includes("Reem") && html.includes("Owner") &&
   html.includes("data-settle-only"), html);
const ar = load({ "chat.settle_item": "{tool} في {when}", "chat.settle_body": "لا تعرف كاظمه إن تم ما يلي.",
                  "chat.settle_only": "لا يحسم هذا إلا: {names}." });
const arHtml = ar.bodyHtml(CARD);
ok("Arabic: the card speaks the page's language", arHtml.includes("لا تعرف كاظمه") &&
   arHtml.includes("\u2068email_send\u2069 في \u20682026-12-17 09:00 UTC\u2069"), arHtml);

// ── 2. bound to exactly what the reader may answer ──────────────────────
ok("only the receipts the reader may answer", JSON.stringify(en.receiptsOf(CARD)) === '["r1"]',
   en.receiptsOf(CARD));
const none = { items: [CARD.items[1]] };
const closeOnly = en.actions(none, function () { return function () {}; });
ok("a reader who may answer none is offered no answer", closeOnly.length === 1 &&
   closeOnly[0].label === "Close", closeOnly.map(a => a.label));
const generic = en.bodyHtml({ items: [{ receipt: "r3", tool: "x", when: "w", may_answer: false }] });
ok("no names: the rule is said", generic.includes("Only the person who asked for it"), generic);

// ── 3. its answers ───────────────────────────────────────────────────────
const picked = [];
const three = en.actions(CARD, function (v) { return function () { picked.push(v); }; });
three.forEach(function (a) { a.handler(); });
ok("It went out, Skip, then Cancel last", JSON.stringify(three.map(a => a.label)) ===
   '["It went out","Skip","Cancel"]' && JSON.stringify(picked) === '["went_out","skip",""]', three.map(a => a.label));

async function offered(choice, saveResult) {
  const calls = { get: [], save: [], toasts: [] };
  const modal = { show: function (opts) {
    const want = opts.actions.find(function (a) { return choice === "" ? a.label === "Cancel" : a.label === choice; });
    want.handler();
  } };
  const card = load(null, {
    get: async function (url, init) { calls.get.push([url, init]); return CARD; },
    save: async function (url, init) {
      calls.save.push([url, init]);
      if (saveResult) { const e = new Error("no"); e.body = saveResult; throw e; }
      return { ok: true, settled: 1 };
    },
    modal: modal,
  });
  const settled = await card.offer("t 1", { toast: function (text, kind) { calls.toasts.push([kind, text]); } });
  return { settled: settled, calls: calls };
}

(async function () {
  const skip = await offered("Skip");
  ok("Skip posts exactly the receipts shown", skip.settled === true && skip.calls.save.length === 1 &&
     skip.calls.save[0][0] === "/api/chat/threads/t%201/unknown-outcomes" &&
     JSON.stringify(skip.calls.save[0][1]) === JSON.stringify({ method: "POST", body: { receipts: ["r1"], answer: "skip" } }),
     skip.calls.save);
  ok("the card is read from the thread's route", skip.calls.get[0][0] === "/api/chat/threads/t%201/unknown-outcomes",
     skip.calls.get);
  const out = await offered("It went out");
  ok("It went out posts went_out", out.calls.save[0][1].body.answer === "went_out", out.calls.save);

  // ── 4. negative controls ─────────────────────────────────────────────
  const cancel = await offered("");
  ok("Cancel posts nothing", cancel.settled === false && cancel.calls.save.length === 0, cancel.calls.save);
  const refused = await offered("Skip", { ok: false, error: "not_yours" });
  ok("a refused answer says why", refused.settled === false &&
     refused.calls.toasts.some(function (t) { return t[0] === "error" && t[1].includes("only the person"); }),
     refused.calls.toasts);
  ok("an unread card says so", en.errorText("unread").includes("could not be read") &&
     en.errorText("gone").includes("Nothing is left"), [en.errorText("unread"), en.errorText("gone")]);
  if (fail) { console.log(fail + " failed"); process.exit(1); }
  console.log("all passed");
})();
