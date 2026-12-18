/**
 * The Dashboard's approvals panel (hitl_approval.js) says when a decision's
 * chat went away, and a server text in two languages keeps each line's own
 * direction (the delete-chat review, 2026-11-28).
 *
 *  - /api/approve answers 409 `chat_gone` when the chat went away before the
 *    decision was carried out (chat_runs_end.begin_drive): nothing ran. The
 *    chat page said so; this panel said nothing, and the card went away
 *    with the next refresh as if it had been taken.
 *  - A text in both languages comes as one line per language. Under one
 *    dir="auto" both lines took the first line's direction, and in the
 *    card's inline status they ran into one line (UI 1).
 *
 * Each case has a negative control built from the code that shipped.
 */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");
const { installLeaveHooks } = require("./_leave_hooks.js");

const JS = path.join(__dirname, "../../kazma-ui/kazma_ui/static/js");
const read = (name) => fs.readFileSync(path.join(JS, name), "utf8").replace(/\r\n/g, "\n");

function revert(src, from, to) {
  assert.ok(src.includes(from), "negative control: not found: " + from.slice(0, 80));
  return src.split(from).join(to);
}

const GONE = "This chat is no longer available, so your answer was not carried out and nothing was run.\n"
  + "لم تعد هذه المحادثة متاحة، فلم يُنفَّذ ردك ولم يُشغَّل أي إجراء.";
const CHAT_GONE = { ok: false, status: 409, json: async () => ({ ok: false, reason: "chat_gone", error: GONE }) };

/** Run hitl_approval.js with one card, press it, and say what the panel did. */
async function pressCard(code, item, answer, { semantic = false } = {}) {
  const status = { innerHTML: "", textContent: "", className: "", style: {} };
  const actions = { innerHTML: "" };
  let removed = false;
  const card = {
    getAttribute: (k) => ({ "data-interrupt-id": "i1", "data-gate-id": "g1" })[k] || "",
    querySelectorAll: () => [],
    querySelector: (sel) => (sel === ".hitl-approval-status" ? status
      : sel === ".hitl-approval-actions" ? actions : null),
    remove: () => { removed = true; },
  };
  let clickHandler = null;
  const btn = {
    getAttribute: (k) => ({ "data-thread-id": "t1", "data-tcid": "c1", "data-opt": "yes", "data-scope": "once" })[k] || "",
    closest: () => card,
    addEventListener: (_type, fn) => { clickHandler = fn; },
  };
  let drawn = "";
  const list = {
    set innerHTML(v) { drawn = v; },
    get innerHTML() { return drawn; },
    querySelectorAll: (sel) => {
      if (semantic) return sel === ".hitl-sem-opt-btn" ? [btn] : [];
      return sel.indexOf(".hitl-approve-btn") === 0 ? [btn] : [];
    },
  };
  const panel = { querySelector: (sel) => (sel === ".hitl-approval-list" ? list : null), classList: { add() {}, remove() {} } };
  const fetched = [];
  const toasts = [];
  const window = { addEventListener() {}, t: (k) => k, showToast: (text, kind) => toasts.push([text, kind]) };
  installLeaveHooks(window);
  const bidi = { document: { readyState: "loading", addEventListener() {} } };
  bidi.window = bidi;
  vm.runInNewContext(read("bidi.js"), bidi);
  window.KazmaBidi = bidi.KazmaBidi;
  const sandbox = {
    window, console,
    document: {
      readyState: "complete",
      getElementById: (id) => (id === "hitl-approvals-panel" ? panel : null),
      addEventListener() {},
    },
    setInterval: () => 1, clearInterval() {},
    setTimeout: () => 1,
    AbortController,
    fetch: async (url) => {
      fetched.push(url);
      if (url === "/api/pending-approvals") return { ok: true, json: async () => ({ pending: [item] }) };
      return answer;
    },
  };
  vm.createContext(sandbox);
  vm.runInContext(code, sandbox);
  await new Promise(setImmediate);  // the first refresh paints the card
  assert.ok(clickHandler, "the card's button was wired");
  const painted = drawn;
  fetched.length = 0;
  clickHandler();
  for (let i = 0; i < 6; i++) await new Promise(setImmediate);
  return { painted, status, actions, toasts, fetched, removed: () => removed };
}

