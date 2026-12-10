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
    "      var shown = cardMarks(text);\n      return hiddenMarksNote(shown[1]) + '<pre>' + escapeHtml(shown[0]) + '</pre>';",
    "      return '<pre>' + escapeHtml(text) + '</pre>';");
  assert.notEqual(shipped, read("hitl_approval.js"), "negative control: the old line was put back");
  assert.ok(hasRaw(panelArgs(pageWindow("en", true), shipped)("shell_exec", { command: TRICK })));
});
