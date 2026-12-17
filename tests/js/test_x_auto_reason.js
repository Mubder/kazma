/**
 * Settings -> X says why "auto — post without asking" is greyed out, and
 * what a saved auto really does (2026-12-17).
 *
 * The owner found the option disabled with no reason. The rule is a safety
 * rule and stays exactly as it was: auto only outside the guided setup, once
 * a job change is saved, for a chosen job, and when that job's limit is not
 * drafts only. xAutoBlock() names which condition holds; the page words it
 * beside the control. A saved auto that the server holds (no qualification:
 * live, "evaluation_missing") drafts every reply, and the page says so.
 *
 * Run: node tests/js/test_x_auto_reason.js
 */
"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");

global.window = globalThis;
global.kazmaT = (key) => key;
global.showToast = () => {};
require(path.join(__dirname, "../../kazma-ui/kazma_ui/static/js/settings_integrations.js"));

const JOBS = ["personal", "brand", "support", "community", "research", "official", "custom"];

function page({ step = "", active = "", saved = "", limits = {}, rebind = false, mode = "auto", hold = "" } = {}) {
  const p = Object.assign({}, global.KazmaSettingsMixins.integrations());
  const all = Object.fromEntries(JOBS.map((job) => [job, "draft"]));
  Object.assign(p, {
    xSetupStep: step,
    xJobActive: active,
    xJobLimits: Object.assign({}, all, limits),
    xJobBaseline: JSON.stringify({ active: saved, limits: Object.assign({}, all, saved === active ? limits : {}) }),
    xReply: { mode, jobs: { rebind }, auto_qualification_hold_code: hold },
    xReplySavedSignature: JSON.stringify({ values: { mode } }),
  });
  return p;
}

// Each condition, its code and its words.
assert.strictEqual(page({ step: "limits" }).xAutoBlock(), "setup");
assert.strictEqual(page({ active: "support" }).xAutoBlock(), "job_changed");
assert.strictEqual(page({ rebind: true }).xAutoBlock(), "choose_job");
assert.strictEqual(page({ active: "support", saved: "support" }).xAutoBlock(), "job_draft");
assert.strictEqual(page({ active: "support", saved: "support", limits: { support: "qualified" } }).xAutoBlock(), "");
assert.strictEqual(page().xAutoBlock(), "", "no job ever chosen keeps the subject settings: auto allowed, the server holds it");
for (const [state, key] of [
  [{ step: "limits" }, "settings.xt.auto_block.setup"],
  [{ active: "support" }, "settings.xt.auto_block.job_changed"],
  [{ rebind: true }, "settings.xt.auto_block.choose_job"],
  [{ active: "support", saved: "support" }, "settings.xt.auto_block.job_draft"],
]) {
  assert.strictEqual(page(state).xAutoBlockText(), key, JSON.stringify(state));
}
assert.strictEqual(page().xAutoBlockText(), "");

// Not loosened: across every state the option is disabled exactly when the
// expression the template had disabled it.
const shipped = (p) => !!p.xSetupStep || p.xJobChanged() || p.xJobLimits[p.xJobActive] === "draft" ||
  (!p.xJobActive && !!p.xReply.jobs?.rebind);
let states = 0;
for (const step of ["", "limits"]) {
  for (const active of ["", "support"]) {
    for (const saved of ["", "support"]) {
      for (const limit of ["draft", "qualified"]) {
        for (const rebind of [false, true]) {
          const p = page({ step, active, saved, limits: { support: limit }, rebind });
          assert.strictEqual(!!p.xAutoBlock(), shipped(p), JSON.stringify({ step, active, saved, limit, rebind }));
          states++;
        }
      }
    }
  }
}
assert.strictEqual(states, 32);

// The template disables the option by this function and names the reason
// beside it.
const html = fs.readFileSync(path.join(__dirname, "../../kazma-ui/kazma_ui/templates/settings.html"), "utf8");
assert.match(html, /<option value="auto" :disabled="!!xAutoBlock\(\)">/);
assert.match(html, /id="xr-auto-why"[^>]*x-show="!!xAutoBlock\(\)"/);
assert.match(html, /aria-describedby="xr-auto-why xr-auto-held"/);

// A saved auto the server holds: the page says it drafts, by the saved
// mode -- not by the mode being edited -- and points to the qualification
// when an evaluation clears the hold.
const held = page({ hold: "evaluation_missing" });
assert.strictEqual(held.xReplyAutoHeld(), true);
assert.strictEqual(held.xReplyHoldNeedsQualification(), true);
assert.strictEqual(held.xReplyHoldText(), "settings.xt.hold.evaluation_missing");
held.xReply.mode = "draft";  // edited, not saved
assert.strictEqual(held.xReplyAutoHeld(), true, "the saved mode is still auto");
assert.strictEqual(page({ mode: "draft", hold: "evaluation_missing" }).xReplyAutoHeld(), false);
assert.strictEqual(page({ hold: "" }).xReplyAutoHeld(), false, "control: nothing held, auto is auto");
assert.strictEqual(page({ hold: "stance_check_off" }).xReplyHoldNeedsQualification(), false);
assert.strictEqual(page({ hold: "job_draft" }).xReplyHoldNeedsQualification(), false);

console.log("test_x_auto_reason: all checks passed");
