/* People shows a person's last sign-in and sessions without a reload (2026-12).
 *
 * On live (11 Dec) a member signed in while the owner had Settings -> People
 * open; the row kept "Never" and "0 sessions" until the page was reloaded.
 * The tab now reads the list again every 30 s while it is shown and the page
 * is seen, and the moment the page is looked at again; it takes only what
 * signing in changes, so a limit being typed is kept, and an open list of a
 * person's sessions is read with it. Leaving the tab stops it.
 *
 * Drives the page's own methods (settings_ops.js) with a fake clock; the
 * page as it was (no watch: the list read once, when the tab opened) is the
 * negative control.
 */
"use strict";
const assert = require("assert");
const path = require("path");

const intervals = [];
const docListeners = {};
const winListeners = {};
global.window = globalThis;
global.setInterval = (fn, ms) => { intervals.push({ fn, ms, live: true }); return intervals.length; };
global.clearInterval = (id) => { if (intervals[id - 1]) intervals[id - 1].live = false; };
global.document = {
  visibilityState: "visible",
  addEventListener(name, fn) { (docListeners[name] = docListeners[name] || []).push(fn); },
  removeEventListener(name, fn) { docListeners[name] = (docListeners[name] || []).filter((f) => f !== fn); },
};
window.addEventListener = (name, fn) => { (winListeners[name] = winListeners[name] || []).push(fn); };
window.removeEventListener = (name, fn) => { winListeners[name] = (winListeners[name] || []).filter((f) => f !== fn); };
window.dispatchEvent = (ev) => { (winListeners[ev.type] || []).forEach((fn) => fn(ev)); return true; };
global.CustomEvent = function (type) { this.type = type; };
const leaveHooks = [];
window.kazmaAddLeaveHook = (fn) => leaveHooks.push(fn);

require(path.join(__dirname, "../../kazma-ui/kazma_ui/static/js/settings_ops.js"));

let server = { people: [{ id: "p1", name: "Dana", last_sign_in: "", sessions: 0, second_factor: false }] };
let reads = 0;
window.kazmaGetJson = async (url) => {
  if (url === "/api/people") { reads += 1; return JSON.parse(JSON.stringify(server)); }
  return null;
};
const tick = () => new Promise((r) => setTimeout(r, 0));
const fire = () => intervals.filter((t) => t.live).forEach((t) => t.fn());

(async () => {
  const page = Object.assign({ tab: "people", people: [] }, window.KazmaSettingsMixins.ops());
  page.people = JSON.parse(JSON.stringify(server.people));
  page.limitDraftForPeople = { tokens: "1200", usd: "0" }; // being typed
  page.watchPeople();
  page.watchPeople(); // a second open adds no second poller
  assert.strictEqual(intervals.filter((t) => t.live).length, 1, "one poller");
  assert.strictEqual(intervals[0].ms, 30000);

  // Dana signs in on her phone; the owner's page has not reloaded.
  server = { people: [{ id: "p1", name: "Dana", last_sign_in: "2026-12-11T09:00:00Z", sessions: 1,
                        second_factor: true }], limit_for_people: { limit: { tokens: 99 } } };
  const row = page.people[0];
  let opened = 0;
  window.addEventListener("kazma:people-signins", () => { opened += 1; });
  fire();
  await tick(); await tick();
  assert.strictEqual(page.people[0], row, "the row is the same object (the session list keeps it)");
  assert.strictEqual(row.last_sign_in, "2026-12-11T09:00:00Z", "the last sign-in is current");
  assert.strictEqual(row.sessions, 1, "the open sessions are current");
  assert.strictEqual(row.second_factor, true);
  assert.strictEqual(opened, 1, "an open session list is told to read again");
  assert.deepStrictEqual(page.limitDraftForPeople, { tokens: "1200", usd: "0" }, "a draft is kept");

  // Hidden: no read. Seen again: read at once.
  const before = reads;
  document.visibilityState = "hidden";
  fire();
  await tick();
  assert.strictEqual(reads, before, "no read while the page is not seen");
  server.people[0].sessions = 2;
  document.visibilityState = "visible";
  (docListeners.visibilitychange || []).forEach((fn) => fn());
  await tick(); await tick();
  assert.strictEqual(row.sessions, 2, "read the moment the page is seen again");

  // Leaving the tab stops it; so does leaving the page.
  page.tab = "account";
  fire();
  assert.strictEqual(intervals.filter((t) => t.live).length, 0, "the poller stops off the tab");
  assert.strictEqual((docListeners.visibilitychange || []).length, 0, "its listener goes too");
  page.tab = "people";
  page.watchPeople();
  leaveHooks.forEach((fn) => fn());
  assert.strictEqual(intervals.filter((t) => t.live).length, 0, "leaving the page stops it");

  // Negative control: the page as it was read People once, when the tab
  // opened; the row stays as it was read.
  const mixin = window.KazmaSettingsMixins.ops();
  delete mixin.watchPeople;
  delete mixin.unwatchPeople;
  delete mixin.refreshPeopleSignIns;
  const old = Object.assign({ tab: "people", people: [] }, mixin);
  old.loadSpaceUsage = async () => {};
  window.kazmaGetJson = async (url) => (url === "/api/people" ? JSON.parse(JSON.stringify(server)) : null);
  await old.loadPeople(); // what opening People did
  const seen = old.people[0].sessions;
  server.people[0].sessions = seen + 1;
  fire();
  (docListeners.visibilitychange || []).forEach((fn) => fn());
  await tick(); await tick();
  assert.strictEqual(old.people[0].sessions, seen, "control: without the watch the row stays as first read");

  // The open session list reads again on the page's word.
  const src = require("fs").readFileSync(
    path.join(__dirname, "../../kazma-ui/kazma_ui/static/js/sign_in_settings.js"), "utf8");
  assert.ok(src.includes("addEventListener('kazma:people-signins'"), "personSignIn listens");
  const core = require("fs").readFileSync(
    path.join(__dirname, "../../kazma-ui/kazma_ui/static/js/settings_core.js"), "utf8");
  assert.ok(core.includes("case 'people': await this.loadPeople(); this.watchPeople(); break;"),
    "opening People starts the watch");

  console.log("People's sign-ins stay current while the tab is open.");
})().catch((e) => { console.error(e); process.exit(1); });
