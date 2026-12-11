// Problem reports (Kazma REMAINING 3.1): the private inbox Kazma's `?`, `kazma
// report` and `/report` send to by default (kazma_core.support.problem_report).
//
//   POST /v1/report      open (any Kazma install sends here): at most
//                        REPORT_MAX bytes of JSON of kind kazma-problem-report;
//                        PER_SOURCE_HOUR from one address an hour, PER_DAY in
//                        all. Stored in D1; the owner is told on Kazma Watch's
//                        channels (at most NOTIFY_PER_DAY a day).
//   GET  /reports        the owner's list, behind Cloudflare Access (and the
//   GET  /reports/<id>   Worker's own check of its token, access.js): reports
//                        with the same top error grouped, newest first, each
//                        new / seen / done.
//   POST /reports/<id>/status  the owner sets a report's status from the page:
//                        Access, the same origin and the page's own form token.
//
// Each report reaches the owner (2026-12-04: one was "Sent" and reached no
// one's email): an email to REPORTS_EMAIL_TO, else the address Kazma's
// Settings -> Alerts gave Kazma Watch (watch_settings.ownerSettings), else
// EMAIL_TO; and Telegram to REPORTS_TELEGRAM_CHAT_ID, else TELEGRAM_CHAT_ID.
// Both carry the link to the report's page.
//
// A sender's address is kept only as an HMAC (the pairing token as key), to
// count; a report is kept KEEP_S, then deleted by the minute run.
//
// The inbox is open, so what it pages is a stranger's text (2026-11-15): a
// version with line breaks and a note with its own lines, links and
// direction marks made a page that read like Kazma Watch's own alerts. Now a
// version must be a version (VERSION_RE), the note is made one plain line
// (control, direction and invisible characters out, links made inert, cut),
// and the page says it is a report someone sent (pagerText).

import { checkAccess } from "./access.js";
import { pageChannels } from "./alerts.js";
import { json, readBody } from "./http.js";
import { Store } from "./store.js";
import { ownerSettings } from "./watch_settings.js";

export const REPORT_MAX = 64 * 1024;
export const PER_SOURCE_HOUR = 5;
export const PER_DAY = 300;
export const NOTIFY_PER_DAY = 30;
export const KEEP_S = 180 * 86400;
const KIND = "kazma-problem-report";
const ID_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789";
// A version as Kazma writes one: MAJOR.MINOR.PATCH, at most a pre-release tag
// and a local build mark (0.21.2, 0.22.0rc1, 0.21.2+g4d37b2c).
export const VERSION_RE = /^\d{1,4}\.\d{1,4}\.\d{1,4}(?:(?:a|b|rc|\.dev|\.post)\d{1,4})?(?:\+[0-9A-Za-z.]{1,40})?$/;
// How much of a note a page carries.
export const PAGE_NOTE_CHARS = 160;
// Control characters (C0, DEL, C1), the soft hyphen, the combining grapheme
// joiner, the Arabic letter mark, the Mongolian vowel separator, zero-width
// and direction marks, the line and paragraph separators, embeddings and
// overrides, isolates, the word joiner's block, the byte-order mark, the
// interlinear annotation marks and the tag characters (2026-12-04 review).
export const INVISIBLE = /[\u0000-\u001f\u007f-\u009f\u00ad\u034f\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb\u{e0000}-\u{e007f}]/gu;

/**
 * A stranger's note made safe to page: one plain line with no control,
 * direction or invisible character, every link inert (a scheme's "://" and
 * each dot between letters or digits bracketed, "@" written out), cut at
 * ``max`` characters.
 */
