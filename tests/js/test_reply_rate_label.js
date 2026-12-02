/**
 * A reply's footer shows its tokens per second, from the server's number.
 *
 * The owner asked for the rate beside the time, tokens, cost and model
 * (2026-12-02). The server sends `tokens_per_second` (output tokens over
 * generation time, kazma_ui.turn_usage.turn_rate), or null when no call
 * reported its output tokens. Runs the REAL `_rateText` and `_paintMetaTail`
 * from chat.js, with the catalog's own words and the real KazmaFormat, in
 * English and Arabic. Negative control: the painter's old field list drops
 * the rate.
 *
 * Run: node tests/js/test_reply_rate_label.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");
const { makeDocument } = require("./_dom.js");

const root = path.join(__dirname, "..", "..", "kazma-ui", "kazma_ui");
const read = (rel) => fs.readFileSync(path.join(root, rel), "utf8").replace(/\r\n/g, "\n");
const chat = read("static/js/chat.js");
const localeSrc = read("static/js/locale_format.js");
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
const rateSrc = slice("  function _rateText(", "  // The stats line under the bubble");
const metaSrc = slice("  var _META_FIELDS", "  // Who wrote a message (Spaces)");

/** The catalog's words for a key, read from the catalog source. */
function words(key) {
  const at = catalog.indexOf('"' + key + '": {');
  const block = catalog.slice(at, catalog.indexOf("},", at));
  const pick = (lang) => (block.match(new RegExp('"' + lang + '": "([^"]*)"')) || [])[1];
  return { en: pick("en"), ar: pick("ar") };
}
const RATE = words("chat.tokens_per_second");
const TITLE = words("chat.tokens_per_second_title");
ok("the catalog has the label in both languages", RATE.en && RATE.ar && TITLE.en && TITLE.ar, JSON.stringify(RATE));

function page(lang, fieldsSrc) {
  const ctx = { document: { documentElement: { lang } }, Intl, Date, String, Number, isNaN, Math };
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(localeSrc, ctx);
  const strings = { tokens_per_second: RATE[lang], tokens_per_second_title: TITLE[lang] };
  const ti = (key, fallback) => strings[key] || fallback || key;
  const tiFmt = (key, fallback, vars) => {
    let s = ti(key, fallback);
    Object.keys(vars || {}).forEach((k) => { s = s.split("{" + k + "}").join(String(vars[k])); });
    return s;
  };
  const { document } = makeDocument();
  document.createTextNode = (text) => ({ nodeType: 3, data: String(text), parentNode: null });
  // eslint-disable-next-line no-new-func
  return new Function("window", "document", "ti", "tiFmt",
    rateSrc + (fieldsSrc || metaSrc) + "\nreturn { rate: _rateText, paint: _paintMetaTail };",
  )({ KazmaFormat: ctx.KazmaFormat }, document, ti, tiFmt);
}

/** The meta line as the eye reads it: each child's text, in order. */
function line(meta) {
  return meta.childNodes.map((n) => (n.nodeType === 3 ? n.data : n.textContent)).join("");
}

function metaWithTime(document) {
  const meta = document.createElement("div");
  meta.className = "message-meta";
  const time = document.createElement("time");
  time.textContent = "12:21 am";
  meta.appendChild(time);
  return meta;
}

// The label, from the server's number.
const en = page("en");
const ar = page("ar");
ok("English: one decimal and its unit", en.rate(117) === "117.0 t/s", en.rate(117));
ok("English: rounded to one decimal", en.rate(42.27) === "42.3 t/s", en.rate(42.27));
ok("Arabic: the catalog's words, Latin digits", ar.rate(117) === "117.0 رمز/ث", ar.rate(117));
ok("Arabic label is the catalog's", ar.rate(9.5) === RATE.ar.replace("{rate}", "9.5"), ar.rate(9.5));
for (const none of [null, undefined, 0, -3, NaN, "", "abc"]) {
  ok("no rate from the server, no label: " + String(none), en.rate(none) === "" && ar.rate(none) === "");
}

// The footer: time · stats · rate · model, the rate in its own isolate.
{
  const { document } = makeDocument();
  const meta = metaWithTime(document);
  en.paint.call(null, meta, { stats: "79,074 tokens · $0.0000 · 15.3s", rate: en.rate(31.4), model: "SparkLLM/Spark-X2.6-4B" });
  const rate = meta.querySelector(".message-rate");
  ok("the rate is painted", !!rate && rate.textContent === "31.4 t/s", rate && rate.textContent);
  ok("in a <bdi>: number and unit stay one run in an Arabic line", rate && rate.tagName === "BDI");
  ok("it says what it is", rate && rate.getAttribute("title") === TITLE.en, rate && rate.getAttribute("title"));
  ok("beside the time, tokens, cost and model, in that order",
    line(meta) === "12:21 am · 79,074 tokens · $0.0000 · 15.3s · 31.4 t/s · SparkLLM/Spark-X2.6-4B", line(meta));
  // A later frame without a rate (no output tokens reported) clears it.
  en.paint.call(null, meta, { stats: "12 tokens · $0.0000 · 1.0s", rate: en.rate(null) });
  ok("a frame with no rate leaves none", !meta.querySelector(".message-rate") &&
    line(meta) === "12:21 am · 12 tokens · $0.0000 · 1.0s · SparkLLM/Spark-X2.6-4B", line(meta));
}
{
  const { document } = makeDocument();
  const meta = metaWithTime(document);
  ar.paint.call(null, meta, { stats: "x", rate: ar.rate(31.4), model: "m" });
  const rate = meta.querySelector(".message-rate");
  ok("Arabic: the rate is painted in the catalog's words", rate && rate.textContent === "31.4 رمز/ث",
    rate && rate.textContent);
  ok("Arabic: titled in Arabic", rate && rate.getAttribute("title") === TITLE.ar);
}

// Negative control: the painter's field list before the rate drops it.
{
  const old = metaSrc.replace("['stats', 'rate', 'model']", "['stats', 'model']");
  ok("the control changed the list", old !== metaSrc);
  const before = page("en", old);
  const { document } = makeDocument();
  const meta = metaWithTime(document);
  before.paint.call(null, meta, { stats: "x", rate: before.rate(31.4), model: "m" });
  ok("the old painter shows no rate", !meta.querySelector(".message-rate") && line(meta).indexOf("t/s") < 0, line(meta));
}

if (fail) {
  console.log(fail + " failed");
  process.exit(1);
}
console.log("all passed");
