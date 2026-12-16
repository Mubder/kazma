/**
 * The Swarm page's status is the server's answer, not a count of workers.
 *
 * After an on-demand task the worker made for it is still listed, and the
 * page, counting it, changed "On demand, ready" to "Stopped, swarm idle".
 * Runs the real painters of swarm.js on /api/swarm/status answers.
 *
 * Run: node tests/js/test_swarm_on_demand.js
 */
"use strict";

const fs = require("fs");
const path = require("path");

const src = fs.readFileSync(path.join(
  __dirname, "..", "..", "kazma-ui", "kazma_ui", "static", "js", "swarm.js"), "utf8")
  .replace(/\r\n/g, "\n");

let fail = 0;
function ok(name, cond, detail) {
  if (cond) { console.log("OK " + name); return; }
  fail += 1;
  console.log("FAIL " + name + "  " + String(detail === undefined ? "" : detail));
}

const refresh = src.slice(src.indexOf("  function refreshStatus() {"), src.indexOf("  function updateMetrics(data) {"));
const metrics = src.slice(src.indexOf("  function updateMetrics(data) {"));
const painters = refresh + metrics.slice(0, metrics.indexOf("\n  }\n") + 4);

/** The status card and the header line after the page read *status*. */
async function page(status) {
  const els = {};
  const $ = (id) => (id === "setup-banner" ? null : els[id] || (els[id] = { className: "stat-tile tone-neutral", innerHTML: "" }));
  const setText = (id, text) => { $(id).textContent = text; };
  const t = (key) => key;
  const window = { kazmaGetJson: async () => status, kazmaCount: (key) => key };
  // eslint-disable-next-line no-new-func
  new Function("$", "setText", "t", "window", "esc", "updateBreakerBadges",
    "var workers = [];\n" + painters + "\nrefreshStatus();")($, setText, t, window, (s) => s, () => {});
  await new Promise((r) => setTimeout(r, 0));
  return {
    card: els["metric-swarm-status"].textContent,
    sub: els["metric-swarm-status-sub"].textContent,
    line: els["swarm-status-text"].innerHTML,
    tone: els["swarm-status-tile"].className,
  };
}

(async () => {
  const spawned = { name: "generalist-pool-1", status: "offline", auto_spawned: true };
  const after = await page({ started: false, count: 1, templates: 3, on_demand: true, workers: [spawned] });
  ok("after an on-demand task the card says on demand", after.card === "swarm.on_demand", after.card);
  ok("and its line says ready", after.sub === "swarm.on_demand_sub", after.sub);
  ok("the header line too", after.line.includes("swarm.status_on_demand"), after.line);
  ok("in the on-demand tone", /\btone-accent\b/.test(after.tone), after.tone);

  const stopped = await page({ started: false, count: 1, templates: 3, on_demand: false, workers: [] });
  ok("a stopped swarm says stopped", stopped.card === "swarm.stopped" && stopped.sub === "swarm.swarm_idle", stopped.card);
  const running = await page({ started: true, count: 1, templates: 3, on_demand: false, workers: [] });
  ok("a running one says running", running.card === "swarm.running", running.card);
  process.exit(fail ? 1 : 0);
})();
