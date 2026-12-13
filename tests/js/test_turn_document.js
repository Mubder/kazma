/**
 * Node tests for static/js/modules/turn_document.js
 * Run: node tests/js/test_turn_document.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const srcPath = path.join(
  __dirname, "..", "..",
  "kazma-ui", "kazma_ui", "static", "js", "modules", "turn_document.js",
);
const src = fs.readFileSync(srcPath, "utf8");
const sandbox = { console, globalThis: {} };
sandbox.globalThis = sandbox;
vm.runInNewContext(src, sandbox);

const TD = sandbox.KazmaTurnDocument;
let fail = 0;
function assert(name, cond, detail) {
  if (!cond) {
    console.error("FAIL", name, String(detail ?? "").slice(0, 300));
    fail += 1;
  } else {
    console.log("OK", name);
  }
}

assert("exports", TD && typeof TD.activityOf === "function" && typeof TD.textOf === "function");

const parts = [
  { type: "reasoning", text: "Let me query the live API." },
  { type: "tool", name: "file_read", result: "hitl.py", state: "done" },
  { type: "text", text: "The timeout is 300 seconds." },
];
assert("textOf", TD.textOf(parts) === "The timeout is 300 seconds.");
const act = TD.activityOf(parts);
assert("activity has thought", act.some((r) => r.kind === "thought"));
assert("activity has tool", act.some((r) => r.kind === "tool"));
assert("activityForMessage prefers activity", TD.activityForMessage({
  activity: [{ kind: "tool", title: "x" }],
  parts,
}).length === 1);
assert("activityForMessage falls back to parts", TD.activityForMessage({
  parts,
}).some((r) => r.kind === "thought"));
assert("empty parts", TD.activityOf([]).length === 0);
const grown = TD.mergeParts(
  [{ type: "reasoning", text: "First notes." }],
  [{ type: "reasoning", text: "Second hop." }],
);
const rparts = grown.filter((p) => p.type === "reasoning");
assert("one thoughts fold", rparts.length === 1);
assert("fold keeps both hops", rparts[0].text.indexOf("First notes.") >= 0
  && rparts[0].text.indexOf("Second hop.") >= 0);
assert("partKey is stable for reasoning",
  TD.partKey({ type: "reasoning", text: "a" }) === TD.partKey({ type: "reasoning", text: "bbb" }));
assert("idempotent activityOf", JSON.stringify(TD.activityOf(parts)) === JSON.stringify(TD.activityOf(parts)));

assert("exports reducer", TD && typeof TD.applyEvent === "function" && typeof TD.empty === "function");

var doc = TD.empty("t1");
var d1 = TD.applyEvent(doc, { type: "token", content: "Hello", seq: 1, turn_id: "t1" });
assert("token appends", TD.textOf(d1.parts) === "Hello");
var d1b = TD.applyEvent(d1, { type: "token", content: "Hello", seq: 1, turn_id: "t1" });
assert("seq dedupe same object", d1b === d1);
var d2 = TD.applyEvent(d1, { type: "token", content: " world", seq: 2 });
assert("second token appends", TD.textOf(d2.parts).indexOf("Hello") === 0 && TD.textOf(d2.parts).indexOf("world") >= 0);
var d3 = TD.applyEvent(d2, {
  type: "done",
  content: "Everything checks out.",
  seq: 3,
});
assert("done keeps reasoning", d3.parts.some(function (p) { return p.type === "reasoning"; }));
assert("done text wins", TD.textOf(d3.parts) === "Everything checks out.");

// A socket joining between the token and done can deliver the answer
// before the POST stream. Its duplicate done will be deduped either way.
for (const type of ["token", "llm_delta"]) {
  for (const terminal of ["done", "turn_complete"]) {
    const answer = { type: terminal, seq: 2, content: "Usage: /research" };
    const closed = TD.applyEvent(TD.empty("live"), answer);
    const late = TD.applyEvent(closed, { type, seq: 1, content: answer.content });
    const end = TD.applyEvent(late, answer);
    assert(terminal + " survives an unseen older " + type,
      end === closed && end.status === "done" && TD.textOf(end.parts) === answer.content);
    const resume = TD.applyEvent(closed, { type, seq: 3, content: "More" });
    assert("a newer " + type + " still streams after " + terminal, resume.status === "streaming");
  }
}

const requestedJson = '{"path":"reports/release.txt"}';
const repeatedJson = TD.partsFromStream(requestedJson + requestedJson, requestedJson);
assert("terminal JSON beats duplicate streamed completion", TD.textOf(repeatedJson) === requestedJson);
var d3b = TD.applyEvent(d3, { type: "done", content: "Everything checks out.", seq: 3 });
assert("done seq dedupe", d3b === d3);

var hydrated = TD.fromMessage({
  turn_id: "t9",
  content: "Everything checks out.",
  parts: parts,
});
assert("hydrate text", TD.textOf(hydrated.parts) === "Everything checks out.");
assert("hydrate keeps prior text as reasoning", hydrated.parts.some(function (p) {
  return p.type === "reasoning" && String(p.text).indexOf("300 seconds") >= 0;
}));
assert("hydrate activity", TD.activityOf(hydrated.parts).some(function (r) { return r.kind === "thought" || r.kind === "tool"; }));

var runThenDone = TD.empty("t2");
runThenDone = TD.applyEvent(runThenDone, {
  type: "progress",
  step: { kind: "tool", title: "file_read", detail: "", state: "running" },
});
runThenDone = TD.applyEvent(runThenDone, {
  type: "progress",
  step: { kind: "tool", title: "file_read", detail: "hitl.py", state: "done" },
});
var tools = runThenDone.parts.filter(function (p) { return p.type === "tool"; });
assert("tool running replaced by done", tools.length === 1 && tools[0].state === "done");

var old = TD.hydrateMessage({
  role: "assistant",
  content: "The timeout is 300 seconds.",
  activity: [{ kind: "tool", title: "file_read", detail: "hitl.py", state: "done" }],
});
assert("hydrateMessage turn_id", String(old.turn_id || "").indexOf("legacy-") === 0);
assert("hydrateMessage parts", TD.textOf(old.parts) === "The timeout is 300 seconds.");
assert("hydrateMessage activity", TD.activityOf(old.parts).some(function (r) { return r.kind === "tool"; }));

var approved = TD.empty("hitl-1");
approved = TD.applyEvent(approved, {
  type: "hitl",
  state: "pending",
  interrupt_id: "abc",
  tool: "file_write",
  payload: { tool: "file_write", interrupt_id: "abc", path: "x" },
});
assert("hitl pending pauses", approved.status === "paused");
approved = TD.applyEvent(approved, {
  type: "hitl",
  state: "approved",
  interrupt_id: "abc",
  tool: "file_write",
  payload: { tool: "file_write", interrupt_id: "abc", path: "x" },
});
assert("hitl approved streams", approved.status === "streaming");
var replayed = TD.applyEvent(approved, {
  type: "hitl",
  state: "pending",
  interrupt_id: "abc",
  tool: "file_write",
  payload: { tool: "file_write", interrupt_id: "abc" },
});
var replayHitl = replayed.parts.filter(function (p) { return p.type === "hitl"; })[0];
assert("replay cannot regress approved to pending", replayHitl && replayHitl.state === "approved");
assert("replay keeps payload", replayHitl && replayHitl.payload && replayHitl.payload.path === "x");
assert("replay status stays streaming", replayed.status === "streaming");

// ── Sequential gates: one part PER GATE, never one per turn ─────────
// The 2026-09-19 "approved twice then silence" incident. partKey used to
// return a bare "hitl", so this second gate OVERWROTE the first: the
// document held one decision while the transcript showed two cards, and
// the renderer had no authority left to reconcile against. Both gates must
// survive, in the order they were asked, each keeping its own state.
var secondGate = TD.applyEvent(replayed, {
  type: "hitl",
  state: "pending",
  interrupt_id: "def",
  tool: "python_exec",
  payload: { tool: "python_exec", interrupt_id: "def" },
});
var gates = secondGate.parts.filter(function (p) { return p.type === "hitl"; });
assert("both gates survive", gates.length === 2, "got " + gates.length);
assert("first gate keeps its claim", gates[0] && gates[0].interrupt_id === "abc" && gates[0].state === "approved");
assert("second gate is its own part", gates[1] && gates[1].interrupt_id === "def" && gates[1].state === "pending");
assert("gates keep ask order", gates[0].interrupt_id === "abc" && gates[1].interrupt_id === "def");
assert("new gate pauses", secondGate.status === "paused");

// A pending gate anywhere blocks the turn, even when a LATER gate settled.
// Reading status off "the last hitl part" reported streaming while the
// graph sat blocked on an earlier gate.
var secondApproved = TD.applyEvent(secondGate, {
  type: "hitl", state: "approved", interrupt_id: "def", tool: "python_exec",
});
assert("all gates settled resumes the turn", secondApproved.status === "streaming");
var thirdPending = TD.applyEvent(secondApproved, {
  type: "hitl", state: "pending", interrupt_id: "ghi", tool: "shell_exec",
  payload: { tool: "shell_exec", interrupt_id: "ghi" },
});
assert("three gates tracked", thirdPending.parts.filter(function (p) { return p.type === "hitl"; }).length === 3);
assert("a pending gate after settled ones still pauses", thirdPending.status === "paused");

// hitlPartOf answers "what is being asked right now", not "what is newest".
assert("hitlPartOf prefers the pending gate", TD.hitlPartOf(thirdPending.parts).interrupt_id === "ghi");
assert("hitlPartsOf returns every gate", TD.hitlPartsOf(thirdPending.parts).length === 3);
assert("hitlPartOf falls back to newest when all settled",
  TD.hitlPartOf(secondApproved.parts).interrupt_id === "def");

// Identity is shared with the renderer: distinct gates MUST key apart, or
// two cards collapse onto one DOM slot.
assert("partKey separates gates",
  TD.partKey(gates[0]) !== TD.partKey(gates[1]));
assert("partKey is stable across a state change",
  TD.partKey(gates[1]) === TD.partKey({ type: "hitl", interrupt_id: "def", state: "approved" }));

// ── view on a decision event (B: approve 200, not decided_locally) ──
// The renderer lets it outrank a stale gate-registry row, so where it comes
// from matters. 2026-09-19: between an approve and the next /status resync,
// the registry still listed the gate as pending and sorted the settled card
// back underneath the answer until a refresh.
var viewed = TD.applyEvent(TD.empty("t9"), {
  type: "hitl", state: "approved", interrupt_id: "L1", tool: "shell_exec",
  view: { interrupt_id: "L1", state: "inflight", interactive: false, slot: "settled" },
});
var vp = viewed.parts.filter(function (p) { return p.type === "hitl"; })[0];
assert("approve 200 view rides on the part", vp && vp.view && vp.view.state === "inflight");
assert("decided_locally is gone", vp && vp.decided_locally === undefined);

var rehydrated = TD.applyEvent(TD.empty("t9"), {
  type: "hydrate",
  parts: [{ type: "hitl", state: "approved", interrupt_id: "L1", view: { state: "approved" } }],
  content: "done",
});
var rp = rehydrated.parts.filter(function (p) { return p.type === "hitl"; })[0];
assert("hydrate keeps the view", rp && rp.view && rp.view.state === "approved");
assert("hydrate keeps the rest of the gate", rp && rp.interrupt_id === "L1" && rp.state === "approved");

// ── activityOf is not a third opinion about a gate ──────────────────
// The workbench row could print "Waiting for approval" beside a card
// reading "Approved", because it labelled from the raw part stamp while the
// renderer labelled from the host's resolver. Same fact, two answers.
var gateParts = [{ type: "hitl", interrupt_id: "w1", state: "pending", tool: "file_delete" }];
var rawRow = TD.activityOf(gateParts)[0];
assert("without a resolver it reads the part stamp", rawRow.title === "Waiting for approval");
var resolvedRow = TD.activityOf(gateParts, function () { return "inflight"; })[0];
assert("with a resolver the row follows it", resolvedRow.title === "Approved",
  resolvedRow.title);
var awaitingRow = TD.activityOf(gateParts, function () { return "awaiting"; })[0];
assert("'awaiting' reads as waiting, not as resolved",
  awaitingRow.title === "Waiting for approval", awaitingRow.title);
assert("the row still names the tool", resolvedRow.detail === "file_delete");

// ── Capacity fast-path: content-key dedupe + reset semantics ────────
// chat.js paintCapacityReply forwards reply+turn_id but NOT seq, so the
// eventKey for capacity events is content-derived. This locks the
// 2026-09-04 live-delivery incident: instant slashes skip beginTurn, the
// stale _docs.live kept the prior capacity key, and the identical Retry
// re-send hit doc.seen[key] and silently dropped (the "_No response
// received." card). The fix resets the doc per send — locked here.
var capDoc = TD.empty("live");
var cap1 = TD.applyEvent(capDoc, {
  type: "capacity", reply: "MISSION ON", turn_id: "live", source: "capacity",
});
assert("capacity reply paints", TD.textOf(cap1.parts) === "MISSION ON");
assert("capacity marks turn done", cap1.status === "done");
var cap1b = TD.applyEvent(cap1, {
  type: "capacity", reply: "MISSION ON", turn_id: "live", source: "capacity",
});
assert("identical re-send deduped on a STALE doc", cap1b === cap1);
// What _resetTurnState() guarantees per send: a fresh empty document
// accepts the identical event again — the Retry path after the fix.
var cap2 = TD.applyEvent(TD.empty("live"), {
  type: "capacity", reply: "MISSION ON", turn_id: "live", source: "capacity",
});
assert("fresh doc (post _resetTurnState) repaints identical reply",
  cap2 !== cap1 && TD.textOf(cap2.parts) === "MISSION ON");
// A DIFFERENT reply must never be deduped even on the stale doc.
var cap3 = TD.applyEvent(cap1, {
  type: "capacity", reply: "YOLO OFF", turn_id: "live", source: "capacity",
});
assert("different reply paints even on stale doc", cap3 !== cap1 && TD.textOf(cap3.parts) === "YOLO OFF");
// Capacity REPLACEs the stream — never appends. The 2026-09-05 doubling
// regression fed the ack through the token path (append); a late capacity
// repaint over an already-streamed partial must leave ONLY the ack.
var capTok = TD.applyEvent(TD.empty("live"), {
  type: "token", content: "partial streamed text", turn_id: "live",
});
var capRep = TD.applyEvent(capTok, {
  type: "capacity", reply: "MISSION ON", turn_id: "live", source: "capacity",
});
assert("capacity REPLACES streamed text (never appends)",
  TD.textOf(capRep.parts) === "MISSION ON" && capRep.stream === "MISSION ON");

// ── Tool call identity (UNIFIED_TURN_BLOCK.md Phase 1) ─────────────────
// The old key was name + state + result[:80]. Two things followed from it,
// both wrong: the SAME call changed identity when it finished, so the
// renderer tore its row down and rebuilt it (losing expansion and focus) on
// every update; and two concurrent calls to one tool shared a key, so the
// second overwrote the first. Both are now keyed by the graph's run id.

var toolRunning = { type: "tool", name: "file_read", call_id: "run-1",
  result: "", state: "running" };
var toolDone = { type: "tool", name: "file_read", call_id: "run-1",
  result: "alpha", state: "done" };

assert("tool key is the call id",
  TD.partKey(toolRunning) === "tool#run-1");
assert("tool key is stable across running -> done",
  TD.partKey(toolRunning) === TD.partKey(toolDone));
assert("two calls to one tool are two keys",
  TD.partKey(toolDone) !== TD.partKey({ type: "tool", name: "file_read",
    call_id: "run-2", result: "alpha", state: "done" }));
assert("a call-id-less part keeps the legacy content key",
  TD.partKey({ type: "tool", name: "file_read", result: "x", state: "done" })
    === "tool:file_read:done:x");

// merge must ADVANCE the row, not drop the second stamp. The old
// duplicate-key branch returned early, which with a stable key would have
// frozen every tool row at "running".
var merged = TD.mergeParts([toolRunning], [toolDone]);
var mergedTools = merged.filter(function (p) { return p.type === "tool"; });
assert("one call stays one part", mergedTools.length === 1);
assert("the finished stamp wins", mergedTools[0].state === "done"
  && mergedTools[0].result === "alpha");

// ...and never backwards. A replayed start frame after the result landed
// must not un-finish the call.
var backwards = TD.mergeParts([toolDone], [toolRunning]);
var backTools = backwards.filter(function (p) { return p.type === "tool"; });
assert("a late running frame does not un-finish a call",
  backTools.length === 1 && backTools[0].state === "done"
  && backTools[0].result === "alpha");

// A terminal frame with no result must not blank the one already delivered.
var blanked = TD.mergeToolPart(toolDone,
  { type: "tool", name: "file_read", call_id: "run-1", result: "", state: "done" });
assert("an empty terminal result does not erase the delivered one",
  blanked.result === "alpha");

// Through applyEvent, which is the path the SSE frames actually take.
var tDoc = TD.applyEvent(TD.empty("live"), {
  type: "tool_call", tool_name: "file_read", tool_call_id: "run-9",
  inputs: "{}", seq: 1,
});
tDoc = TD.applyEvent(tDoc, {
  type: "tool_result", tool_name: "file_read", tool_call_id: "run-9",
  result: "done!", seq: 2,
});
var liveTools = tDoc.parts.filter(function (p) { return p.type === "tool"; });
assert("start + result is ONE row through applyEvent", liveTools.length === 1);
assert("the row carries the final result", liveTools[0].result === "done!");
assert("the row keeps the call id", liveTools[0].call_id === "run-9");

// Two concurrent calls to the same tool stay two rows.
var twoDoc = TD.applyEvent(TD.empty("live"), {
  type: "tool_call", tool_name: "file_read", tool_call_id: "run-a", seq: 1,
});
twoDoc = TD.applyEvent(twoDoc, {
  type: "tool_call", tool_name: "file_read", tool_call_id: "run-b", seq: 2,
});
assert("concurrent calls to one tool are two rows",
  twoDoc.parts.filter(function (p) { return p.type === "tool"; }).length === 2);

// ── Activity rows carry the part key ──────────────────────────────────
var actRows = TD.activityOf(twoDoc.parts);
assert("activity rows carry an id", actRows.length === 2
  && actRows[0].id === "tool#run-a" && actRows[1].id === "tool#run-b");
assert("a row with no timestamp omits ts (Python omits it too)",
  !Object.prototype.hasOwnProperty.call(actRows[0], "ts"));
// ...and the id survives the round trip back into parts, or a history load
// would split one call into two rows.
var roundTrip = TD.mergeParts([], TD.activityToParts(actRows));
assert("activity -> parts keeps the call id",
  roundTrip.filter(function (p) { return p.type === "tool"; }).length === 2);

// ── legacyTurnId agrees with turn_document.py ─────────────────────────
// Pinned, not just prefix-checked. The whole point is that the SERVER
// computes the same string; a "starts with legacy-" assertion is what let
// sha256 on one side and a 32-bit string hash on the other both look
// correct for months (UNIFIED_TURN_BLOCK_PHASE0.md §6.1).
assert("legacyTurnId is the shared value",
  TD.legacyTurnId({ ts: "2026-09-20T10:00:00Z", content: "Hello there." })
    === "legacy-0cdee065e20a7d91");
// The hash walks UTF-8 bytes. JavaScript strings are UTF-16, so a naive
// port agrees on ASCII and diverges on the first Arabic character or emoji
// (a surrogate pair) — in this product, the normal case.
assert("legacyTurnId walks UTF-8, not UTF-16",
  TD.legacyTurnId({ ts: "2026-09-20T11:30:00Z", content: "تم الحفظ 😀" })
    === "legacy-4373231117a879b5");

// A live progress row carries the same key the SERVER persisted, or a
// refresh turns one call into two rows: one keyed tool#<id> from the
// stored parts and one keyed by name+state+result from the live path.
var progDoc = TD.applyEvent(TD.empty("live"), {
  type: "progress", seq: 1,
  step: { kind: "tool", title: "file_read", detail: "x", state: "running",
          id: "tool#run-live" },
});
assert("a progress row keeps the call id",
  progDoc.parts.filter(function (p) { return p.type === "tool"; })
    .map(TD.partKey).join(",") === "tool#run-live");
progDoc = TD.applyEvent(progDoc, {
  type: "progress", seq: 2,
  step: { kind: "tool", title: "file_read", detail: "done", state: "done",
          id: "tool#run-live" },
});
assert("...and advances the SAME row",
  progDoc.parts.filter(function (p) { return p.type === "tool"; }).length === 1);

// ── Document revision (UNIFIED_TURN_BLOCK.md Phase 1, invariant U05) ───
// _resyncDelivery fetches /status and /messages in PARALLEL and either can
// land late. Before revisions the only defence was that mergeParts happens
// to be additive — which says nothing about `status`, so a stale row could
// stamp the turn done, or paused, over the truth.

function hydrateEv(rev, extra) {
  var ev = { type: "hydrate", turn_id: "t-rev", rev: rev, schema: 2 };
  for (var k in (extra || {})) {
    if (Object.prototype.hasOwnProperty.call(extra, k)) ev[k] = extra[k];
  }
  return ev;
}

var revDoc = TD.applyEvent(TD.empty("t-rev"), hydrateEv(7, {
  content: "the newer answer", parts: [{ type: "text", text: "the newer answer" }],
}));
assert("a hydrate carries its revision", revDoc.rev === 7);
assert("...and its schema", revDoc.schema === 2);

var stale = TD.applyEvent(revDoc, hydrateEv(3, {
  content: "an older answer",
  parts: [{ type: "text", text: "an older answer" }],
  open: true,
}));
assert("a stale snapshot is refused outright", stale === revDoc);
assert("...so it cannot regress the answer",
  TD.textOf(stale.parts) === "the newer answer");
assert("...and cannot regress the status", stale.status === "done");

var newer = TD.applyEvent(revDoc, hydrateEv(9, {
  content: "the newest answer",
  parts: [{ type: "text", text: "the newest answer" }],
}));
assert("a newer snapshot applies", TD.textOf(newer.parts) === "the newest answer");
assert("...and advances the revision", newer.rev === 9);

// Equal revisions are NOT stale. The comparison is `<`, not `<=`: two
// hydrates at one revision can still differ (a /messages read and a
// /status-driven repaint of the same row reach applyEvent by different
// routes), and refusing the second would be a lost repaint, not a
// protected one. An IDENTICAL hydrate is still deduped, but by eventKey —
// that is the content dedupe, a separate rule from the revision rule, and
// conflating them is how a refresh mid-pause loses its own paint.
var sameRev = TD.applyEvent(revDoc, hydrateEv(7, {
  content: "the newer answer, corrected",
  parts: [{ type: "text", text: "the newer answer, corrected" }],
  open: true, pending: true,
}));
assert("an equal revision is not refused", sameRev !== revDoc
  && sameRev.status === "paused"
  && TD.textOf(sameRev.parts) === "the newer answer, corrected");
var identical = TD.applyEvent(revDoc, hydrateEv(7, {
  content: "the newer answer",
  parts: [{ type: "text", text: "the newer answer" }],
}));
assert("an identical hydrate is deduped by content, not by revision",
  identical === revDoc);

// A row written before revisions existed reads as 0 and must still paint
// into a fresh document, or every legacy transcript would go blank.
var legacyRev = TD.applyEvent(TD.empty("t-rev"), {
  type: "hydrate", turn_id: "t-rev", content: "old row",
  parts: [{ type: "text", text: "old row" }],
});
assert("an unversioned row still hydrates", TD.textOf(legacyRev.parts) === "old row");

// A snapshot MERGES, it does not replace. It covers what was durable when
// it was taken; tokens streamed since are not in it, and an omitted part
// is ambiguity rather than an authoritative removal.
var live = TD.applyEvent(TD.empty("t-rev"), {
  type: "tool_call", tool_name: "file_read", tool_call_id: "live-1", seq: 1,
});
var afterSnap = TD.applyEvent(live, hydrateEv(2, {
  content: "persisted answer",
  parts: [{ type: "text", text: "persisted answer" }],
}));
assert("a snapshot does not drop live parts not in it",
  afterSnap.parts.filter(function (p) { return p.type === "tool"; }).length === 1);
assert("...while still delivering its own",
  TD.textOf(afterSnap.parts) === "persisted answer");

// ── Narration folds into the thoughts region ────────────────────────
//
// Reported from the installed build (2026-09-20): text appeared under
// the CoT block while the model worked, and was REPLACED on Approve.
//
// Mid-turn there is no final text to compare against, so
// splitStreamAndFinal(stream, stream) classified everything streamed as
// `text` — the ANSWER region. The separation only happened
// retroactively, when a differing final arrived, which on a resume leg
// is the backfill frame. Hence the swap the moment Approve was clicked.
//
// The rule now: when the model asks to ACT, what it already wrote stays
// where it was written. It is not moved into a thoughts fold, and it is
// not copied into a second place.

function narrated(turnId, text) {
  return TD.applyEvent(TD.empty(turnId), { type: "token", content: text });
}

function textParts(doc) {
  return (doc.parts || []).filter(function (p) { return p && p.type === "text"; })
    .map(function (p) { return String(p.text || "").trim(); });
}

var narrating = narrated("t-fold", "Reading the layout first.");
assert("narration is visible while it streams",
  TD.textOf(narrating.parts) === "Reading the layout first.");

var atGate = TD.applyEvent(narrating, {
  type: "hitl", interrupt_id: "g1", tool: "file_write", state: "pending",
});
assert("a gate leaves the narration where it streamed",
  textParts(atGate).join("|") === "Reading the layout first.");
assert("...and does not also file it as a thought",
  atGate.parts.filter(function (p) { return p.type === "reasoning"; }).length === 0);

// Idempotent (U04): a replayed gate frame must not copy the narration.
var gateAgain = TD.applyEvent(atGate, {
  type: "hitl", interrupt_id: "g1", tool: "file_write", state: "pending",
});
assert("a replayed gate frame changes nothing",
  textParts(gateAgain).join("|") === "Reading the layout first.");

// The PAUSE FRAME carries the narration too.
//
// `turn_complete` at a gate ships `content: content_acc` (see
// _streaming.py:_done_payload), so without a guard it lands as a text
// part and puts back under the CoT block exactly what the gate just
// folded away. The browser caught this after the node probe missed it:
// the probe sent no content on the pause frame, and the real pump does.
var paused = TD.applyEvent(atGate, {
  type: "turn_complete", interrupted: true,
  content: "Reading the layout first.",
});
assert("the pause frame does not put the narration back",
  textParts(paused).join("|") === "Reading the layout first.");
assert("...and the turn is marked paused", paused.status === "paused");

// A turn that finishes normally still gets its answer from the frame.
var finished = TD.applyEvent(narrated("t-fin", "thinking"), {
  type: "turn_complete", content: "The answer.",
});
assert("a completed turn keeps its answer",
  TD.textOf(finished.parts) === "The answer.");

// A tool STARTING is the same signal as a gate.
var atTool = TD.applyEvent(narrated("t-fold2", "Let me look that up."), {
  type: "tool_call", tool_name: "web_search", tool_call_id: "c1",
});
assert("a tool start leaves the narration in front of the tool",
  textParts(atTool).join("|") === "Let me look that up." &&
  atTool.parts.some(function (p) { return p.type === "tool"; }));

// ...but a tool RESULT must not: by then the next leg may already be
// streaming, and folding would hide text the reader is watching appear.
// After the first tool the leg is the live panel row, not the answer.
var midNext = TD.applyEvent(atTool, { type: "token", content: "Found it." });
var afterResult = TD.applyEvent(midNext, {
  type: "tool_result", tool_name: "web_search", tool_call_id: "c1",
  result: "ok",
});
assert("a tool result does not fold the next leg's text",
  textParts(afterResult).join("|") === "Let me look that up.|Found it.");

// Across legs the thoughts ACCUMULATE — leg one's narration is not lost
// when leg two narrates something else.
var leg2 = TD.applyEvent(afterResult, {
  type: "hitl", interrupt_id: "g2", tool: "shell_exec", state: "pending",
});
assert("both legs' narration survives, in order",
  textParts(leg2)[0] === "Let me look that up." &&
  textParts(leg2)[1] === "Found it.");

// And the real answer still lands in the answer region.
var answered = TD.applyEvent(leg2, {
  type: "turn_complete", content: "All done.",
});
assert("the final answer is the answer",
  TD.textOf(answered.parts) === "All done.");
assert("...and it did not eat the earlier narration",
  textParts(answered)[0] === "Let me look that up." &&
  textParts(answered)[1] === "Found it.");

// A finished turn is not re-folded: a late gate frame on a done turn
// must not hide the answer that is already on screen.
var lateGate = TD.applyEvent(answered, {
  type: "hitl", interrupt_id: "g3", tool: "file_read", state: "pending",
});
assert("a gate after completion does not hide the answer",
  TD.textOf(lateGate.parts) === "All done.");

// Updates about an existing action are not boundaries of the current stream.
// Each frame has a new sequence, as registry broadcasts and resyncs do: event
// deduplication alone cannot protect the next leg from being folded away.
for (const state of ['approved', 'inflight', 'settled', 'denied', 'pending']) {
  let live = TD.applyEvent(atGate, {
    type: 'hitl', interrupt_id: 'g1', tool: 'file_write', state: 'approved', seq: 100,
  });
  live = TD.applyEvent(live, { type: 'token', content: 'The next response', seq: 101 });
  live = TD.applyEvent(live, {
    type: 'hitl', interrupt_id: 'g1', tool: 'file_write', state, seq: 102,
  });
  assert('existing gate ' + state + ' preserves streaming text',
    TD.textOf(live.parts) === 'The next response');
  assert('existing gate ' + state + ' cannot complete the turn', live.status === 'streaming');
  live = TD.applyEvent(live, { type: 'token', content: ' continues.', seq: 103 });
  assert('existing gate ' + state + ' preserves the token prefix',
    TD.textOf(live.parts) === 'The next response continues.');
}
for (const type of ['tool_start', 'tool_call', 'tool_lifecycle']) {
  let live = TD.applyEvent(midNext, {
    type, tool_name: 'web_search', tool_call_id: 'c1', seq: 104,
  });
  assert('repeated ' + type + ' does not fold the next leg',
    textParts(live).indexOf('Found it.') >= 0 &&
    textParts(live).filter(function (t) { return t === 'Found it.'; }).length === 1);
}
for (const status of ['tool_completed', 'tool_failed']) {
  const live = TD.applyEvent(narrated('late-tool', 'Response in progress'), {
    type: 'tool_lifecycle', status, tool_name: 'web_search', result: 'ok', seq: 105,
  });
  assert(status + ' is not a stream boundary, even without an earlier start',
    TD.textOf(live.parts) === 'Response in progress');
}
const lateDecision = TD.applyEvent(answered, {
  type: 'hitl', interrupt_id: 'g2', state: 'approved', seq: 106,
});
assert('late decision cannot reopen a completed turn', lateDecision.status === 'done');
for (const event of [
  {type: 'hitl', tool: 'file_write', state: 'pending'},
  {type: 'tool_lifecycle', tool_name: 'file_write', inputs: 'updated payload'},
]) {
  const live = TD.applyEvent(narrated('legacy-action', 'Keep this visible'), event);
  assert('unidentified ' + event.type + ' cannot establish a destructive boundary',
    TD.textOf(live.parts) === 'Keep this visible');
}

// ── A stepped turn keeps later narration out of the answer ───────────
// Before the first tool, streamed text is the answer. From that tool on,
// each stretch is the live row until the next tool settles it, and the
// turn's end is what puts the final stretch in the answer.
var stepped = TD.applyEvent(narrated("t-step", "First I check the date."), {
  type: "tool_call", tool_name: "current_datetime", tool_call_id: "s1", seq: 1,
});
assert("the first narration stays in front of the tool",
  textParts(stepped).join("|") === "First I check the date." &&
  stepped.parts.map(function (p) { return p.type; }).join(",") === "text,tool");
stepped = TD.applyEvent(stepped, {
  type: "token", content: "Now I check the time again.", seq: 2,
});
assert("the next narration is its own stretch",
  textParts(stepped).join("|") === "First I check the date.|Now I check the time again.");
stepped = TD.applyEvent(stepped, {
  type: "tool_call", tool_name: "current_datetime", tool_call_id: "s2", seq: 3,
});
assert("the next tool keeps both narrations, in order",
  textParts(stepped).join("|") === "First I check the date.|Now I check the time again." &&
  stepped.parts.map(function (p) { return p.type; }).join(",") === "text,tool,text,tool");
stepped = TD.applyEvent(stepped, { type: "token", content: "It is Tuesday.", seq: 4 });
assert("the final stretch is the last part while the turn runs",
  textParts(stepped).join("|") === "First I check the date.|Now I check the time again.|It is Tuesday.");
var steppedDone = TD.applyEvent(stepped, {
  type: "turn_complete", content: "It is Tuesday.", seq: 5,
});
assert("the end puts the final stretch in the answer once",
  TD.textOf(steppedDone.parts) === "It is Tuesday." &&
  textParts(steppedDone).filter(function (t) { return t === "It is Tuesday."; }).length === 1);
assert("...and does not copy it into the earlier stretches",
  textParts(steppedDone).slice(0, -1).every(function (t) { return t.indexOf("It is Tuesday.") < 0; }));

// The checkpoint's answer is shorter than the stream. Merging it must not
// rewrite the narration the last tool already follows.
var storedFlow = [
  { type: "text", text: "First I check the date.", stretch: 0 },
  { type: "tool", name: "current_datetime", call_id: "s1", state: "done", result: "ok" },
  { type: "text", text: "Now I check the time again.", stretch: 1 },
  { type: "tool", name: "current_datetime", call_id: "s2", state: "done", result: "ok" },
];
var reloadedFlow = TD.mergeParts(storedFlow, TD.partsFromStream(
  "First I check the date.\n\nNow I check the time again.\n\nIt is Tuesday.",
  "It is Tuesday."
));
assert("reload keeps the answer after the last tool",
  reloadedFlow.map(function (p) { return p.type; }).join(",") === "text,tool,text,tool,text" &&
  reloadedFlow.filter(function (p) { return p.type === "text"; }).map(function (p) {
    return String(p.text || "").trim();
  }).join("|") === "First I check the date.|Now I check the time again.|It is Tuesday.");

// ── Reattach of a running stepped turn ──────────────────────────────
//
// A session switch hydrates the open row, then the journal replays from
// the cursor. The checkpoint's text is the stream so far, not the answer.
// Landing it in the answer region showed the stretch twice (the answer
// copy grew in jumps; sometimes the live row vanished instead).

var narr = "Let me look at the workspace first, then I will answer.";
var stretch = "sentence1 of the final answer. sentence2 of the final answer.";
var reattach = TD.applyEvent(TD.empty("t-re"), {
  type: "hydrate",
  turn_id: "t-re",
  open: true,
  rev: 4,
  content: stretch,
  parts: [
    { type: "reasoning", text: narr },
    { type: "tool", name: "file_list", call_id: "c1", state: "done", result: "ok" },
    { type: "text", text: stretch },
  ],
});
assert("an open stepped snapshot shows the stretch once",
  textParts(reattach).join("|") === stretch);
assert("...and not also in a side buffer",
  reattach.narrationLive === "");
assert("...and the turn is still streaming", reattach.status === "streaming");
assert("...and the narration stays in the thoughts",
  reattach.parts.some(function (p) {
    return p.type === "reasoning" && p.text === narr;
  }));

var glued = narr + "\n\n" + stretch;
var peeled = TD.applyEvent(TD.empty("t-peel"), {
  type: "hydrate",
  turn_id: "t-peel",
  open: true,
  rev: 4,
  content: glued,
  parts: [
    { type: "reasoning", text: narr },
    { type: "tool", name: "file_list", call_id: "c1", state: "done", result: "ok" },
    { type: "text", text: glued },
  ],
});
assert("a glued checkpoint peels the narration off the live stretch",
  textParts(peeled).join("|") === stretch && peeled.narrationLive === "");

var replayed = TD.applyEvent(reattach, {
  type: "token", content: "sentence1 of the final answer. ", seq: 20,
});
assert("a replayed chunk already in the stretch is not appended",
  textParts(replayed).join("|") === stretch && replayed.narrationLive === "");
var continued = TD.applyEvent(replayed, {
  type: "token", content: " sentence3 of the final answer.", seq: 21,
});
assert("a new chunk extends the live stretch only",
  textParts(continued).join("|") === stretch + " sentence3 of the final answer."
  && continued.narrationLive === "");

var behind = TD.applyEvent(continued, {
  type: "hydrate",
  turn_id: "t-re",
  open: true,
  rev: 5,
  content: stretch,
  parts: [
    { type: "reasoning", text: narr },
    { type: "tool", name: "file_list", call_id: "c1", state: "done", result: "ok" },
    { type: "text", text: stretch },
  ],
});
assert("a later shorter snapshot does not shrink the live stretch",
  textParts(behind).join("|") === textParts(continued).join("|"));

var plainOpen = TD.applyEvent(TD.empty("t-plain"), {
  type: "hydrate",
  turn_id: "t-plain",
  open: true,
  rev: 1,
  content: "a plain reply still streaming",
  parts: [{ type: "text", text: "a plain reply still streaming" }],
});
assert("a plain open reply stays in the answer",
  TD.textOf(plainOpen.parts) === "a plain reply still streaming"
  && plainOpen.status === "paused"
  && plainOpen.narrationLive === "");

if (fail) process.exit(1);
console.log("all ok");
