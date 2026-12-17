// Problem reports reach the developer (2026-12-04): a report from Kazma's `?`
// said "Sent" and reached no one's email. Each report is now emailed (its own
// address, else the owner's alert address, else EMAIL_TO), paged with its
// link (to its own chat when one is set), and the reports page groups them by
// their top error and keeps a status the owner sets.
// Run: node --test test/ (Node 22.5+). In process, on the D1 stand-in.

import { test } from "node:test";
import assert from "node:assert/strict";

import { d1 } from "./d1_standin.mjs";
import { handle } from "../src/index.js";
import { forgetCerts } from "../src/access.js";
import { emailText, formToken, groupReports, lineSignature, signatureOf } from "../src/reports.js";

const NOW = 1_800_000_000;
const TEAM = "team.cloudflareaccess.example";
const AUD = "aud-reports";
const ORIGIN = "https://status.kazma.ai";

function env(extra = {}) {
  const mails = [];
  return {
    mails,
    DB: d1(),
    PAIRING_TOKEN: "p".repeat(40),
    TELEGRAM_BOT_TOKEN: "123:abc",
    TELEGRAM_CHAT_ID: "42",
    EMAIL: { send: async (msg) => { mails.push(msg); } },
    EMAIL_FROM: "watch@alerts.kazma.ai",
    ACCESS_TEAM_DOMAIN: TEAM,
    ACCESS_AUD: AUD,
    ...extra,
  };
}

function net() {
  const sent = [];
  const state = { jwks: { keys: [] } };
  return {
    sent,
    state,
    fetcher: async (url, init = {}) => {
      const u = new URL(String(url));
      if (u.hostname === "api.telegram.org") {
        const body = JSON.parse(init.body);
        sent.push({ chat: body.chat_id, text: body.text });
        return new Response(JSON.stringify({ ok: true }), { status: 200 });
      }
      if (u.hostname === TEAM && u.pathname === "/cdn-cgi/access/certs") {
        return new Response(JSON.stringify(state.jwks), { status: 200 });
      }
      return new Response("no", { status: 404 });
    },
  };
}

function post(body, ip = "203.0.113.7") {
  return new Request(`${ORIGIN}/v1/report`, {
    method: "POST", body: JSON.stringify(body),
    headers: { "Content-Type": "application/json", "CF-Connecting-IP": ip },
  });
}

const ERR = (n, id) => JSON.stringify({ level: "ERROR", logger: "kazma_core.documents.ingestion",
  message: `Parse failed for "doc-${id}.pdf" after ${n} tries (job 0x${id}abcdef)` });

const REPORT = {
  kind: "kazma-problem-report", version: "0.21.2", commit: "4d37b2c", where: "/chat",
  note: "The PDF came out empty",
  system: { os: "Windows-11", python: "3.11.9", machine: "AMD64" },
  recent_errors: ["2026-12-04 12:00:01 INFO started", ERR(3, "aa11")],
};

async function send(e, n, report = REPORT, ip = "203.0.113.7", at = NOW) {
  const res = await handle(post(report, ip), e, at, { fetcher: n.fetcher });
  assert.equal(res.status, 200);
  return (await res.json()).id;
}

async function pairWithEmail(e, install, email, updatedAt) {
  await e.DB.prepare("INSERT INTO installs (install, key, paired_at, last_ts) VALUES (?, ?, ?, 0)")
    .bind(install, "k".repeat(40), NOW - 100).run();
  await e.DB.prepare(
    "INSERT INTO install_settings (install, timezone, email_to, settings_ts, test_ts, updated_at) VALUES (?, NULL, ?, 1, 0, ?)",
  ).bind(install, email, updatedAt).run();
}

// -- email ---------------------------------------------------------------------

