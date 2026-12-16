/**
 * The side list names a chat by what was asked in it, never by a command.
 *
 * Pressing Long in a new chat sent "/long on" first, and the chat was listed
 * as "/long on". Runs the real naming code of chat.js over the cases the
 * server's own naming is held to (tests/fixtures/chat_titles.json,
 * tests/test_chat_titles.py).
 *
 * Run: node tests/js/test_chat_titles.js
 */
"use strict";

const fs = require("fs");
const path = require("path");

const chat = fs.readFileSync(path.join(
  __dirname, "..", "..", "kazma-ui", "kazma_ui", "static", "js", "chat.js"), "utf8")
  .replace(/\r\n/g, "\n");
const { cases } = JSON.parse(fs.readFileSync(path.join(
  __dirname, "..", "fixtures", "chat_titles.json"), "utf8"));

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

const SRC = slice("  function _cmdHead(", "  function isSteerCommand(") +
  slice("  function upsertSessionLocal(", "  function relativeTime(");

/** The page's list, with one chat open. `rows` is what the server listed. */
function page(rows, transcript) {
  const messagesEl = { querySelectorAll: () => (transcript || []).map((t) => ({ textContent: t })) };
  const ti = (key, english) => english;
  // eslint-disable-next-line no-new-func
  return new Function("sessions", "messagesEl", "ti", "renderSessionList", "refreshSessionsSoon",
    "var chatSessionId = 'c1'; var lastSentUserText = '';\n" + SRC +
    "\nreturn { send: function (t) { lastSentUserText = t; noteSessionActivity(t); }," +
    " title: function () { return sessions[0].title; }," +
    " stub: function (last) { lastSentUserText = last || ''; return _optimisticSessionStub('c1'); } };")(
    rows, messagesEl, ti, () => {}, () => {});
}

cases.forEach((c) => {
  const label = JSON.stringify(c.sent);
  const want = c.title || "New chat";

  const live = page([]);
  c.sent.forEach((t) => live.send(t));
  ok("sent one after another: " + label, live.title() === want, live.title());

  // The server's list arrived in between: an unnamed chat says it is one.
  const listed = page([{ session_id: "c1", title: "New chat", untitled: true, message_count: 2 }]);
  c.sent.forEach((t) => listed.send(t));
  ok("after the server's list: " + label, listed.title() === want, listed.title());

  // The list came back without the chat: the stub is read from the transcript.
  const stub = page([], c.sent).stub(c.sent[c.sent.length - 1]);
  ok("from the transcript: " + label, stub && stub.title === want, stub && stub.title);
});

{
  const named = page([{ session_id: "c1", title: "Budget", untitled: false }]);
  named.send("Plan a trip");
  ok("a name the chat has stays", named.title() === "Budget", named.title());
}

process.exit(fail ? 1 : 0);
