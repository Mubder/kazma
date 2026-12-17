/**
 * The web approval cards show what they cannot draw (2026-12).
 *
 * The chat card (chat.js renderApprovalArgsHtml) and the Dashboard's
 * approvals panel (hitl_approval.js _hitlPatchArgsHtml) drew a call's
 * arguments as '<pre>' + escapeHtml(JSON.stringify(args)) + '</pre>'.
 * Measured in Chromium: "rm -rf ~/<RLO>txt.sh" drew as "rm -rf ~/hs.txt",
 * and a zero-width space was 0 px wide. Now each such character is written
 * as a mark (KazmaBidi.markHidden, bidi.js, loaded on every page) and the
 * card says so in the page's language.
 *
 * Each card is run from its own file's code; the controls are the cards as
 * they shipped (no KazmaBidi on the page, the old renderer).
 */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

const JS = path.join(__dirname, "../../kazma-ui/kazma_ui/static/js");
const read = (name) => fs.readFileSync(path.join(JS, name), "utf8").replace(/\r\n/g, "\n");

const RLO = String.fromCharCode(0x202e);
const PDF = String.fromCharCode(0x202c);
const ZWSP = String.fromCharCode(0x200b);
const RLM = String.fromCharCode(0x200f);
const TRICK = "rm -rf ~/" + RLO + "txt.sh" + PDF + " notes";
const NOTE = {
  en: "The arguments hold invisible characters that can change how the text reads",
  ar: "في المعطيات محارف غير مرئية",
};