const SECURITY = { thread_id: "t1", gate_id: "g1", tool_name: "file_write", arguments: { path: "a.txt" } };
const SEMANTIC = { kind: "semantic_clarify", thread_id: "t1", gate_id: "g1",
  items: [{ question: "Which?", tool_call_id: "c1", options: [{ id: "yes", label: "Yes" }] }] };

/** The two lines of the 409's words, each its own block taking its own direction. */
function assertEachLineItsOwn(html) {
  const blocks = html.match(/<span class="hitl-line" dir="auto" style="display:block">[^<]*<\/span>/g) || [];
  assert.equal(blocks.length, 2, html);
  assert.match(blocks[0], /This chat is no longer available/);
  assert.match(blocks[1], /لم تعد هذه المحادثة متاحة/);
}

test("an approve whose chat went away says so on the card and in a toast", async () => {
  const seen = await pressCard(read("hitl_approval.js"), SECURITY, CHAT_GONE);
  assertEachLineItsOwn(seen.status.innerHTML);
  assert.equal(seen.status.className, "hitl-approval-status hitl-status-denied");
  assert.deepEqual(seen.toasts, [[GONE, "warning"]]);
  assert.equal(seen.removed(), false, "the card stays to say it until the refresh");
  assert.deepEqual(seen.fetched, ["/api/approve/t1"], "no refresh over the notice");
});

test("negative control: the shipped panel said nothing and removed the card", async () => {
  const src = read("hitl_approval.js");
  const start = src.indexOf("      if (settledRefusal(resp.status, body)) {");
  const end = src.indexOf("      if (resp.status === 409 || body.reason === 'not_pending') {", start);
  assert.ok(start > 0 && end > start, "the branch under test");
  const seen = await pressCard(src.slice(0, start) + src.slice(end), SECURITY, CHAT_GONE);
  assert.equal(seen.status.innerHTML, "");
  assert.deepEqual(seen.toasts, []);
  assert.equal(seen.removed(), true);
  assert.deepEqual(seen.fetched, ["/api/approve/t1", "/api/pending-approvals"]);
});

test("a clarifying question answered after its chat went away says so too", async () => {
  const seen = await pressCard(read("hitl_approval.js"), SEMANTIC, CHAT_GONE, { semantic: true });
  assertEachLineItsOwn(seen.actions.innerHTML);
  assert.deepEqual(seen.toasts, [[GONE, "warning"]]);
  assert.deepEqual(seen.fetched, ["/api/approve/t1"]);
});

test("negative control: the shipped option handler refreshed over it silently", async () => {
  const src = read("hitl_approval.js");
  const start = src.indexOf("            if (settledRefusal(r.status, body)) {");
  const end = src.indexOf("            if (r.status === 409 || body.reason === 'not_pending') { refreshPending(); return; }", start);
  assert.ok(start > 0 && end > start, "the branch under test");
  const seen = await pressCard(src.slice(0, start) + src.slice(end), SEMANTIC, CHAT_GONE, { semantic: true });
  assert.equal(seen.actions.innerHTML.indexOf("no longer available"), -1);
  assert.deepEqual(seen.fetched, ["/api/approve/t1", "/api/pending-approvals"]);
});

// A card whose person can no longer act in its space (/api/approve's 409
// `asker_left`, 2026-12): nothing was approved, Kazma closed it as denied.
const LEFT_EN = "This approval cannot be answered: the person it is for (Reem) can no longer act in this space. "
  + "Kazma closed it as denied, and nothing it asked for ran.";