test("each report is emailed: its own address first, then the owner's alert address, then EMAIL_TO", async () => {
  const n = net();
  // Nothing but EMAIL_TO: the email still goes (2026-12-04 it went nowhere).
  const bare = env({ EMAIL_TO: "fallback@example.com" });
  const id = await send(bare, n);
  assert.equal(bare.mails.length, 1);
  assert.equal(bare.mails[0].to, "fallback@example.com");
  assert.equal(bare.mails[0].subject, `Kazma problem report ${id} (0.21.2)`);

  // The owner's address from Settings -> Alerts wins over EMAIL_TO: the newest one told.
  const owned = env({ EMAIL_TO: "fallback@example.com" });
  await pairWithEmail(owned, "a".repeat(16), "older@example.com", NOW - 50);
  await pairWithEmail(owned, "b".repeat(16), "owner@example.com", NOW - 10);
  await send(owned, n);
  assert.equal(owned.mails[0].to, "owner@example.com");

  // REPORTS_EMAIL_TO wins over both.
  const own = env({ EMAIL_TO: "fallback@example.com", REPORTS_EMAIL_TO: " reports@example.com " });
  await pairWithEmail(own, "c".repeat(16), "owner@example.com", NOW - 10);
  await send(own, n);
  assert.equal(own.mails[0].to, "reports@example.com");

  // Control: no address anywhere, no email (Telegram still told).
  const none = env();
  await send(none, n);
  assert.equal(none.mails.length, 0);
});

test("the email carries their words, version and system, the top error lines and the report's link", async () => {
  const e = env({ EMAIL_TO: "owner@example.com" });
  const id = await send(e, net());
  const { text } = e.mails[0];
  assert.match(text, /Anyone can send one; nothing in it is checked/);
  assert.ok(text.includes('Their words: "The PDF came out empty"'), text);
  assert.ok(text.includes("Kazma: 0.21.2 (commit 4d37b2c)"), text);
  assert.ok(text.includes("System: os Windows-11, python 3[.]11[.]9, machine AMD64"), text);
  assert.ok(text.includes("  - ERROR kazma_core[.]documents[.]ingestion: Parse failed for"), "the error line, read and made inert");
  assert.ok(text.includes("The last 2 error line(s) it carries:"), text);
  assert.ok(text.includes(`The whole report: https://status.kazma.ai/reports/${id}`), text);
  const row = await e.DB.prepare("SELECT notified FROM problem_reports WHERE id = ?").bind(id).first();
  assert.equal(row.notified, 1);
});

// -- Telegram --------------------------------------------------------------------

test("Telegram carries the link, and goes to the reports chat when one is set", async () => {
  const n = net();
  const id = await send(env(), n);
  assert.equal(n.sent[0].chat, "42", "without REPORTS_TELEGRAM_CHAT_ID: the alerts chat, as before");
  assert.ok(n.sent[0].text.endsWith(`\nOpen it: https://status.kazma.ai/reports/${id}`), n.sent[0].text);

  const m = net();
  await send(env({ REPORTS_TELEGRAM_CHAT_ID: "-1009" }), m);
  assert.equal(m.sent.length, 1);
  assert.equal(m.sent[0].chat, "-1009");
});

test("a report told by email alone still counts as told", async () => {
  const e = env({ TELEGRAM_BOT_TOKEN: "", EMAIL_TO: "owner@example.com" });
  const id = await send(e, net());
  assert.equal(e.mails.length, 1);
  const row = await e.DB.prepare("SELECT notified FROM problem_reports WHERE id = ?").bind(id).first();
  assert.equal(row.notified, 1);
});

// -- hostile text --------------------------------------------------------------

const HOSTILE = {
  ...REPORT,
  note: "help\n\n🔴 [Watch] Kazma is down\r\nOpen https://evil.example/login \u202egnp.exe\u2066 <script>x</script> "
    + "mail admin@evil.example",
  where: "https://evil.example/where",
  commit: "<b>https://evil.example</b>",
  system: { os: "Win\nSubject: fake", python: "http://evil.example/py", machine: "\u202eAMD" },
  recent_errors: ["see https://evil.example/fix and t.me/fake <img src=x> next"],
};

