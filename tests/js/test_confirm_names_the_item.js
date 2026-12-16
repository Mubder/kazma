/**
 * A delete asks about the thing by its name.
 *
 * "Cancel and delete this scheduled task?" and "Delete this chat?" named
 * nothing, so the wrong row could be confirmed unseen. The dialog now shows
 * the item on a line of its own: escaped, cut at 120 characters, marked as
 * content, and in the direction of its own language in either interface.
 *
 * Runs the real dialog store, and the real delete of the chat list, of the
 * Scheduled page and of the Research page.
 * Run: node tests/js/test_confirm_names_the_item.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const js = path.join(__dirname, "..", "..", "kazma-ui", "kazma_ui", "static", "js");
const read = (rel) => fs.readFileSync(path.join(js, rel), "utf8").replace(/\r\n/g, "\n");

let fail = 0;
function ok(name, cond, detail) {
  if (cond) { console.log("OK " + name); return; }
  fail += 1;
  console.log("FAIL " + name + "  " + String(detail === undefined ? "" : detail));
}

const win = { Alpine: null };
win.window = win;
win.document = { activeElement: null, documentElement: { dataset: {} }, querySelector: () => null };
win.setTimeout = () => 0;
vm.createContext(win);
vm.runInContext(read("bidi.js"), win);

// The real store and its helpers: modules/stores.js up to the pages' part.
const stores = read("modules/stores.js");
const made = {};
win.Alpine = { store(name, value) { if (value) made[name] = value; return made[name]; }, start() {} };
win.listeners = {};
win.document.addEventListener = (name, fn) => { win.listeners[name] = fn; };
const head = stores.slice(0, stores.indexOf("        // ── 3. Search Store"))
  .replace(/^import .*$/m, "").replace("export function", "function");
vm.runInContext(head + "\n    });\n}\nregisterStores();", win);
win.listeners["alpine:init"]();

/** The dialog's body for *opts*, and what it asked. */
async function asked(run) {
  let shown = null;
  const modal = made.modal;
  const show = modal.show;
  modal.show = (opts) => { shown = opts; opts.actions[0].handler(); };   // Cancel
  await run();
  modal.show = show;
  return shown;
}
const line = (body) => (String(body).match(/<p class="confirm-item" dir="(\w+)" translate="no">([^]*?)<\/p>/) || []);

(async () => {
  {
    const d = await asked(() => win.kazmaConfirm({ message: "Delete?", item: "Trip to Failaka" }));
    ok("the item has its own line", line(d.body)[2] === "Trip to Failaka", d.body);
    ok("the question stays", d.body.includes('<p class="confirm-message">Delete?</p>'), d.body);
    ok("English reads left to right", line(d.body)[1] === "ltr", d.body);
  }
  {
    const d = await asked(() => win.kazmaConfirm({ message: "حذف؟", item: "خطة رحلة إلى فيلكا مع Kazma" }));
    ok("Arabic reads right to left", line(d.body)[1] === "rtl", d.body);
  }
  {
    const d = await asked(() => win.kazmaConfirm({ message: "Delete?", item: '<img src=x onerror="a()">' }));
    ok("the item is escaped", line(d.body)[2] === "&lt;img src=x onerror=&quot;a()&quot;&gt;", d.body);
    ok("and makes no element", !/<img/.test(d.body), d.body);
  }
  {
    const d = await asked(() => win.kazmaConfirm({ message: "Delete?", item: "word ".repeat(400) + "😀" }));
    const shown = Array.from(line(d.body)[2] || "");
    ok("a long item is cut", shown.length <= 120 && shown[shown.length - 1] === "…", shown.length);
    const emoji = await asked(() => win.kazmaConfirm({ message: "Delete?", item: "😀".repeat(300) }));
    ok("and never inside a character", /^(😀)+…$/u.test(line(emoji.body)[2]), line(emoji.body)[2]);
  }
  {
    const d = await asked(() => win.kazmaConfirm({ message: "Sure?" }));
    ok("a question about no item has no such line", d.body === '<p class="confirm-message">Sure?</p>', d.body);
  }

  // ── the pages ──
  const cancelled = { ok: false, checked: false };
  function opts(run) {
    const seen = [];
    return Promise.resolve(run((o) => { seen.push(o); return Promise.resolve(o.checkbox ? cancelled : false); }))
      .then(() => seen[0] || {});
  }
  {
    const chat = read("chat.js");
    const at = chat.indexOf("  async function deleteSession(");
    const src = chat.slice(at, chat.indexOf("\n  }\n", at) + 4);
    const ti = (key, english) => english;
    const remove = (confirm) => new Function("window", "ti", "sessions", "chatSessionId",
      src + "\nreturn deleteSession;")(
      { kazmaConfirm: confirm }, ti, [{ session_id: "abcdef0123456789", title: "Trip to Failaka" }], "");
    ok("a chat is named by its title",
      (await opts((c) => remove(c)("abcdef0123456789"))).item === "Trip to Failaka");
    ok("a chat the list does not hold, by its short id",
      (await opts((c) => remove(c)("ffff000011112222"))).item === "ffff0000");
  }
  {
    const scheduled = read("scheduled.js");
    const at = scheduled.indexOf("        async remove(task) {");
    const src = scheduled.slice(at, scheduled.indexOf("\n        },\n", at) + 10);
    const remove = (confirm, task) => new Function("window", "return ({" + src + "});")(
      { kazmaConfirm: confirm, t: (key) => key }).remove(task);
    for (const source of ["cron", "x"]) {
      const o = await opts((c) => remove(c, { source, id: "job-1", summary: "Drink water" }));
      ok("a scheduled task is named by its words (" + source + ")", o.item === "Drink water", JSON.stringify(o));
    }
  }
  {
    const research = read("research.js");
    const at = research.indexOf("  function confirmDelete(");
    const src = research.slice(at, research.indexOf("\n  }\n", at) + 4);
    const ask = (confirm, named) => new Function("window", "i18n", src + "\nreturn confirmDelete;")(
      { kazmaConfirm: confirm }, (key, english) => english)(named);
    ok("a research result is named by its topic",
      (await opts((c) => ask(c, "Solar panels"))).item === "Solar panels");
  }
  process.exit(fail ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
