/**
 * A repeat card (effect_journal.repeat_of) on the chat page and the approvals
 * panel: the card asks before an outside action might repeat an earlier one,
 * and only its answers count.
 *
 * 1. The REAL helpers from chat.js: an unknown outcome offers Send it again /
 *    It went out / Skip, one done Do this one too / No -- the card's own
 *    buttons, in English and Arabic.
 * 2. The note says when, which tool and where, each in its own direction, and
 *    never the earlier result (the payload carries none to show).
 * 3. Each button sends its answer: chat.js and hitl_approval.js put
 *    `effect_answer` on the approve request.
 * 4. Negative control: a card with no effect_card keeps Approve once / Deny.
 *
 * Run: node tests/js/test_hitl_repeat_card.js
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

const tiStart = chat.indexOf("  function ti(key, fallback) {");
const tiEnd = chat.indexOf("  /** A clarify card's question", tiStart);
const escStart = chat.indexOf("  function escapeHtml(");
const escEnd = chat.indexOf("  // Tools where a hidden suffix", escStart);
const hStart = chat.indexOf("  var _HITL_BUTTON_CLASS = {");
const hEnd = chat.indexOf("  /** What kind of form a forget by text found", hStart);
ok("the helpers are extractable", tiStart > 0 && tiEnd > tiStart && escStart > 0 && escEnd > escStart &&
   hStart > 0 && hEnd > hStart);

function helpers(words) {
  const window = { CHAT_I18N: words };
  // eslint-disable-next-line no-new-func
  return new Function("window", chat.slice(tiStart, tiEnd) + chat.slice(escStart, escEnd) +
    chat.slice(hStart, hEnd) + "\nreturn { effect: _hitlEffectButtonsHtml, note: _hitlCardNoteHtml };")(window);
}

function buttons(html) {
  const out = [];
  const re = /<button class="btn btn-sm ([^"]*)" data-scope="([^"]*)"[^>]*>([^<]*)<\/button>/g;
  let m;
  while ((m = re.exec(html))) out.push([m[1], m[2], m[3]]);
  return out;
}

// ── 1. the answers ────────────────────────────────────────────────────
const en = helpers({});
const unknown = buttons(en.effect({ kind: "unknown", answers: ["again", "went_out", "skip"] }));
ok("an unknown outcome offers three answers", JSON.stringify(unknown) === JSON.stringify([
  ["btn-success hitl-approve", "once", "Send it again"],
  ["btn-primary hitl-went-out", "once", "It went out"],
  ["btn-danger hitl-deny", "once", "Skip"],
]), unknown);
const done = buttons(en.effect({ kind: "done", answers: ["again", "no"] }));
ok("one done offers yes or no", JSON.stringify(done) === JSON.stringify([
  ["btn-success hitl-approve", "once", "Do this one too"],
  ["btn-danger hitl-deny", "once", "No"],
]), done);
const ar = helpers({ hitl_effect_again: "أرسله مرة أخرى", hitl_effect_went_out: "تم إرساله",
                     hitl_effect_skip: "تخطَّ" });
const arabic = buttons(ar.effect({ kind: "unknown", answers: ["again", "went_out", "skip"] }));
ok("the answers in Arabic", arabic.map(function (b) { return b[2]; }).join("|") === "أرسله مرة أخرى|تم إرساله|تخطَّ",
   arabic);

// ── 2. the note ───────────────────────────────────────────────────────
const note = en.note({ code: "already_done", when: "2027-01-01 09:00 UTC", tool: "email_send",
                       destination: "ali@example.org" });
ok("the note says when, which tool and where", /Already done at <bdi dir="ltr">2027-01-01 09:00 UTC<\/bdi>/.test(note)
   && /<code>email_send<\/code>/.test(note) && /to <bdi dir="auto" translate="no">ali@example.org<\/bdi>/.test(note)
   && /Do this one too\?/.test(note), note);
const noPlace = en.note({ code: "repeat_unknown", when: "2027-01-01 09:00 UTC", tool: "x_post", destination: "" });
ok("a call that names no place says none", /Tried at .*x_post.*<\/bdi>, and whether it happened is unknown/.test(noPlace)
   && !/ to /.test(noPlace.replace(/<[^>]*>/g, "")), noPlace);
const hostile = en.note({ code: "already_done", when: "<b>t</b>", tool: "<i>x</i>", destination: "<img src=x>" });
ok("everything the note shows is escaped", !/<img|<b>|<i>/.test(hostile), hostile);
const arNote = helpers({ hitl_note_already_done: "تم هذا من قبل في {when}: {tool}{where}. هل تنفّذ هذا أيضًا؟",
                         hitl_note_note_where: " إلى {destination}" })
  .note({ code: "already_done", when: "2027-01-01 09:00 UTC", tool: "email_send", destination: "ali@example.org" });
ok("the note in Arabic", /^<p class="hitl-jail-note" dir="auto">تم هذا من قبل في <bdi dir="ltr">/.test(arNote)
   && / إلى <bdi dir="auto" translate="no">ali@example.org<\/bdi>/.test(arNote), arNote);

// ── 3. each button sends its answer ───────────────────────────────────
ok("the chat card sends the answer it names", /if \(effectAnswer\) payload\.effect_answer = effectAnswer;/.test(chat)
   && /submitApproval\('deny', 'once', 'went_out'\)/.test(chat)
   && /submitApproval\('approve', 'once', effectCard \? 'again' : ''\)/.test(chat));
ok("its no is the card's own: skip about an unknown outcome, no about one done",
   /var denyAnswer = effectCard \? \(effectCard\.kind === 'unknown' \? 'skip' : 'no'\) : '';/.test(chat));
ok("the approvals panel sends it too", /if \(effectAnswer\) payload\.effect_answer = effectAnswer;/.test(dash)
   && /submitApproval\(btn\.getAttribute\('data-thread-id'\), answer === 'again', btn, 'once', '', answer\)/.test(dash));
ok("a repeat card offers no grant: its buttons replace the card's",
   /\? '<div class="hitl-approval-actions" style="flex-wrap:wrap;gap:6px;">' \+ _hitlEffectButtonsHtml\(effectCard\)/.test(chat)
   && /\(effectCard \? effectButtonsHtml\(effectCard, threadId\) \+/.test(dash));

// ── 4. negative control ───────────────────────────────────────────────
const plain = buttons(en.effect(null));
ok("control: with no repeat card the helper still draws yes/no, and the card does not call it",
   plain.length === 2 && /\(effectCard\n\s+\? '<div class="hitl-approval-actions"/.test(chat), plain);

if (fail) {
  console.log(fail + " failed");
  process.exit(1);
}
console.log("all passed");
