/**
 * The Kazma Guide's Help panel (Phase 1): the store behind
 * components/guide_panel.html, run for real from modules/guide.js.
 *
 * - The question box is offered only once the menu says typed questions are
 *   understood; while `reason` is not empty the menu is the whole panel.
 * - A question goes out trimmed and at most 1,000 characters; an empty one
 *   goes nowhere; an answer overtaken by a newer request is dropped.
 * - A topic picked from the menu or the choices is opened by its id.
 * - The pages a reply links to are paths of this site, never another site.
 * - Check again and the Test buttons are the admin's: a member's panel calls
 *   neither (negative control: the same calls as the admin are made).
 * - A reply's block takes its own language's direction.
 * - The template draws each reply block in its own language and direction,
 *   and the account menu opens the panel.
 *
 * Run: node tests/js/test_guide_panel.js
 */
"use strict";

const fs = require("fs");
const path = require("path");

const ui = path.join(__dirname, "..", "..", "kazma-ui", "kazma_ui");
const src = fs.readFileSync(path.join(ui, "static", "js", "modules", "guide.js"), "utf8").replace(/\r\n/g, "\n");
let fail = 0;
function ok(name, cond, detail) {
  if (cond) { console.log("OK " + name); return; }
  fail += 1;
  console.log("FAIL " + name + "  " + String(detail === undefined ? "" : detail));
}

// The module as a script: its exports become plain functions.
const calls = [];
let admin = true;
let jsonAnswers = [];
global.window = global;
global.kazmaInstallSettings = () => admin;
global.kazmaT = (key, fallback) => "T(" + key + ")";
global.fetch = (url, init) => {
  calls.push({ url, method: (init && init.method) || "GET", body: init && init.body ? JSON.parse(init.body) : null });
  const next = jsonAnswers.length ? jsonAnswers.shift() : {};
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(next) });
};
const { guideStore } = new Function(src.replace(/^export /gm, "") + "\nreturn { guideStore, registerGuideStore };")();

const MENU = {
  kind: "menu", language: "en", lines: ["Pick a topic."], reason: "", first: [],
  menu: [
    { area: "setup", title: "Setup", topics: [{ id: "setup.finish_first_setup", title: "Finish setting up Kazma" }] },
    { area: "problems", title: "Problems", topics: [{ id: "problems.whats_wrong", title: "Is anything broken?" }] },
    { area: "safety", title: "Safety", topics: [] },
  ],
};
const ANSWER = {
  kind: "answer", language: "ar", topic: "chat_apps.not_replying", title: "تطبيق محادثة توقف عن الرد",
  lines: ["..."], results: [{ check: "chat_apps", code: "CONNECTED", status: "ok", text: "...", detail: "" }],
  actions: [
    { kind: "open_page", target: "/settings?tab=providers_connectors", label: "Providers" },
    { kind: "open_page", target: "//evil.example/x", label: "Evil" },
    { kind: "open_secure_form", target: "https://evil.example/", label: "Evil form" },
    { kind: "open_page", target: "javascript:alert(1)", label: "Script" },
    { kind: "show_command", target: "kazma setup install", label: "Run this command" },
    { kind: "run_test", target: "/api/connectors/telegram/test", label: "Test", method: "POST", test: "connector", name: "telegram" },
  ],
};