const LEFT_AR = "لا يمكن الإجابة عن طلب الموافقة هذا: صاحبه (Reem) لم يعد قادرًا على العمل في هذه المساحة. "
  + "أغلقته كاظمه مرفوضًا، ولم يُنفَّذ شيء مما طلبه.";
const asker = (text) => ({ ok: false, status: 409,
  json: async () => ({ ok: false, reason: "asker_left", code: "asker_left", error: text }) });

for (const [lang, text] of [["en", LEFT_EN], ["ar", LEFT_AR]]) {
  test(`an answer to a departed person's card says so, settled, in ${lang}`, async () => {
    const seen = await pressCard(read("hitl_approval.js"), SECURITY, asker(text));
    assert.match(seen.status.innerHTML, lang === "en" ? /can no longer act in this space/ : /لم يعد قادرًا/);
    assert.equal(seen.status.className, "hitl-approval-status hitl-status-denied");
    assert.deepEqual(seen.toasts, [[text, "warning"]]);
    assert.deepEqual(seen.fetched, ["/api/approve/t1"], "no refresh over the notice");
  });
}

test("negative control: read as chat_gone alone, the departed card's words were never shown", async () => {
  const old = revert(read("hitl_approval.js"),
    "(body.reason === 'chat_gone' || body.reason === 'asker_left')", "body.reason === 'chat_gone'");
  const seen = await pressCard(old, SECURITY, asker(LEFT_EN));
  assert.equal(seen.status.innerHTML.indexOf("can no longer act"), -1);
  assert.deepEqual(seen.toasts, []);
});

test("the panel leaves out the line its details repeat, and keeps Kazma's warnings", async () => {
  const message = "Agent wants to run: file_write(path=a.txt)";
  const src = read("hitl_approval.js");
  const plain = await pressCard(src, { ...SECURITY, message, message_note: "" }, CHAT_GONE);
  assert.match(plain.painted, /a\.txt/);
  assert.doesNotMatch(plain.painted, /hitl-approval-message|Agent wants to run/);
  const warned = await pressCard(src, { ...SECURITY, message: message + "\nOn the HOST.", message_note: "On the HOST.",
    jail_note: "On the HOST.\nNames Kazma's own store." }, CHAT_GONE);
  assert.doesNotMatch(warned.painted, /Agent wants to run/);
  assert.equal(warned.painted.split("On the HOST.").length, 2, "said once");
  assert.match(warned.painted, /Names Kazma&#39;s own store\./);
  const bare = await pressCard(src, { ...SECURITY, message, message_note: "", arguments: {} }, CHAT_GONE);
  assert.match(bare.painted, /Agent wants to run/);
  const several = await pressCard(src, { ...SECURITY, message: "Agent wants to run 2 danger tools: a, shell_exec",
    jail_note: "On the HOST." }, CHAT_GONE);
  assert.match(several.painted, /2 danger tools/);
  assert.match(several.painted, /On the HOST\./);
});

test("a card's message in two languages draws each line in its own direction", async () => {
  const seen = await pressCard(read("hitl_approval.js"), { ...SECURITY, message: GONE }, CHAT_GONE);
  const message = seen.painted.match(/<div class="hitl-approval-message">(.*?)<\/div>/);
  assert.ok(message, seen.painted);
  assertEachLineItsOwn(message[1]);
});

test("negative control: one dir=auto over both lines gave them one direction", async () => {
  const old = revert(read("hitl_approval.js"),
    "(messageLines ? '<div class=\"hitl-approval-message\">' + messageLines + '</div>' : '') +",
    "(message ? '<div class=\"hitl-approval-message\" dir=\"auto\">' + message + '</div>' : '') +");
  const seen = await pressCard(old, { ...SECURITY, message: GONE }, CHAT_GONE);
  assert.equal((seen.painted.match(/class="hitl-line"/g) || []).length, 0);
  assert.match(seen.painted, /dir="auto">This chat is no longer available[^<]*\nلم تعد/);
});