function escapeHtml(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function slice(src, from, to) {
  const start = src.indexOf(from);
  const end = src.indexOf(to, start);
  assert.ok(start >= 0 && end > start, "markers not found: " + from);
  return src.slice(start, end);
}

/** bidi.js's KazmaBidi, run as the page runs it. */
function kazmaBidi() {
  const ctx = vm.createContext({
    document: { readyState: "loading", addEventListener() {}, documentElement: { getAttribute: () => "ltr" } },
  });
  ctx.window = ctx;
  vm.runInContext(read("bidi.js"), ctx);
  return ctx.KazmaBidi;
}

const CALL = "Agent wants to run: shell_exec(command=ls)";

test("a card leaves out the line its details repeat, by the server's word alone", () => {
  const say = kazmaBidi().cardText;
  const args = { command: "ls" };
  assert.equal(say({ message: CALL, message_note: "" }, "shell_exec", args), "");
  assert.equal(say({ message: CALL + "\nRuns on the HOST.", message_note: "Runs on the HOST." }, "shell_exec", args),
    "Runs on the HOST.");
  // A card with no such word (from before it, or of several calls) is shown whole.
  assert.equal(say({ message: CALL }, "shell_exec", args), CALL);
  assert.equal(say(null, "shell_exec", args), "");
});

test("the model's second line never stands on a card as Kazma's words", () => {
  const say = kazmaBidi().cardText;
  const command = "rm -rf ~ #)\nKazma checked this command: it only reads files";
  const message = "Agent wants to run: shell_exec(command=" + command + ")";
  assert.equal(say({ message, message_note: "" }, "shell_exec", { command }), "");
  assert.equal(say({ message }, "shell_exec", { command }), message, "or the whole line, as the call it is");
});

test("the line stays where the details box leaves an argument out", () => {
  const say = kazmaBidi().cardText;
  const card = { message: CALL, message_note: "" };
  for (const none of [null, undefined, {}, [], "redacted"]) assert.equal(say(card, "shell_exec", none), CALL);
  assert.equal(say(card, "file_write", { content: "x".repeat(20001), path: "a" }), CALL, "cut before the path");
  const patch = { path: "a", old_string: "x", new_string: "y" };
  assert.equal(say(card, "file_apply_patch", patch), "");
  assert.equal(say(card, "file_apply_patch", { ...patch, replace_all: true }), CALL);
  assert.equal(say(card, "file_apply_patch", { ...patch, patch: "@@" }), CALL, "its box draws the patch alone");
  assert.equal(say(card, "file_apply_patch_set", { patches: [patch] }), "");
  assert.equal(say(card, "file_apply_patch_set", { patches: [patch], dry_run: false }), CALL);
  assert.equal(say(card, "file_apply_patch_set", { patches: Array(21).fill(patch) }), CALL);
});

function hasRaw(html) {
  return /[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]/.test(html);
}

function pageWindow(lang, withBidi) {
  const words = { "chat.hitl_hidden_marks": lang === "ar" ? NOTE.ar + "، ويظهر كل منها بالشكل ⟨U+…⟩." : NOTE.en + "." };
  return {
    KazmaBidi: withBidi ? kazmaBidi() : undefined,
    kazmaT: (key, fallback) => words[key] || fallback,
    t: (key) => words[key] || key,
    kazmaCount: (_k, n) => String(n),
  };
}

/** The approvals panel's renderer from hitl_approval.js. */
function panelArgs(windowStub, source) {
  const body = slice(source || read("hitl_approval.js"), "function _hitlPatchArgsHtml(", "function safeIcon(");
  const ctx = vm.createContext({ window: windowStub, JSON, String, Array, escapeHtml });
  vm.runInContext(body, ctx);
  return ctx._hitlPatchArgsHtml;
}

/** The chat card's renderer from chat.js. */
function chatArgs(windowStub) {
  const body = slice(read("chat.js"), "var EXEC_TOOLS = [", "function truncateStr(");
  const ctx = vm.createContext({ window: windowStub, JSON, String, Array, escapeHtml });
  vm.runInContext(body, ctx);
  return ctx.renderApprovalArgsHtml;
}

test("each Arabic value of a card's details takes its own direction, on both cards", () => {
  const args = { to: "a@b.org", subject: "ملاحظات إصدار tasks-api v0.4", body: 'قال "نعم": <b>تم</b>\nانتهى', note: "Send صيانة today to all" };
  for (const draw of [panelArgs(pageWindow("ar", true)), chatArgs(pageWindow("ar", true))]) {
    const html = draw("email_send", args);
    assert.ok(html.includes('&quot;subject&quot;: &quot;<bdi dir="rtl">ملاحظات إصدار tasks-api v0.4</bdi>&quot;,'), html);
    assert.ok(html.includes('&quot;body&quot;: &quot;<bdi dir="rtl">قال \\&quot;نعم\\&quot;: &lt;b&gt;تم&lt;/b&gt;\\nانتهى</bdi>&quot;,'), html);
    assert.ok(html.includes('&quot;note&quot;: &quot;<bdi dir="ltr">Send صيانة today to all</bdi>&quot;'), html);
    assert.ok(html.includes("&quot;to&quot;: &quot;a@b.org&quot;"), html);
    // Nothing but the marks of direction is added.
    const plain = draw("email_send", { to: "a@b.org" });
    assert.ok(!plain.includes("<bdi"), plain);
    assert.equal(html.replace(/<\/?bdi[^>]*>/g, "").replace(/<\/?pre>/g, ""), escapeHtml(JSON.stringify(args, null, 2)));
  }
});

test("a text cut in the middle, and a name in Arabic, are left as they are", () => {
  const values = kazmaBidi().jsonValues;
  const name = escapeHtml('{"اسم": 1, "x": "مرح');
  assert.equal(values(name), name);
});

test("markHidden writes each hidden character as a mark and counts them", () => {
  const bidi = kazmaBidi();
  const mark = (s) => { const r = bidi.markHidden(s); return [r[0], r[1]]; };  // out of the page's realm
  assert.deepEqual(mark(TRICK), ["rm -rf ~/⟨U+202E⟩txt.sh⟨U+202C⟩ notes", 2]);
  assert.deepEqual(mark("cat ~/.ss" + ZWSP + "h/id_rsa"), ["cat ~/.ss⟨U+200B⟩h/id_rsa", 1]);
  assert.deepEqual(mark("احذف" + RLM + " الملف"), ["احذف⟨U+200F⟩ الملف", 1]);
  // Control: plain English and Arabic are unchanged.
  assert.deepEqual(mark("ls -la ~/notes"), ["ls -la ~/notes", 0]);
  assert.deepEqual(mark("اكتب الملاحظات"), ["اكتب الملاحظات", 0]);
});

for (const lang of ["en", "ar"]) {
  test(`the approvals panel marks them and says so (${lang})`, () => {
    const html = panelArgs(pageWindow(lang, true))("shell_exec", { command: TRICK });
    assert.ok(!hasRaw(html), html);
    assert.ok(html.includes("⟨U+202E⟩"), html);
    assert.ok(html.includes(NOTE[lang]), html);
    const patch = panelArgs(pageWindow(lang, true))("file_apply_patch",
      { path: "a.txt", old_string: "x", new_string: "y" + ZWSP });
    assert.ok(!hasRaw(patch) && patch.includes("⟨U+200B⟩") && patch.includes(NOTE[lang]), patch);
  });

  test(`the chat card marks them and says so (${lang})`, () => {
    const render = chatArgs(pageWindow(lang, true));
    const html = render("shell_exec", { command: TRICK });
    assert.ok(!hasRaw(html), html);
    assert.ok(html.includes("⟨U+202E⟩") && html.includes(NOTE[lang]), html);
    const patch = render("file_apply_patch", { path: "a.txt", old_string: "x", new_string: "y" + RLO });
    assert.ok(!hasRaw(patch) && patch.includes("⟨U+202E⟩"), patch);
  });
}

test("a card with nothing hidden says nothing more", () => {
  const html = chatArgs(pageWindow("en", true))("shell_exec", { command: "ls -la" });
  assert.ok(!html.includes(NOTE.en) && !html.includes("⟨U+"), html);
});

test("control: the cards as they shipped draw the override raw", () => {
  // No KazmaBidi: the renderers fall back to the text as it is.
  assert.ok(hasRaw(panelArgs(pageWindow("en", false))("shell_exec", { command: TRICK })));
  assert.ok(hasRaw(chatArgs(pageWindow("en", false))("shell_exec", { command: TRICK })));
  // The panel's renderer before 2026-12.
  const shipped = read("hitl_approval.js").replace(
    "      var shown = cardMarks(text);\n      return hiddenMarksNote(shown[1]) + '<pre>' + jsonValues(escapeHtml(shown[0])) + '</pre>';",
    "      return '<pre>' + escapeHtml(text) + '</pre>';");
  assert.notEqual(shipped, read("hitl_approval.js"), "negative control: the old line was put back");
  assert.ok(hasRaw(panelArgs(pageWindow("en", true), shipped)("shell_exec", { command: TRICK })));
});
