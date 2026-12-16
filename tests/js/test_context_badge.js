/**
 * The Context number is what the chat's last model call was sent.
 *
 * It counted the visible text alone: "~760 ctx" for a chat whose calls sent
 * 13,500 tokens, and "~188" after a reload of the same chat. The server's
 * count of the last call's prompt (/api/chat/capacity `context`) is shown as
 * it is. Before there is one, the visible text is estimated and the badge
 * says so, in the page's language.
 *
 * Runs the real updateContextBadge of chat.js with the catalog's words.
 * Run: node tests/js/test_context_badge.js
 */
"use strict";

const fs = require("fs");
const path = require("path");

const root = path.join(__dirname, "..", "..", "kazma-ui", "kazma_ui");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8").replace(/\r\n/g, "\n");
const chat = read("static/js/chat.js");
const catalog = read("i18n/catalog/chat.py");

let fail = 0;
function ok(name, cond, detail) {
  if (cond) { console.log("OK " + name); return; }
  fail += 1;
  console.log("FAIL " + name + "  " + String(detail === undefined ? "" : detail));
}

function slice(startMark, endMark) {
  const start = chat.indexOf(startMark);
  const end = chat.indexOf(endMark, start);
  ok("chat.js holds " + startMark.trim(), start > 0 && end > start);
  return chat.slice(start, end);
}
const SRC = slice("  function formatCompactCount(", "  /**\n   * Keep the composer base direction") +
  slice("  function estimateTokens(", "  // ── Utils ──");

function word(key, lang) {
  const at = catalog.indexOf('"chat.' + key + '": {');
  return (catalog.slice(at, catalog.indexOf("},", at)).match(new RegExp('"' + lang + '": "([^"]*)"')) || [])[1];
}

/** The badge after a page with *texts* on it got *context* from the server. */
function badge(lang, texts, context) {
  const el = { textContent: "—", title: "" };
  const messagesEl = { querySelectorAll: () => texts.map((t) => ({ textContent: t })) };
  const ti = (key, english) => word(key, lang) || english;
  const tiFmt = (key, english, vars) => Object.keys(vars)
    .reduce((s, k) => s.split("{" + k + "}").join(String(vars[k])), ti(key, english));
  const window = {
    KazmaFormat: { number: (n) => Number(n).toLocaleString("en-US") },
    kazmaCount: (key, n, vars) => vars.n + " " + key.split(".").pop(),
  };
  // eslint-disable-next-line no-new-func
  new Function("contextBadge", "messagesEl", "ti", "tiFmt", "window", "_contextRead",
    "var _ctxBadgeTimer = null;\n" + SRC + "\nupdateContextBadge();")(
    el, messagesEl, ti, tiFmt, window, context);
  return el;
}

const SPOKEN = ["x".repeat(3031)];
const SENT = { prompt_tokens: 13512, cached_tokens: 12800 };

["en", "ar"].forEach((lang) => {
  const unit = word("ctx_unit", lang);
  const live = badge(lang, SPOKEN, SENT);
  ok(lang + ": the last call's size is shown", live.textContent === "13.5k " + unit, live.textContent);
  ok(lang + ": the tooltip has the exact count", live.title.includes("13,512"), live.title);
  ok(lang + ": a count is not called an estimate", !live.textContent.includes("~"), live.textContent);

  // A reload draws fewer rows; the number is the server's, so it stays.
  ok(lang + ": a reload shows the same number",
    badge(lang, ["x".repeat(752)], SENT).textContent === live.textContent);

  const before = badge(lang, SPOKEN, null);
  ok(lang + ": before an answer it says it is an estimate",
    before.textContent === word("ctx_estimate", lang).replace("{n}", "758"), before.textContent);
  ok(lang + ": and what of", before.title.includes("3,031"), before.title);
  ok(lang + ": an empty chat shows no number", badge(lang, [], null).textContent === "—");
  ok(lang + ": a provider that counts nothing leaves the estimate",
    badge(lang, SPOKEN, { prompt_tokens: 0 }).textContent === before.textContent);
});

process.exit(fail ? 1 : 0);