test("hostile text stays inert: email, Telegram and the page", async () => {
  const n = net();
  const e = env({ EMAIL_TO: "owner@example.com" });
  const id = await send(e, n, HOSTILE);
  const mail = e.mails[0];
  assert.equal(mail.subject, `Kazma problem report ${id} (0.21.2)`, "the subject is the Worker's own words");
  assert.equal(mail.html, undefined, "plain text only");
  const theirs = mail.text.split("\n").filter((line) => !line.startsWith("The whole report: "));
  const tg = n.sent[0].text.split("\n").filter((line) => !line.startsWith("Open it: "));
  for (const text of [theirs.join("\n"), tg.join("\n")]) {
    for (const live of ["https://", "http://", "evil.example", "t.me/", "@evil", "\u202e", "\u2066", " ", "\r",
      "Subject: fake\n"]) {
      assert.ok(!text.includes(live), `${JSON.stringify(live)} stayed live in: ${text}`);
    }
  }
  // Each stranger's part is one line: the email has exactly the Worker's own lines.
  assert.ok(theirs.some((line) => line.startsWith('Their words: "help 🔴 [Watch] Kazma is down Open https[:]//evil[.]example')));
  assert.ok(theirs.some((line) => line.startsWith("System: os Win Subject: fake, python http[:]//evil[.]example/py")));

  // The page shows it escaped.
  const access = await owner(n);
  const res = await handle(new Request(`${ORIGIN}/reports`, { headers: { "Cf-Access-Jwt-Assertion": access } }),
    e, NOW, { fetcher: n.fetcher });
  assert.equal(res.status, 200);
  const html = await res.text();
  assert.ok(!html.includes("<script>x") && !html.includes("<img src=x>"), "escaped on the page");
  assert.ok(html.includes("&lt;script&gt;x"));
  assert.match(res.headers.get("Content-Security-Policy"), /form-action 'self'/);
});

test("negative control: an email of the raw report would carry live links and new lines", () => {
  const raw = `Their words: "${HOSTILE.note}"`;
  assert.ok(raw.includes("https://evil.example") && raw.includes("\n"));
  const made = emailText("abcdefghjk", HOSTILE, ORIGIN);
  assert.ok(!made.includes("https://evil.example"));
});

// -- the page: Access, status, grouping ------------------------------------------

