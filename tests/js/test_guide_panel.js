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
 * - The question leaves the box once answered or refused, and nothing asked
 *   stays behind a closed panel; a Test's rows name their chat app and time,
 *   and a newer Test, a failed one or Check again replaces them (the Guide
 *   review of 2026-12-18, L3 and M8).
 * - The re-review (round 2): an answer leaves a draft typed since; Check
 *   again and a Test share one generation, so a late result of either --
 *   success or failure -- never replaces a newer one or reaches another
 *   topic; a menu that said typed questions are not understood is read
 *   again on each opening (N5, N6, N7).
 * - The re-review (round 3): a refused key leaves the box even when a topic
 *   opened meanwhile is the reply shown, and a draft typed in its place --
 *   or a panel opened again -- keeps its words (D3, N6).
 * - The re-review (round 4): a draft that opens with the refused question's
 *   words ("How do I", "كيف يمكنني") stays; the key, whole or in part, and
 *   the question left in the box still go (F3, N6).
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

  // ── the Guide review (2026-12-18) ────────────────────────────────────
  {
    // L3: a refused key stayed in the store after the panel closed.
    const s = guideStore();
    s.menu = MENU;
    s.open();
    s.question = "sk-" + "Q".repeat(35);
    jsonAnswers = [{ kind: "guard", reason: "secret", language: "en", lines: ["..."] }];
    await s.ask();
    ok("a refused question is answered", s.reply && s.reply.reason === "secret");
    ok("and its words leave the box at once", s.question === "", s.question);
    s.question = "typed, never sent";
    s.close();
    ok("closing the panel keeps nothing asked", s.question === "" && s.reply === null && !s.shown);
    s.open();
    s.question = "an answered question";
    jsonAnswers = [ANSWER];
    await s.ask();
    ok("an answered question leaves the box too", s.question === "" && s.reply === ANSWER);
    const realFetch = global.fetch;
    global.fetch = () => Promise.resolve({ ok: false, status: 503, json: () => Promise.resolve({}) });
    s.question = "asked again";
    await s.ask();
    global.fetch = realFetch;
    ok("control: a request that failed keeps the words to ask again", s.failed && s.question === "asked again");
  }
  {
    // M8: Telegram's Test passed, Slack's request failed: the old pass stood beside the failure.
    const s = guideStore();
    s.reply = { topic: "chat_apps.not_replying", kind: "answer", results: [] };
    const answers = [
      { ok: true, json: () => Promise.resolve({ success: true, checks: [{ ok: true }] }) },
      { ok: true, json: () => Promise.resolve({ results: [{ check: "connector_test", code: "TEST_PASSED", status: "ok", text: "ok" }] }) },
      { ok: false, status: 503, json: () => Promise.resolve({}) },
    ];
    const realFetch = global.fetch;
    global.fetch = () => Promise.resolve(answers.shift());
    const test = (name) => s.runTest({ target: "/api/connectors/" + name + "/test", method: "POST", test: "connector", name });
    await test("telegram");
    ok("a Test's row names its chat app and when it ran",
       s.results()[0].status === "ok" && s.results()[0].name === "telegram" && s.results()[0].at > 0);
    await test("slack");
    global.fetch = realFetch;
    ok("a failed Test is said", s.failed);
    ok("an older success never stands beside it", !s.results().some((row) => row.status === "ok"), JSON.stringify(s.results()));
    ok("the failed Test reads could not tell, for its own chat app",
       s.results().length === 1 && s.results()[0].status === "inconclusive" && s.results()[0].name === "slack");
    s.testRows = [{ status: "ok", name: "telegram", at: 1 }];
    jsonAnswers = [{ topic: "chat_apps.not_replying", kind: "answer", results: [] }];
    const before = s.reply;
    await s.checkAgain();
    ok("Check again leaves no Test row behind", s.reply !== before && s.testRows.length === 0);
  }
  {
    const tpl = fs.readFileSync(path.join(ui, "templates", "components", "guide_panel.html"), "utf8");
    ok("a Test's row shows its chat app and its time", tpl.includes('x-text="row.name"') && tpl.includes("timeOf(row.at)"));
  }

  // ── the Guide re-review (2026-12-18, round 2): each failed at 82603adcf ──
  const okAnswer = (data) => ({ ok: true, status: 200, json: () => Promise.resolve(data) });
  const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r; }); return { promise, resolve }; };
  const TOPIC = { kind: "answer", language: "en", topic: "chat_apps.not_replying", results: [{ check: "chat_apps", status: "info" }] };
  const SLACK_TEST = { target: "/api/connectors/slack/test", method: "POST", test: "connector", name: "slack" };
  const fresh = () => Object.assign(guideStore(), { menu: { kind: "menu", reason: "" }, reply: TOPIC, shown: true });
  {
    // N6: a second draft typed while the first question was answered was emptied.
    const s = fresh();
    const pending = deferred();
    const realFetch = global.fetch;
    global.fetch = () => pending.promise;
    s.question = "first";
    const asking = s.ask();
    s.question = "a different draft, not sent";
    pending.resolve(okAnswer(TOPIC));
    await asking;
    ok("an answer leaves a draft typed since in the box", s.question === "a different draft, not sent", s.question);
    // Control: a refused key goes at once, whatever was typed after it.
    const refused = deferred();
    global.fetch = () => refused.promise;
    s.question = "sk-" + "Q".repeat(35);
    const secret = s.ask();
    s.question += " and more";
    refused.resolve(okAnswer({ kind: "guard", reason: "secret", language: "en", lines: ["..."] }));
    await secret;
    global.fetch = realFetch;
    ok("control: a refused key leaves the box whatever was added", s.question === "", s.question);
  }
  {
    // N5 and M8: a failed Check again kept the earlier Test's success beside its failure.
    const s = fresh();
    const answers = [okAnswer({}), okAnswer({ results: [{ status: "ok", code: "TEST_PASSED" }] }),
      { ok: false, status: 503, json: () => Promise.resolve({}) }];
    const realFetch = global.fetch;
    global.fetch = () => Promise.resolve(answers.shift());
    await s.runTest(SLACK_TEST);
    ok("control: the Test's pass is shown", s.testRows.length === 1 && s.testRows[0].status === "ok");
    await s.checkAgain();
    global.fetch = realFetch;
    ok("a failed Check again leaves no earlier Test row beside its failure", s.failed && s.testRows.length === 0,
       JSON.stringify(s.testRows));
  }
  {
    // N5: a Test that failed after another topic opened set "failed" on that topic.
    const s = fresh();
    const pending = deferred();
    const realFetch = global.fetch;
    global.fetch = () => pending.promise;
    const testing = s.runTest(SLACK_TEST);
    global.fetch = () => Promise.resolve(okAnswer({ ...TOPIC, topic: "memory.forget" }));
    await s.openTopic("memory.forget");
    pending.resolve({ ok: false, status: 503, json: () => Promise.resolve({}) });
    await testing;
    global.fetch = realFetch;
    ok("a late Test failure leaves the newer topic alone", s.reply.topic === "memory.forget" && !s.failed
       && s.testRows.length === 0, JSON.stringify({ failed: s.failed, rows: s.testRows }));
  }
  {
    // N5: Check again started first, a Slack Test then refused its token, and the late check erased it.
    const s = fresh();
    const pending = deferred();
    const realFetch = global.fetch;
    global.fetch = () => pending.promise;
    const checking = s.checkAgain();
    const answers = [okAnswer({}), okAnswer({ results: [{ status: "problem", code: "TOKEN_REFUSED" }] })];
    global.fetch = () => Promise.resolve(answers.shift());
    await s.runTest(SLACK_TEST);
    ok("control: the newer Test's refusal is shown", s.testRows[0] && s.testRows[0].code === "TOKEN_REFUSED");
    pending.resolve(okAnswer({ ...TOPIC }));
    await checking;
    global.fetch = realFetch;
    ok("an older Check again never erases a newer Test", s.testRows[0] && s.testRows[0].code === "TOKEN_REFUSED"
       && !s.checking, JSON.stringify(s.testRows));
    // ... nor an older failure the newer one.
    const late = deferred();
    global.fetch = () => late.promise;
    const second = s.checkAgain();
    global.fetch = () => Promise.resolve(answers.length ? answers.shift() : okAnswer({ results: [{ status: "ok", code: "TEST_PASSED" }] }));
    answers.push(okAnswer({}), okAnswer({ results: [{ status: "ok", code: "TEST_PASSED" }] }));
    await s.runTest(SLACK_TEST);
    late.resolve({ ok: false, status: 503, json: () => Promise.resolve({}) });
    await second;
    global.fetch = realFetch;
    ok("an older Check again's failure is dropped too", !s.failed && s.testRows[0].code === "TEST_PASSED",
       JSON.stringify({ failed: s.failed, rows: s.testRows }));
  }
  {
    // N7: one slow readiness read hid the question box until the page was reloaded.
    const s = guideStore();
    let reads = 0;
    global.kazmaGetJson = () => Promise.resolve({ ...MENU, reason: ++reads === 1 ? "unavailable" : "" });
    await s.loadMenu();
    ok("control: the first read said it could not tell", s.reason() === "unavailable" && !s.understands());
    s.close();
    s.open();
    ok("the menu it had stays usable while it is read again", s.menu && s.menu.reason === "unavailable" && !s.loading);
    await new Promise((r) => setTimeout(r, 0));
    ok("opening again reads the menu again", reads === 2 && s.understands(), "reads=" + reads);
    s.close();
    s.open();
    await new Promise((r) => setTimeout(r, 0));
    ok("control: a menu that understands is not read again", reads === 2, "reads=" + reads);
    // A read again that fails keeps the menu, and says nothing failed.
    const t = guideStore();
    t.menu = { ...MENU, reason: "memory_off" };
    global.kazmaGetJson = () => Promise.resolve(null);
    t.open();
    await new Promise((r) => setTimeout(r, 0));
    ok("a failed read again keeps the menu", t.menu.reason === "memory_off" && !t.failed);
  }

  // ── the Guide re-review 2 (2026-12-18): each failed at a9db56ac4 but the controls ──
  {
    // D3, N6 (panel_delta.cjs): a submitted key, a topic opened or a draft typed meanwhile, then the refusal.
    const SECRET = "sk-" + "Q".repeat(35);
    const DRAFT = "How do I change the model?";
    const scenario = async ({ replace = "", pick = false, reopen = false } = {}) => {
      const s = guideStore();
      s.menu = { kind: "menu", reason: "", menu: [{ topics: [{ id: "memory.forget" }] }] };
      s.open();
      const hold = deferred();
      const realFetch = global.fetch;
      global.fetch = () => hold.promise;
      s.question = SECRET;
      const asking = s.ask();
      if (replace) s.question = replace;
      if (pick) {
        global.fetch = () => Promise.resolve(okAnswer({ kind: "answer", topic: "memory.forget", results: [] }));
        await s.openTopic("memory.forget");
      }
      if (reopen) { s.close(); s.open(); s.question = DRAFT; }
      hold.resolve(okAnswer({ kind: "guard", reason: "secret", language: "en", lines: ["..."] }));
      await asking;
      global.fetch = realFetch;
      return s;
    };
    let s = await scenario();
    ok("control: a refused key leaves the box", s.question === "" && s.reply.reason === "secret", s.question);
    s = await scenario({ pick: true });
    ok("a refusal overtaken by a topic still takes the key out of the box",
       s.question === "" && s.reply.topic === "memory.forget", JSON.stringify({ q: s.question, reply: s.reply }));
    s = await scenario({ replace: DRAFT });
    ok("a draft typed in the key's place stays", s.question === DRAFT, s.question);
    s = await scenario({ replace: SECRET + " and more" });
    ok("control: the key with words added still goes", s.question === "", s.question);
    s = await scenario({ replace: SECRET.slice(0, 20) });
    ok("part of the key still goes", s.question === "", s.question);
    s = await scenario({ reopen: true });
    ok("a panel opened again meanwhile keeps its own draft", s.question === DRAFT && s.reply === null, s.question);
  }

  // ── the Guide re-review 3 (2026-12-18): each failed at c3a1bfaa5 but the controls ──
  {
    // F3 and N6 (panel_six.cjs): a refused question with words before its key,
    // replaced whole by a draft that opens with the same words.
    const SECRET = "sk-" + "Q".repeat(35);
    const refuse = async (sent, replace, pick) => {
      const s = guideStore();
      s.menu = { kind: "menu", reason: "", menu: [{ topics: [{ id: "memory.forget" }] }] };
      s.open();
      const hold = deferred();
      const realFetch = global.fetch;
      global.fetch = () => hold.promise;
      s.question = sent;
      const asking = s.ask();
      if (replace !== null) s.question = replace;
      if (pick) {
        global.fetch = () => Promise.resolve(okAnswer({ kind: "answer", topic: "memory.forget", results: [] }));
        await s.openTopic("memory.forget");
      }
      hold.resolve(okAnswer({ kind: "guard", reason: "secret", language: "en", lines: ["..."] }));
      await asking;
      global.fetch = realFetch;
      const shown = pick ? s.reply.topic === "memory.forget" : s.reply.reason === "secret";
      return shown ? s.question : "(the wrong reply is shown)";
    };
    const pairs = [
      ["en", "How do I replace this key? ", "How do I turn on reminders?"],
      ["ar", "كيف يمكنني تغيير المفتاح؟ ", "كيف يمكنني تشغيل التذكيرات؟"],
      ["en, a hyphenated word", "Is the built-in vault safe for ", "Is the built-in search on?"],
    ];
    for (const [lang, words, draft] of pairs) {
      for (const pick of [false, true]) {
        const how = lang + (pick ? ", a topic opened meanwhile" : "");
        let q = await refuse(words + SECRET, draft, pick);
        ok("a draft sharing words with the refused question stays (" + how + ")", q === draft, q);
        q = await refuse(words + SECRET, null, pick);
        ok("control: the refused question left in the box goes (" + how + ")", q === "", q);
        q = await refuse(words + SECRET, draft + " " + SECRET.slice(5, 25), pick);
        ok("control: a draft holding part of the key goes (" + how + ")", q === "", q);
        q = await refuse(words + SECRET, words + SECRET + " more", pick);
        ok("control: the refused question with words added goes (" + how + ")", q === "", q);
      }
    }
    // Keys of other shapes: a short one with digits, a credential of letters alone.
    for (const key of ["sk-ab12cd34", "Bearer " + "abcdefghij".repeat(3), "ghp_" + "Ab1".repeat(12)]) {
      const sent = "How do I replace " + key;
      let q = await refuse(sent, "How do I replace a model?", false);
      ok("a draft sharing words with a refused " + key.slice(0, 4) + " key stays", q === "How do I replace a model?", q);
      const part = key.slice(-10);
      q = await refuse(sent, "my key is " + part, false);
      ok("control: part of a refused " + key.slice(0, 4) + " key goes", q === "", q);
    }
  }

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
