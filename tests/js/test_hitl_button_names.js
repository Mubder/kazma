/**
 * Every approval button's accessible name is the words it shows.
 *
 * Live, 6 Dec 2026: the card's button read "Approve once" on screen while
 * a screen reader (and the browser's accessibility tree) gave it its title,
 * "This call only". Now chat.js draws every approval-card button with
 * `_hitlButtonHtml`: aria-label = the shown words, the hint as the title.
 *
 * 1. The REAL helper from chat.js: aria-label equals the text, in English
 *    and Arabic, and the hint is only the title.
 * 2. The gate: every `<button` of an approval card (a `hitl-` class) in
 *    chat.js and hitl_approval.js either comes from the helper or carries
 *    no title and no aria-label (so its name is its own content).
 * 3. Negative control: the old "Approve once" button (title, no
 *    aria-label) is caught by the same check.
 *
 * Run: node tests/js/test_hitl_button_names.js
 */
"use strict";

const fs = require("fs");
const path = require("path");

const JS = path.join(__dirname, "..", "..", "kazma-ui", "kazma_ui", "static", "js");
const chat = fs.readFileSync(path.join(JS, "chat.js"), "utf8").replace(/\r\n/g, "\n");
const dash = fs.readFileSync(path.join(JS, "hitl_approval.js"), "utf8").replace(/\r\n/g, "\n");

let fail = 0;
function ok(name, cond, detail) {
  if (cond) { console.log("OK   " + name); return; }
  fail += 1;
  console.log("FAIL " + name + "  " + String(detail === undefined ? "" : JSON.stringify(detail)));
}

// ── 1. The helper itself ─────────────────────────────────────────────
const escStart = chat.indexOf("  function escapeHtml(");
const escEnd = chat.indexOf("  // Tools where a hidden suffix", escStart);
const hStart = chat.indexOf("  var _HITL_BUTTON_CLASS = {");
const hEnd = chat.indexOf("  function _hitlCardNoteHtml(", hStart);
ok("the helpers are extractable", escStart > 0 && escEnd > escStart && hStart > 0 && hEnd > hStart);
// eslint-disable-next-line no-new-func
const helper = new Function(chat.slice(escStart, escEnd) + chat.slice(hStart, hEnd) +
  "\nreturn _hitlButtonHtml;")();

function attr(html, name) {
  const m = new RegExp(" " + name + "=\"([^\"]*)\"").exec(html);
  return m ? m[1] : null;
}
function text(html) {
  const m = />([^<]*)<\/button>$/.exec(html);
  return m ? m[1] : null;
}
[
  ["en", "Approve once", "This call only"],
  ["ar", "وافق مرة واحدة", "هذا الطلب فقط"],
  ["en, words to escape", "Allow \"x\" & <y>", "hint"],
].forEach(function (row) {
  const html = helper("once", row[1], row[2]);
  ok(row[0] + ": the name is the shown words", attr(html, "aria-label") === text(html), html);
  ok(row[0] + ": the hint is only the title", attr(html, "title") !== null
     && attr(html, "title") !== attr(html, "aria-label"), html);
});
const noHint = helper("deny", "Deny", "");
ok("deny answers once and keeps its class", /class="btn btn-sm btn-danger hitl-deny" data-scope="once"/.test(noHint), noHint);
ok("a button with no hint has no title", attr(noHint, "title") === null, noHint);

// ── 2. The gate ──────────────────────────────────────────────────────
/** The source of each approval-card button literal: from `<button` to the
 *  end of its opening tag as written (the first `>` closing a string). */
function approvalButtons(src) {
  const out = [];
  const re = /<button\b/g;
  let m;
  while ((m = re.exec(src))) {
    const head = src.slice(m.index, m.index + 600);
    // Up to the first `>` that ends the tag as written: `">` or `'>`.
    const end = head.search(/["']>/);
    const opening = end < 0 ? head : head.slice(0, end + 2);
    if (/class="[^"]*\bhitl-/.test(opening) || /class="btn btn-sm ' \+ _HITL_BUTTON_CLASS/.test(opening)) {
      out.push(opening);
    }
  }
  return out;
}
function offenders(src) {
  return approvalButtons(src).filter(function (b) {
    if (b.indexOf("' + _HITL_BUTTON_CLASS[kind] + '") !== -1) return false; // the helper itself
    return /\btitle=/.test(b) || /\baria-label=/.test(b);
  });
}
const found = approvalButtons(chat).concat(approvalButtons(dash));
ok("the gate sees the approval buttons (chat helper, semantic options, dashboard)",
   found.length >= 6, found.length);
ok("chat.js: no approval button names itself by a title", offenders(chat).length === 0, offenders(chat));
ok("hitl_approval.js: no approval button names itself by a title", offenders(dash).length === 0,
   offenders(dash));
const cardStart = chat.indexOf("'<div class=\"hitl-approval-actions\" style=\"flex-wrap:wrap;gap:6px;\">' +\n        _hitlButtonHtml(");
ok("the approval card's actions are drawn by the helper", cardStart > 0);

// ── 3. Negative control: the old button ──────────────────────────────
const old = "        '<button class=\"btn btn-sm btn-success hitl-approve\" data-scope=\"once\" title=\"' + " +
  "escapeHtml(ti('hitl_approve_once_title', 'This call only')) + '\">' +\n" +
  "          escapeHtml(ti('hitl_approve_once', 'Approve once')) + '</button>' +\n";
ok("control: the old Approve-once button is caught", offenders(old).length === 1, offenders(old));

if (fail) process.exitCode = 1;
console.log(fail ? fail + " failed" : "all passed");