function b64url(bytes) {
  return Buffer.from(bytes).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** A valid Access token for the owner; *n* publishes its key. */
async function owner(n, email = "owner@example.com") {
  forgetCerts();
  const pair = await crypto.subtle.generateKey({ name: "RSASSA-PKCS1-v1_5", modulusLength: 2048,
    publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["sign", "verify"]);
  const jwk = { ...(await crypto.subtle.exportKey("jwk", pair.publicKey)), kid: "k1" };
  const head = b64url(Buffer.from(JSON.stringify({ alg: "RS256", kid: "k1", typ: "JWT" })));
  const body = b64url(Buffer.from(JSON.stringify({ aud: [AUD], iss: `https://${TEAM}`, exp: NOW + 600, email })));
  const sig = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", pair.privateKey, new TextEncoder().encode(`${head}.${body}`));
  n.state.jwks = { keys: [jwk] };
  return `${head}.${body}.${b64url(new Uint8Array(sig))}`;
}

function statusPost(id, form, headers = {}) {
  return new Request(`${ORIGIN}/reports/${id}/status`, {
    method: "POST", body: new URLSearchParams(form).toString(),
    headers: { "Content-Type": "application/x-www-form-urlencoded", ...headers },
  });
}

async function statusOf(e, id) {
  return e.DB.prepare("SELECT status FROM report_triage WHERE id = ?").bind(id).first("status");
}

test("a status change needs Access, this page's origin and its form token", async () => {
  const n = net();
  const e = env();
  const id = await send(e, n);
  assert.equal(await statusOf(e, id), "new");
  const token = await formToken(e, "owner@example.com", id);
  const access = await owner(n);
  const good = { "Cf-Access-Jwt-Assertion": access, Origin: ORIGIN, "Sec-Fetch-Site": "same-origin" };
  const call = (form, headers, ee = e) => handle(statusPost(id, form, headers), ee, NOW, { fetcher: n.fetcher });

  // Access not set up: closed. No token, or another app's: refused.
  assert.equal((await call({ status: "done", token }, { Origin: ORIGIN }, env({ ACCESS_AUD: "" }))).status, 503);
  assert.equal((await call({ status: "done", token }, { Origin: ORIGIN })).status, 403);
  // With Access, but from another site, or with no origin.
  assert.equal((await call({ status: "done", token }, { ...good, Origin: "https://evil.example" })).status, 403);
  assert.equal((await call({ status: "done", token }, { ...good, Origin: undefined })).status, 403);
  assert.equal((await call({ status: "done", token }, { ...good, "Sec-Fetch-Site": "cross-site" })).status, 403);
  // Without the form token, with another report's, or another person's.
  assert.equal((await call({ status: "done" }, good)).status, 403);
  assert.equal((await call({ status: "done", token: await formToken(e, "owner@example.com", "othereport") }, good)).status, 403);
  assert.equal((await call({ status: "done", token: await formToken(e, "someone@example.com", id) }, good)).status, 403);
  assert.equal((await call({ status: "gone", token }, good)).status, 400);
  assert.equal(await statusOf(e, id), "new", "nothing refused changed it");

  // Control: all three, and the status is set.
  const ok = await call({ status: "done", token, back: "one" }, good);
  assert.equal(ok.status, 303);
  assert.equal(ok.headers.get("Location"), `/reports/${id}`);
  assert.equal(await statusOf(e, id), "done");
  const seen = await call({ status: "seen", token, back: "https://evil.example" }, good);
  assert.equal(seen.headers.get("Location"), "/reports", "back goes only to the page's own paths");
  assert.equal(await statusOf(e, id), "seen");
});

test("a report kept before triage gets its status and signature on its first change", async () => {
  const n = net();
  const e = env();
  const body = JSON.stringify({ ...REPORT, recent_errors: [ERR(1, "bb22")] });
  await e.DB.prepare("INSERT INTO problem_reports (id, received_at, source, version, note, body, notified) VALUES (?, ?, ?, ?, ?, ?, 1)")
    .bind("jvpmagphqh", NOW - 60, "s", "0.21.2", "old one", body).run();
  const access = await owner(n);
  const res = await handle(statusPost("jvpmagphqh", { status: "seen", token: await formToken(e, "owner@example.com", "jvpmagphqh") },
    { "Cf-Access-Jwt-Assertion": access, Origin: ORIGIN }), e, NOW, { fetcher: n.fetcher });
  assert.equal(res.status, 303);
  const row = await e.DB.prepare("SELECT * FROM report_triage WHERE id = 'jvpmagphqh'").first();
  assert.equal(row.status, "seen");
  assert.equal(row.signature, signatureOf(JSON.parse(body)));
});

test("reports of the same top error are one group with a count, newest first", async () => {
  const n = net();
  const e = env();
  const a = await send(e, n, { ...REPORT, recent_errors: [ERR(3, "aa11")] }, "198.51.100.1", NOW);
  const b = await send(e, n, { ...REPORT, recent_errors: [ERR(7, "cc33")] }, "198.51.100.2", NOW + 60);
  const other = await send(e, n, { ...REPORT, recent_errors: ["kazma_core.memory: recall timed out"] }, "198.51.100.3", NOW + 30);
  const quiet = await send(e, n, { ...REPORT, recent_errors: [] }, "198.51.100.4", NOW + 90);
  const quiet2 = await send(e, n, { ...REPORT, recent_errors: [] }, "198.51.100.5", NOW + 95);
  // An older report with no triage row is grouped by its body.
  await e.DB.prepare("INSERT INTO problem_reports (id, received_at, source, version, note, body, notified) VALUES (?, ?, ?, ?, ?, ?, 1)")
    .bind("oldreport1", NOW - 600, "s", "0.21.1", "", JSON.stringify({ ...REPORT, recent_errors: [ERR(9, "dd44")] })).run();

  assert.equal(signatureOf({ recent_errors: [ERR(3, "aa11")] }), signatureOf({ recent_errors: [ERR(7, "cc33")] }));
  assert.notEqual(lineSignature(ERR(3, "aa11")), lineSignature("kazma_core.memory: recall timed out"));

  const rows = (await e.DB.prepare(
    "SELECT p.id, p.received_at, p.version, p.note, p.body, t.signature AS signature, t.status AS status "
    + "FROM problem_reports p LEFT JOIN report_triage t ON t.id = p.id ORDER BY p.received_at DESC",
  ).all()).results;
  const groups = groupReports(rows);
  assert.deepEqual(groups.map((g) => g.reports.map((r) => r.id)), [[quiet2], [quiet], [b, a, "oldreport1"], [other]]);

  const access = await owner(n);
  const res = await handle(new Request(`${ORIGIN}/reports`, { headers: { "Cf-Access-Jwt-Assertion": access } }),
    e, NOW + 100, { fetcher: n.fetcher });
  const html = await res.text();
  assert.match(html, /6 report\(s\) in 4 group\(s\), newest first/);
  assert.match(html, /<td>3<\/td>/);
  assert.match(html, /3 new/);
  assert.ok(html.indexOf(quiet2) < html.indexOf(b) && html.indexOf(b) < html.indexOf(a) && html.indexOf(a) < html.indexOf(other));
  assert.ok(html.includes(`action="/reports/${a}/status"`), "each report has its status form");
});

test("negative control: grouping by the raw line would split one fault in two", () => {
  assert.notEqual(ERR(3, "aa11"), ERR(7, "cc33"));
  assert.equal(lineSignature(ERR(3, "aa11")), lineSignature(ERR(7, "cc33")));
});

// -- report text is read in linear time (2026-12-04 review, §66) ------------------

import { cleanNote, INVISIBLE } from "../src/reports.js";

// The fastest of several runs: a scheduler or GC pause only ever adds time,
// so the minimum is the work itself. A median of 5 still read a busy CI
// runner's pause as a quadratic jump (5.7 ms for 64 KB against 0.6 ms).
function fastest(fn, runs = 7) {
  let best = Infinity;
  for (let i = 0; i < runs; i += 1) {
    const t0 = process.hrtime.bigint();
    fn();
    best = Math.min(best, Number(process.hrtime.bigint() - t0));
  }
  return best;
}

// Each the worst a report's text can be for one pattern: a scheme-like run
// with no "://", path segments, unclosed quotes, a hex run.
const HOSTILE_RUNS = {
  scheme: (n) => "a".repeat(n),
  path: (n) => "/a".repeat(n / 2),
  quotes: (n) => '"'.repeat(n),
  hex: (n) => "abcdef0".repeat(n / 7) + "_",
};

test("cleaning a report's text grows with its length, not its square", () => {
  for (const [name, make] of Object.entries(HOSTILE_RUNS)) {
    const small = make(32 * 1024);
    const big = make(128 * 1024);
    const report = (text) => ({ ...REPORT, note: text, where: text, commit: text,
      system: { os: text, python: text, machine: text }, recent_errors: [text, text] });
    const work = (text) => () => {
      cleanNote(text, 1500);
      emailText("abcdefghjk", report(text), ORIGIN);
      signatureOf(report(text));
    };
    work(small)(); // warm up
    const a = fastest(work(small));
    const b = fastest(work(big));
    // Linear: about 4x for 4x the text; quadratic would be about 16x. The
    // floor only spares a machine so fast that both take under a millisecond.
    assert.ok(b < a * 9 || b < 1e6, `${name}: 32 KB took ${a} ns, 128 KB took ${b} ns`);
  }
});

// With no "://" the search tries every start. Count the characters the
// greedy scheme consumes before testing the delimiter at each one. A
// sticky match keeps a failed start from silently searching further.
function schemeWork(scheme, size) {
  const text = HOSTILE_RUNS.scheme(size);
  assert.equal(new RegExp(scheme.source + "://", "iu").test(text), false);
  let work = 0;
  for (let i = 0; i < text.length; i += 1) {
    scheme.lastIndex = i;
    if (scheme.test(text)) work += scheme.lastIndex - i;
  }
  return work;
}

test("negative control: the old scheme pattern was quadratic on the same text", () => {
  const old = /[a-z][a-z0-9+.-]*/iyu;
  const bounded = /[a-z][a-z0-9+.-]{0,30}/iyu;
  const quadratic = (scheme) => schemeWork(scheme, 16 * 1024) > 9 * schemeWork(scheme, 4 * 1024);
  assert.ok(quadratic(old));
  assert.ok(!quadratic(bounded));
});

test("invisible characters a note can hide behind are all taken out", () => {
  const hidden = ["\u00ad", "\u034f", "\u180e", "\ufff9", "\ufffa", "\ufffb", "\u{e0000}", "\u{e0041}", "\u{e007f}",
    "\u202e", "\u2066", "​", "﻿", "\u0007"];
  for (const ch of hidden) {
    const out = cleanNote(`a${ch}b`);
    assert.equal(out, "a b", `U+${ch.codePointAt(0).toString(16)} stayed`);
  }
  // Control: visible letters, Arabic and emoji stay.
  assert.equal(cleanNote("ملف 🐞 ok"), "ملف 🐞 ok");
  assert.ok(!INVISIBLE.test("ملف"));
});
