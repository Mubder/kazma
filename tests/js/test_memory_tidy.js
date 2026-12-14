"use strict";
// The memory tidy-up's review section (static/js/memory_tidy.js, 2026-12).
//
// Driven through the real component with a stubbed fetch:
// - a failed read says so and shows no empty review (UI 3: an empty state
//   only after a good read); a good read clears it;
// - "Accept all" sends the group's open proposals only (an accepted or
//   out-of-date one is not decided again);
// - Apply asks first; a join or a forget among the accepted is named, and the
//   request says it may not be undone only then (negative control: with only
//   reversible kinds accepted, it does not).
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { test } = require("node:test");

const ROOT = path.join(__dirname, "../../kazma-ui/kazma_ui");
const source = fs.readFileSync(path.join(ROOT, "static/js/memory_tidy.js"), "utf8").replace(/\r\n/g, "\n");

function section(answer, { confirmAnswer = true } = {}) {
  const sent = [];
  const asked = [];
  const window = {
    KazmaFormat: null,
    kazmaConfirm: async (opts) => { asked.push(opts); return confirmAnswer; },
    showToast: () => {},
    kazmaCount: (key, n) => key + ":" + n,
  };
  vm.runInNewContext(source, {
    window,
    fetch: async (url, init) => {
      sent.push({ url, body: init && init.body ? JSON.parse(init.body) : null });
      return answer(url, init);
    },
    console,
    setInterval: () => 1,
    clearInterval: () => {},
  });
  const s = window.memoryTidy();
  return { s, sent, asked };
}

const refused = async () => ({ ok: false, status: 503, json: async () => ({ ok: false, error: "internal_error" }) });
const view = (groups) => async (url, init) => {
  if (!init || init.method !== "POST") {
    return { ok: true, status: 200, json: async () => ({ ok: true, run: { id: "tr_1", status: "done" }, groups,
      counts: {}, numbers: null, partial: false, caps: { max_cost_usd: 1 } }) };
  }
  return { ok: true, status: 200, json: async () => ({ ok: true, applied: 1, stale: 0, failed: 0, dropped: 0 }) };
};
const groups = [
  { kind: "type", items: [
    { id: "a", kind: "type", state: "open" },
    { id: "b", kind: "type", state: "accepted" },
    { id: "c", kind: "type", state: "open", gone: true },
  ] },
  { kind: "merge", items: [{ id: "m", kind: "merge", state: "accepted" }] },
];

test("a failed read is said, and no empty review is shown", async () => {
  const { s } = section(refused);
  await s.load();
  assert.equal(s.failed, true);
  assert.equal(s.loaded, false);
});

test("a good read clears an earlier failure", async () => {
  const { s } = section(view(groups));
  s.failed = true;
  await s.load();
  assert.equal(s.failed, false);
  assert.equal(s.loaded, true);
  assert.equal(s.hasProposals(), true);
});

test("Accept all sends the group's open proposals only", async () => {
  const { s, sent } = section(view(groups));
  await s.load();
  await s.decideGroup(s.groups[0], true);
  const decided = sent.find((r) => r.url === "/api/memory/v2/tidy/decide");
  assert.deepEqual(decided.body, { ids: ["a"], accept: true });
});

test("Apply asks first, names what cannot be undone, and says so in the request", async () => {
  const { s, sent, asked } = section(view(groups));
  await s.load();
  await s.apply();
  assert.equal(asked.length, 1);
  assert.equal(asked[0].danger, true);
  const applied = sent.find((r) => r.url === "/api/memory/v2/tidy/apply");
  assert.deepEqual(applied.body, { ids: ["b", "m"], irreversible_ok: true });
});

test("control: with only reversible kinds accepted, the request does not say so", async () => {
  const { s, sent } = section(view([groups[0]]));
  await s.load();
  await s.apply();
  const applied = sent.find((r) => r.url === "/api/memory/v2/tidy/apply");
  assert.deepEqual(applied.body, { ids: ["b"], irreversible_ok: false });
});

test("a declined question applies nothing", async () => {
  const { s, sent } = section(view(groups), { confirmAnswer: false });
  await s.load();
  await s.apply();
  assert.equal(sent.some((r) => r.url === "/api/memory/v2/tidy/apply"), false);
});
