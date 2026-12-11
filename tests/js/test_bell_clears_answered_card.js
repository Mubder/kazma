/**
 * An answered approval card leaves the bell at once (2026-12).
 *
 * With Spaces on, the bell lists "Approval waiting for you" for each card the
 * person may answer (/api/alerts/recent, polled every 15 s). On live
 * (11 Dec) a card denied in the chat stayed in the bell, and in the banner
 * that reads it, until the next poll. Now the notifications store hears the
 * page's `kazma:hitl-resolved` (the chat's cards and the Dashboard's approval
 * panel send it) and another tab's storage note: the answered card's row goes
 * at once, the bell is read again, and a read sent before the answer that
 * lands after it is not applied.
 *
 * Runs the REAL store literal from modules/stores.js; the same literal
 * without the listeners the fix added is the negative control.
 *
 * Run: node tests/js/test_bell_clears_answered_card.js
 */
"use strict";

const fs = require("fs");
const path = require("path");

const ROOT = path.join(__dirname, "..", "..");
const REL = "kazma-ui/kazma_ui/static/js/modules/stores.js";
const OPEN = "Alpine.store('notifications', ";

let fail = 0;
function ok(name, cond, detail) {
  if (cond) { console.log("OK " + name); return; }
  fail += 1;
  console.log("FAIL " + name + "  " + String(detail || ""));
}

function literalOf(src) {
  src = src.replace(/\r\n/g, "\n");
  const at = src.indexOf(OPEN);
  const end = src.indexOf("\n        });", at);
  if (at < 0 || end < 0) return null;
  return src.slice(at + OPEN.length, end + "\n        }".length);
}

const ROW = (gate) => ({ id: "approval-" + gate, title: "Approval waiting for you: shell_exec",
  severity: "WARNING", timestamp: 1, callback_id: "link:/chat?s=s1" });

function build(literal) {
  const listeners = {};
  const win = {
    addEventListener(name, fn) { (listeners[name] = listeners[name] || []).push(fn); },
    localStorage: { getItem: () => "[]", setItem() {} },
  };
  const pending = [];
  const fetch = () => new Promise((resolve) => pending.push(resolve));
  // eslint-disable-next-line no-new-func
  const store = new Function(
    "fetch", "setTimeout", "clearTimeout", "setInterval", "document", "window",
    "return (" + literal + ");",
  )(fetch, () => 0, () => {}, () => 0, { hidden: false, addEventListener() {} }, win);
  store.init();
  const answer = (rows) => pending.shift()({ ok: true, status: 200, json: async () => rows });
  const fire = (name, ev) => (listeners[name] || []).forEach((fn) => fn(ev));
  return { store, answer, fire, pending };
}

const tick = () => new Promise((r) => setTimeout(r, 0));

async function scenario(literal, fireWith) {
  const t = build(literal);
  t.answer([ROW("g1"), ROW("g2")]);          // the first read: two cards waiting
  await tick();
  await tick();
  t.store.refresh();                          // a poll goes out before the answer...
  fireWith(t);                                // ...the card g1 is answered
  const at_once = t.store.items.map((i) => i.id);
  // The poll sent before the answer lands after it, still listing g1.
  while (t.pending.length > 1) t.answer([ROW("g1"), ROW("g2")]);
  await tick();
  await tick();
  const after_stale = t.store.items.map((i) => i.id);
  if (t.pending.length) t.answer([ROW("g2")]); // the read the answer asked for
  await tick();
  await tick();
  return { at_once, after_stale, last: t.store.items.map((i) => i.id), count: t.store.count };
}

(async () => {
  const now = literalOf(fs.readFileSync(path.join(ROOT, REL), "utf8"));
  ok("the notifications store is extractable", !!now);

  const here = await scenario(now, (t) => t.fire("kazma:hitl-resolved", { detail: { gate_id: "g1" } }));
  ok("answered in this tab: its row leaves at once", here.at_once.join() === "approval-g2", here.at_once);
  ok("a read sent before the answer does not bring it back", here.after_stale.join() === "approval-g2",
    here.after_stale);
  ok("the bell is read again and keeps the card still waiting", here.last.join() === "approval-g2"
    && here.count === 1, here.last);

  const other = await scenario(now, (t) => t.fire("storage", { key: "kazma:hitl-resolved" }));
  ok("answered in another tab: the bell is read again at once", other.last.join() === "approval-g2", other.last);
  ok("another tab's note with no id keeps what it cannot tell apart until the read",
    other.at_once.join() === "approval-g1,approval-g2", other.at_once);

  // Negative control: the same store without the listeners the fix added
  // (the store as it was) keeps the answered card until its next poll.
  const LISTEN = /try \{\n\s*\/\/ An approval card answered[\s\S]*?\} catch \(e\) \{ \/\* no window in some tests \*\/ \}/;
  ok("control: the listeners are found in the store", LISTEN.test(now));
  const before = now.replace(LISTEN, "");
  const old = await scenario(before, (t) => t.fire("kazma:hitl-resolved", { detail: { gate_id: "g1" } }));
  ok("control: without them the answered card stays", old.at_once.indexOf("approval-g1") >= 0, old.at_once);

  if (fail) { console.log(fail + " failed"); process.exit(1); }
  console.log("all passed");
})();