export function cleanNote(value, max = PAGE_NOTE_CHARS) {
  // Folded to one line (linear), then cut to twice what is kept before the
  // link patterns run: a report's 64 KB line once cost a second of CPU in
  // the scheme pattern (2026-12-04 review, §66). Each character in gives
  // at least one out, so nothing past the cut could have been shown.
  const text = String(value ?? "")
    .replace(INVISIBLE, " ")
    .replace(/\s+/gu, " ")
    .trim()
    .slice(0, max * 2)
    .replace(/([a-z][a-z0-9+.-]{0,30}):\/\//giu, "$1[:]//")
    .replace(/([\p{L}\p{N}])\.(?=[\p{L}\p{N}])/gu, "$1[.]")
    .replace(/@/g, "(at)");
  return text.length > max ? `${text.slice(0, max - 1).trimEnd()}…` : text;
}

/**
 * The page for report *id*: plainly a report someone sent, their words
 * quoted, then the link to it on the reports page (*base*: this Worker's own
 * origin; the id is the Worker's own, so the link is the only live one).
 */
export function pagerText(id, version, note, base = "") {
  const text = `🐞 Problem report ${id}: someone sent a report to the inbox, saying it is from Kazma ${version}. ` +
    "Anyone can send one; nothing in it is checked.\n" +
    `Their words: "${cleanNote(note) || "(no words)"}"`;
  return base ? `${text}\nOpen it: ${reportLink(base, id)}` : text;
}

/** The report's page on this Worker. */
export function reportLink(base, id) {
  return `${String(base).replace(/\/+$/, "")}/reports/${id}`;
}

// How much of each part an email carries.
export const EMAIL_NOTE_CHARS = 1500;
export const EMAIL_ERROR_LINES = 5;
const EMAIL_LINE_CHARS = 300;

/** A log line as a person reads it: Kazma's JSON line as "LEVEL logger:
 * message" (its first line), any other line as it is. */
export function readableLine(line) {
  const text = String(line ?? "");
  try {
    const obj = JSON.parse(text);
    if (obj && typeof obj === "object" && !Array.isArray(obj)) {
      const message = String(obj.message ?? obj.msg ?? "").split("\n")[0];
      return `${String(obj.level ?? "")} ${String(obj.logger ?? obj.name ?? "")}: ${message}`.trim();
    }
  } catch { /* a plain line */ }
  return text;
}

/** The email's subject: Kazma problem report <id> (<version>). */
export function emailSubjectFor(id, version) {
  return `Kazma problem report ${id} (${version})`;
}

/**
 * The email for report *id* (*report*: as sent and checked by invalid()).
 * Plain text, every stranger's part cleaned as cleanNote does (one line, no
 * control or direction mark, links and addresses inert); the only live link
 * is the report's own page.
 */
export function emailText(id, report, base) {
  const system = report && typeof report.system === "object" && report.system ? report.system : {};
  const sys = ["os", "python", "machine"]
    .map((k) => (typeof system[k] === "string" && system[k] ? `${k} ${cleanNote(system[k], 80)}` : ""))
    .filter(Boolean).join(", ");
  const errors = (Array.isArray(report.recent_errors) ? report.recent_errors : [])
    .filter((line) => typeof line === "string")
    .slice(-EMAIL_ERROR_LINES)
    .map((line) => `  - ${cleanNote(readableLine(line), EMAIL_LINE_CHARS)}`);
  const where = typeof report.where === "string" ? cleanNote(report.where, 80) : "";
  return [
    `Someone sent problem report ${id} to Kazma's inbox. Anyone can send one; nothing in it is checked, ` +
      "and every part of it below is their text, with links made inert.",
    "",
    `Their words: "${cleanNote(report.note, EMAIL_NOTE_CHARS) || "(no words)"}"`,
    "",
    `Kazma: ${report.version}` + (typeof report.commit === "string" && report.commit
      ? ` (commit ${cleanNote(report.commit, 40)})` : ""),
    `System: ${sys || "(not given)"}`,
    `Asked from: ${where || "(not given)"}`,
    "",
    errors.length ? `The last ${errors.length} error line(s) it carries:` : "It carries no error lines.",
    ...errors,
    "",
    `The whole report: ${reportLink(base, id)}`,
    "(behind Cloudflare Access; mark it seen or done there.)",
  ].join("\n");
}

// -- the top error's signature: reports of one fault grouped ----------------

export const SIGNATURE_CHARS = 160;
// How much of a line its signature reads: the patterns below run on at most
// this, whatever the line's length (§66).
const SIGNATURE_READ = 1000;

/** One log line as its signature: logger and message, numbers, ids, quoted
 * text and paths written alike, so the same fault gives the same text. */
export function lineSignature(line) {
  let text = String(line ?? "");
  try {
    const obj = JSON.parse(text);
    if (obj && typeof obj === "object" && !Array.isArray(obj)) {
      const message = String(obj.message ?? obj.msg ?? "").split("\n")[0];
      text = `${String(obj.logger ?? obj.name ?? "")}: ${message}`;
    }
  } catch { /* a plain line */ }
  text = text
    .slice(0, SIGNATURE_READ)
    .replace(INVISIBLE, " ")
    .replace(/^\s*\d{4}-\d\d-\d\d[T ][\d:.,]+\S*\s*/u, "")
    .replace(/"[^"\n]{0,400}"|'[^'\n]{0,400}'/g, "…")
    .replace(/(?:[A-Za-z]:)?(?:[\\/~][\w.-]{1,100}){2,}/g, "<path>")
    .replace(/\b(?:0x)?[0-9a-f]{6,}\b/gi, "#")
    .replace(/\d+/g, "0")
    .replace(/\s+/g, " ")
    .trim();
  return text.length > SIGNATURE_CHARS ? text.slice(0, SIGNATURE_CHARS) : text;
}

/** The report's top error (its newest error line that says something) as a
 * signature, or "" when it carries none. */
export function signatureOf(report) {
  const lines = Array.isArray(report && report.recent_errors) ? report.recent_errors : [];
  for (let i = lines.length - 1; i >= 0; i -= 1) {
    if (typeof lines[i] !== "string") continue;
    const sig = lineSignature(lines[i]);
    if (sig && !/^traceback \(most recent call last\):?$/i.test(sig)) return sig;
  }
  return "";
}

async function readCapped(request, max) {
  const declared = Number(request.headers.get("Content-Length") || "0");
  if (declared > max) return null;
  const raw = await request.arrayBuffer();
  return raw.byteLength > max ? null : new TextDecoder().decode(raw);
}

async function sourceOf(request, env) {
  const address = request.headers.get("CF-Connecting-IP") || "unknown";
  const key = new TextEncoder().encode(String(env.PAIRING_TOKEN || "kazma-reports"));
  const hmacKey = await crypto.subtle.importKey("raw", key, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", hmacKey, new TextEncoder().encode(address)));
  return [...mac.slice(0, 12)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

const ID_LENGTH = 10;
// The largest multiple of the alphabet's size a byte can hold: a byte at or
// above it is drawn again, or `b % 31` would favour the first eight letters.
const ID_BYTE_LIMIT = 256 - (256 % ID_ALPHABET.length);

/** A report id: ten letters, each equally likely. */
export function newId(randomBytes = (n) => crypto.getRandomValues(new Uint8Array(n))) {
  let id = "";
  while (id.length < ID_LENGTH) {
    for (const b of randomBytes(16)) {
      if (b < ID_BYTE_LIMIT && id.length < ID_LENGTH) id += ID_ALPHABET[b % ID_ALPHABET.length];
    }
  }
  return id;
}

/** Why *report* is not a problem report Kazma makes, or "". */
export function invalid(report) {
  if (!report || typeof report !== "object" || Array.isArray(report)) return "not_an_object";
  if (report.kind !== KIND) return "wrong_kind";
  if (typeof report.version !== "string" || report.version.length > 40 || !VERSION_RE.test(report.version)) {
    return "bad_version";
  }
  if (typeof report.note !== "string" || report.note.length > 4000) return "bad_note";
  return "";
}

export async function handleReport(request, env, now, deps = {}) {
  const text = await readCapped(request, REPORT_MAX);
  if (text === null) return json({ error: "too_large" }, 413);
  let report;
  try {
    report = JSON.parse(text);
  } catch {
    return json({ error: "not_json" }, 400);
  }
  const why = invalid(report);
  if (why) return json({ error: why }, 400);
  const db = env.DB;
  const source = await sourceOf(request, env);
  const fromSource = await db.prepare(
    "SELECT COUNT(*) AS n FROM problem_reports WHERE source = ? AND received_at > ?",
  ).bind(source, now - 3600).first("n");
  if (Number(fromSource) >= PER_SOURCE_HOUR) return json({ error: "too_many_from_you" }, 429);
  const today = await db.prepare("SELECT COUNT(*) AS n FROM problem_reports WHERE received_at > ?")
    .bind(now - 86400).first("n");
  if (Number(today) >= PER_DAY) return json({ error: "inbox_full_today" }, 429);
  const id = newId();
  const note = report.note.slice(0, 4000);
  await db.batch([
    db.prepare(
      "INSERT INTO problem_reports (id, received_at, source, version, note, body, notified) VALUES (?, ?, ?, ?, ?, ?, 0)",
    ).bind(id, now, source, report.version, note, text),
    db.prepare("INSERT INTO report_triage (id, signature, status, status_at) VALUES (?, ?, 'new', ?)")
      .bind(id, signatureOf(report), now),
  ]);
  const notified = await db.prepare(
    "SELECT COUNT(*) AS n FROM problem_reports WHERE notified = 1 AND received_at > ?",
  ).bind(now - 86400).first("n");
  if (Number(notified) < NOTIFY_PER_DAY) {
    const sent = await tellOwner(env, id, report, note, new URL(request.url).origin, now, deps)
      .catch(() => false);
    if (sent) await db.prepare("UPDATE problem_reports SET notified = 1 WHERE id = ?").bind(id).run();
  }
  return json({ ok: true, id });
}

/**
 * Where a report's email goes: REPORTS_EMAIL_TO, else the owner's alert
 * address (the newest a watched install gave, watch_settings.ownerSettings),
 * else "" (pageChannels then takes EMAIL_TO).
 */
export async function reportsEmailTo(env) {
  const own = String(env.REPORTS_EMAIL_TO || "").trim();
  if (own) return own;
  const store = new Store(env.DB);
  const told = await ownerSettings(store, await store.listInstalls());
  return String(told.email_to || "").trim();
}

/** Tell the owner of report *id* on every channel; true when one took it. */
async function tellOwner(env, id, report, note, base, now, deps) {
  const sent = await pageChannels(env, pagerText(id, report.version, note, base), now, {
    fetcher: deps.fetcher || fetch,
    emailTo: await reportsEmailTo(env),
    emailText: emailText(id, report, base),
    subject: emailSubjectFor(id, report.version),
    chatId: String(env.REPORTS_TELEGRAM_CHAT_ID || "").trim() || null,
  });
  return sent.telegram === true || sent.email === true;
}

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function htmlPage(title, body) {
  return new Response(`<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>${esc(title)}</title>
<style>body{font-family:system-ui,sans-serif;margin:16px;max-width:1100px}table{border-collapse:collapse;width:100%}
td,th{border-bottom:1px solid #ccc;padding:6px;text-align:start;vertical-align:top}tr.done{opacity:.55}
ul{margin:4px 0;padding-inline-start:18px}form.status{display:inline;margin-inline-start:8px}button{font-size:12px}pre{white-space:pre-wrap;word-break:break-word;background:#f4f4f4;padding:12px}
@media (prefers-color-scheme: dark){body{background:#111;color:#eee}pre{background:#222}td,th{border-color:#444}a{color:#8ab4ff}}</style>
</head><body>${body}</body></html>`, {
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": "no-store",
      "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'",
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
    },
  });
}

export const STATUSES = ["new", "seen", "done"];
// How many reports the page reads (newest first) before grouping them.
export const PAGE_REPORTS = 500;
const LINKS_PER_GROUP = 12;

async function accessOr(request, env, now, deps) {
  const access = await checkAccess(request, env, { fetcher: deps.fetcher || fetch, now: now * 1000 });
  if (access.ok) return { access };
  return {
    response: new Response(access.status === 503 ? "The reports page is not set up." : "Forbidden.", {
      status: access.status, headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" },
    }),
  };
}

async function formKey(env) {
  const secret = String(env.PAIRING_TOKEN || "");
  if (!secret) return null;
  return crypto.subtle.importKey("raw", new TextEncoder().encode(`reports-form|${secret}`),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
}

/**
 * The status form's token for report *id*, for the Access identity *who*:
 * an HMAC keyed by the pairing token, so a page on another site cannot
 * write one. "" when the Worker has no pairing token (the form is then not
 * offered, and every change is refused).
 */
export async function formToken(env, who, id) {
  const key = await formKey(env);
  if (!key) return "";
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", key,
    new TextEncoder().encode(`${String(who || "")}|${id}`)));
  return [...mac].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function sameString(a, b) {
  const x = String(a);
  const y = String(b);
  if (x.length !== y.length) return false;
  let diff = 0;
  for (let i = 0; i < x.length; i += 1) diff |= x.charCodeAt(i) ^ y.charCodeAt(i);
  return diff === 0;
}

function plain(text, status) {
  return new Response(text, {
    status, headers: { "Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store" },
  });
}

/**
 * POST /reports/<id>/status: the owner sets a report's status (new, seen,
 * done). Refused unless Access lets the request in, it comes from this
 * Worker's own page (Origin, and Sec-Fetch-Site when the browser sends it),
 * and it carries the page's form token for this report and this person.
 */
export async function handleReportStatus(request, env, now, deps = {}) {
  const gate = await accessOr(request, env, now, deps);
  if (gate.response) return gate.response;
  const url = new URL(request.url);
  const m = url.pathname.match(/^\/reports\/([a-z0-9]{6,20})\/status$/);
  if (!m) return plain("No such report.", 404);
  const id = m[1];
  if (request.headers.get("Origin") !== url.origin) return plain("Refused: not from the reports page.", 403);
  const site = request.headers.get("Sec-Fetch-Site");
  if (site && site !== "same-origin") return plain("Refused: not from the reports page.", 403);
  const raw = await readBody(request);
  if (!raw) return plain("Too large.", 413);
  const form = new URLSearchParams(new TextDecoder().decode(raw));
  const status = form.get("status") || "";
  if (!STATUSES.includes(status)) return plain("Unknown status.", 400);
  const expected = await formToken(env, gate.access.email, id);
  if (!expected || !sameString(form.get("token") || "", expected)) {
    return plain("Refused: the form is not this page's.", 403);
  }
  const row = await env.DB.prepare("SELECT body FROM problem_reports WHERE id = ?").bind(id).first();
  if (!row) return plain("No such report.", 404);
  // A report kept before triage existed has no row yet: its signature is
  // read from its body here, as the list does.
  await env.DB.prepare(
    "INSERT INTO report_triage (id, signature, status, status_at) VALUES (?, ?, ?, ?) "
    + "ON CONFLICT(id) DO UPDATE SET status = excluded.status, status_at = excluded.status_at",
  ).bind(id, signatureOfBody(row.body), status, now).run();
  const back = form.get("back") === "one" ? `/reports/${id}` : "/reports";
  return new Response(null, { status: 303, headers: { Location: back, "Cache-Control": "no-store" } });
}

function signatureOfBody(body) {
  try {
    return signatureOf(JSON.parse(body));
  } catch {
    return "";
  }
}

async function statusForm(env, who, id, current, back) {
  const token = await formToken(env, who, id);
  if (!token) return "";
  const buttons = STATUSES.filter((s) => s !== current)
    .map((s) => `<button type="submit" name="status" value="${s}">Mark ${s}</button>`).join(" ");
  return `<form method="post" action="/reports/${esc(id)}/status" class="status">
<input type="hidden" name="token" value="${esc(token)}"><input type="hidden" name="back" value="${back}">${buttons}</form>`;
}

function when(at) {
  return new Date(at * 1000).toISOString().slice(0, 16).replace("T", " ");
}

/**
 * The page's reports grouped by their top error (one group per signature;
 * a report with no error line is a group of its own), each group's reports
 * newest first and the groups by their newest report.
 */
export function groupReports(rows) {
  const groups = new Map();
  for (const r of rows) {
    const sig = r.signature === null || r.signature === undefined ? signatureOfBody(r.body) : r.signature;
    const key = sig ? `s:${sig}` : `r:${r.id}`;
    if (!groups.has(key)) groups.set(key, { signature: sig, reports: [] });
    groups.get(key).reports.push({ ...r, status: STATUSES.includes(r.status) ? r.status : "new" });
  }
  const out = [...groups.values()];
  for (const g of out) g.reports.sort((a, b) => b.received_at - a.received_at);
  out.sort((a, b) => b.reports[0].received_at - a.reports[0].received_at);
  return out;
}

export async function handleReportsPage(request, env, now, deps = {}) {
  const gate = await accessOr(request, env, now, deps);
  if (gate.response) return gate.response;
  const who = gate.access.email;
  const path = new URL(request.url).pathname;
  const one = path.match(/^\/reports\/([a-z0-9]{6,20})$/);
  if (one) {
    const row = await env.DB.prepare(
      "SELECT p.*, t.status AS status FROM problem_reports p LEFT JOIN report_triage t ON t.id = p.id WHERE p.id = ?",
    ).bind(one[1]).first();
    if (!row) return new Response("No such report.", { status: 404 });
    let pretty = row.body;
    try { pretty = JSON.stringify(JSON.parse(row.body), null, 2); } catch { /* shown as received */ }
    const status = STATUSES.includes(row.status) ? row.status : "new";
    return htmlPage(`Report ${row.id}`, `<p><a href="/reports">All reports</a></p><h1>Report ${esc(row.id)}</h1>
<p>${esc(new Date(row.received_at * 1000).toISOString())} · Kazma ${esc(row.version)} · <b>${status}</b></p>
${await statusForm(env, who, row.id, status, "one")}
<p>Anyone can send a report; nothing in it is checked.</p><pre>${esc(pretty)}</pre>`);
  }
  const rows = (await env.DB.prepare(
    // The body only where a report has no triage row (its group read from it).
    "SELECT p.id, p.received_at, p.version, p.note, CASE WHEN t.id IS NULL THEN p.body END AS body, "
    + "t.signature AS signature, t.status AS status "
    + "FROM problem_reports p LEFT JOIN report_triage t ON t.id = p.id ORDER BY p.received_at DESC LIMIT ?",
  ).bind(PAGE_REPORTS).all()).results || [];
  const groups = groupReports(rows);
  const blocks = [];
  for (const g of groups) {
    const newest = g.reports[0];
    const counts = STATUSES.map((s) => [s, g.reports.filter((r) => r.status === s).length])
      .filter(([, n]) => n).map(([s, n]) => `${n} ${s}`).join(", ");
    const items = [];
    for (const r of g.reports.slice(0, LINKS_PER_GROUP)) {
      items.push(`<li><a href="/reports/${esc(r.id)}">${esc(r.id)}</a> · ${esc(when(r.received_at))} · `
        + `Kazma ${esc(r.version)} · <b>${r.status}</b> · ${esc(String(r.note || "").slice(0, 200))}`
        + `${await statusForm(env, who, r.id, r.status, "list")}</li>`);
    }
    const more = g.reports.length > LINKS_PER_GROUP ? `<li>and ${g.reports.length - LINKS_PER_GROUP} older</li>` : "";
    blocks.push(`<tr class="${g.reports.every((r) => r.status === "done") ? "done" : ""}">
<td>${g.reports.length}</td><td>${esc(when(newest.received_at))}</td><td>${counts}</td>
<td><code>${esc(g.signature || "(no error line)")}</code><ul>${items.join("")}${more}</ul></td></tr>`);
  }
  return htmlPage("Problem reports", `<h1>Problem reports</h1><p>${rows.length} report(s) in ${groups.length} group(s), `
+ `newest first; the same top error is one group. Kept 180 days. Anyone can send a report; nothing in it is checked.</p>
<table><thead><tr><th>Reports</th><th>Newest (UTC)</th><th>Status</th><th>Top error, and each report</th></tr></thead>
<tbody>${blocks.join("")}</tbody></table>`);
}

/** The minute run's share: reports older than KEEP_S go. */
export async function pruneReports(db, now) {
  await db.prepare("DELETE FROM problem_reports WHERE received_at < ?").bind(now - KEEP_S).run();
  // On its own: a missing triage table must not fail the minute run.
  try {
    await db.prepare("DELETE FROM report_triage WHERE id NOT IN (SELECT id FROM problem_reports)").run();
  } catch (exc) {
    console.warn("observer: report triage cleanup failed", exc && exc.name);
  }
}