async function main() {
  // ── the menu, and the question box ──────────────────────────────────
  {
    const s = guideStore();
    ok("closed at first, nothing understood before the menu", !s.shown && !s.understands());
    global.kazmaGetJson = () => Promise.resolve(MENU);
    s.open();
    await new Promise((r) => setTimeout(r, 0));
    ok("open reads the menu", s.shown && s.menu === MENU, JSON.stringify(s.menu));
    ok("the question box once typed questions are understood", s.understands());
    ok("the menu is shown before anything is asked", s.current() === MENU);
    ok("an area with no topics is not listed", s.areas().map((a) => a.area).join(",") === "setup,problems");
  }
  {
    const s = guideStore();
    global.kazmaGetJson = () => Promise.resolve({ ...MENU, reason: "memory_off", lines: ["memory is off"] });
    await s.loadMenu();
    ok("a reason: no question box, the menu is the whole panel", !s.understands() && s.reason() === "memory_off");
    global.kazmaGetJson = () => Promise.resolve(null);
    const t = guideStore();
    await t.loadMenu();
    ok("a failed read says so (never an empty menu)", t.failed && t.menu === null);
  }

  // ── asking ───────────────────────────────────────────────────────────
  {
    const s = guideStore();
    calls.length = 0;
    s.question = "   ";
    await s.ask();
    ok("an empty question goes nowhere", calls.length === 0);
    s.question = "  " + "x".repeat(1200) + "  ";
    jsonAnswers = [ANSWER];
    await s.ask();
    ok("a question is posted to /api/guide/ask", calls.length === 1 && calls[0].url === "/api/guide/ask" && calls[0].method === "POST");
    ok("trimmed and at most 1,000 characters", calls[0].body.question.length === 1000 && calls[0].body.question[0] === "x");
    ok("the reply is shown", s.reply === ANSWER && s.current() === ANSWER && !s.asking);

    calls.length = 0;
    jsonAnswers = [{ kind: "answer", language: "en", topic: "memory.forget", lines: [], actions: [], results: [] }];
    await s.openTopic("memory.forget");
    ok("a topic is opened by its id", calls.length === 1 && calls[0].body.topic === "memory.forget" && !("question" in calls[0].body));
    s.showMenu();
    ok("Not this? shows the menu again", s.reply === null);
  }
  {
    // An answer overtaken by a newer request is dropped.
    const s = guideStore();
    let release;
    const slow = new Promise((r) => { release = r; });
    const realFetch = global.fetch;
    global.fetch = (url, init) => {
      const body = JSON.parse(init.body);
      if (body.topic === "slow") return slow.then(() => ({ ok: true, json: () => Promise.resolve({ kind: "answer", topic: "slow" }) }));
      return Promise.resolve({ ok: true, json: () => Promise.resolve({ kind: "answer", topic: "fast" }) });
    };
    const first = s.openTopic("slow");
    await s.openTopic("fast");
    release();
    await first;
    global.fetch = realFetch;
    ok("a late answer does not replace the newer one", s.reply && s.reply.topic === "fast", JSON.stringify(s.reply));
  }

  // ── what the reply links to ─────────────────────────────────────────
  {
    const s = guideStore();
    s.reply = ANSWER;
    const links = s.links().map((a) => a.target);
    ok("a page of this site is linked", links.includes("/settings?tab=providers_connectors"));
    ok("never another site or a script", links.length === 1, links.join(" "));
    ok("an unsafe target is never an href", s.href({ target: "//evil.example" }) === "#");
    ok("commands are listed as they are", s.actionsOf("show_command")[0].target === "kazma setup install");
    ok("a reply block takes its own direction", s.dirOf(s.langOf(ANSWER)) === "rtl" && s.dirOf("en") === "ltr");
    ok("status tones", s.statusTone("ok") === "badge-success" && s.statusTone("problem") === "badge-warning"
       && s.statusTone("not_run") === "badge-neutral");
    ok("status words come from the catalog", s.statusWord("inconclusive") === "T(guide.status.inconclusive)");
  }
  {
    const s = guideStore();
    s.menu = MENU;
    s.reply = { kind: "menu", language: "en", lines: [], first: ["problems.whats_wrong"], menu: MENU.menu };
    ok("a vague complaint's menu opens with what checks found",
       s.firstTopics().map((t) => t.id).join() === "problems.whats_wrong");
  }

  // ── the admin's calls ────────────────────────────────────────────────
  for (const isAdmin of [false, true]) {
    admin = isAdmin;
    const s = guideStore();
    s.reply = ANSWER;
    calls.length = 0;
    jsonAnswers = [ANSWER];
    await s.checkAgain();
    const checked = calls.filter((c) => c.url.startsWith("/api/guide/check/"));
    jsonAnswers = [{ checks: [] }, { results: [{ check: "connector_test", code: "SENDER_NOT_ALLOWED", status: "problem", text: "x", detail: "" }] }];
    await s.runTest(s.tests()[0]);
    const tested = calls.filter((c) => c.url === "/api/connectors/telegram/test");
    if (!isAdmin) {
      ok("a member's panel offers no Check again", !s.canCheck());
      ok("a member's panel calls no check route", checked.length === 0, JSON.stringify(calls));
      ok("a member's panel runs no Test", tested.length === 0);
    } else {
      ok("control: the admin is offered Check again", s.canCheck());
      ok("control: the admin's Check again calls the check route",
         checked.length >= 1 && checked[0].url === "/api/guide/check/chat_apps.not_replying");
      ok("control: the admin's Test runs in its own route", tested.length === 1 && tested[0].method === "POST");
      const read = calls.filter((c) => c.body && c.body.test);
      ok("the Test's answer is read by the check route", read.length === 1 && read[0].body.test.kind === "connector");
      ok("what the Test found is shown", s.results().some((r) => r.code === "SENDER_NOT_ALLOWED"));
    }
  }
  admin = true;

  // ── the template and the entry point ────────────────────────────────
  const tpl = fs.readFileSync(path.join(ui, "templates", "components", "guide_panel.html"), "utf8");
  ok("the reply block is content in its own language and direction",
     /class="guide-reply" translate="no" :lang="\$store\.guide\.langOf\(\$store\.guide\.current\(\)\)"\s+:dir="\$store\.guide\.dirOf/.test(tpl));
  ok("results and actions take the reply's direction",
     /class="guide-results" translate="no"[^>]*:dir=/.test(tpl) && /class="guide-actions" translate="no"[^>]*:dir=/.test(tpl));
  ok("the question has a label and a cap", tpl.includes('<label class="form-label" for="guide-question">')
     && tpl.includes('maxlength="1000"'));
// Typed words take each paragraph's direction from the page's plaintext rule
// for textareas; a forced dir="auto" turned the empty box's hint left to right.
ok("the question box keeps the page's direction until typed in", !/id="guide-question"[^>]*\bdir=/.test(tpl));
  ok("the dialog is named and closable", tpl.includes('aria-labelledby="guide-title"') && /class="modal-close"[^>]*aria-label=/.test(tpl));
  ok("the question box only when understood", tpl.includes('x-show="$store.guide.understands()"'));
  ok("a typed dialog asks before a click outside closes it", tpl.includes("KazmaDialogGuard.close($el"));
  const menus = fs.readFileSync(path.join(ui, "templates", "components", "shell_menus.html"), "utf8");
  ok("Help sits in the account menu, beside Report a problem",
     /id="open-guide" aria-haspopup="dialog"[\s\S]{0,200}window\.kazmaOpenGuide[\s\S]{0,200}guide\.panel\.entry[\s\S]{0,400}id="report-problem"/.test(menus));
  const base = fs.readFileSync(path.join(ui, "templates", "base.html"), "utf8");
  ok("every page carries the panel", base.includes('{% include "components/guide_panel.html" %}'));
  const app = fs.readFileSync(path.join(ui, "static", "js", "app.js"), "utf8");
  ok("the store is registered at boot", /import \{ registerGuideStore \} from '\.\/modules\/guide\.js';/.test(app) && app.includes("registerGuideStore();"));

  if (fail) { console.log(fail + " failed"); process.exit(1); }
  console.log("all passed");
}

main().catch((e) => { console.log("FAIL " + (e && e.stack || e)); process.exit(1); });
