/**
 * Google Agent Platform in the Settings pages (2026-12-01): a new row ticks
 * the cheap, good models (not every model, not a retired one), and a
 * check's 404 sentence gets its {model} and {location} on both pages that
 * word it (the Settings dialog and the guided setup).
 * Run: node tests/js/test_vertex_key_setup.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const dir = path.join(__dirname, "..", "..", "kazma-ui", "kazma_ui", "static", "js");

// The page's catalog, as kazmaT reads it: the template, its blanks filled.
const CATALOG = {
  "settings.provider_check.agent_model_location":
    "{model} is not served at {location}, but it answered at global. Set the location to global, or choose another model.",
  "settings.provider_check.agent_model_nowhere":
    "Google does not serve {model} at {location} or at global (HTTP 404). It may be retired or misspelled: choose another model.",
  // The Arabic words, so a label read from the catalog is told from the English fallback.
  "common.ui.model_not_served_here": "لا يُقدَّم",
};
const sandbox = {
  console, URL,
  window: {
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    kazmaT: (key, en, vars) => {
      let s = CATALOG[key] || en;
      for (const v in (vars || {})) s = s.split("{" + v + "}").join(String(vars[v]));
      return s;
    },
  },
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(path.join(dir, "error_words.js"), "utf8"), sandbox);
vm.runInContext(fs.readFileSync(path.join(dir, "providers.js"), "utf8"), sandbox);
vm.runInContext("var ProvidersManager = window.ProvidersManager;", sandbox);
vm.runInContext(fs.readFileSync(path.join(dir, "settings_provider_setup.js"), "utf8"), sandbox);
vm.runInContext(fs.readFileSync(path.join(dir, "settings_hub.js"), "utf8"), sandbox);
vm.runInContext(fs.readFileSync(path.join(dir, "settings_ops.js"), "utf8"), sandbox);
vm.runInContext(fs.readFileSync(path.join(dir, "settings_integrations.js"), "utf8"), sandbox);
const S = sandbox.window.ProviderSetup;
const mixins = sandbox.window.KazmaSettingsMixins;

let fail = 0;
function ok(name, cond, detail) {
  if (!cond) { fail++; console.error("FAIL", name, detail === undefined ? "" : detail); }
  else console.log("ok  ", name);
}
const ticked = (shown) => Object.keys(shown).filter((m) => shown[m]).sort();

// ── Which models a new Agent Platform row ticks ──
const STARTERS = ["google/gemini-3.1-flash-lite", "google/gemini-3.8-flash", "google/gemini-2.5-flash-lite"];
const atGlobal = ["google/gemini-3.1-flash-lite", "google/gemini-3.8-flash", "google/gemini-2.5-flash-lite",
  "google/gemini-2.5-flash", "google/gemini-2.5-pro"];
const inRegion = ["google/gemini-2.5-flash-lite", "google/gemini-2.5-flash", "google/gemini-2.5-pro"];

let shown = S.shownAtFirst(atGlobal, [], STARTERS, "google/gemini-3.1-flash-lite");
ok("a new row at global ticks the three starters", JSON.stringify(ticked(shown)) === JSON.stringify([...STARTERS].sort()), ticked(shown));
ok("the others are listed, not ticked", shown["google/gemini-2.5-pro"] === false && shown["google/gemini-2.5-flash"] === false);

shown = S.shownAtFirst(inRegion, [], STARTERS, "google/gemini-2.5-flash-lite");
ok("in one region only the starter it serves", JSON.stringify(ticked(shown)) === JSON.stringify(["google/gemini-2.5-flash-lite"]), ticked(shown));

shown = S.shownAtFirst(atGlobal, [], STARTERS, "google/gemini-2.5-pro");
ok("the model that was tried is ticked too", shown["google/gemini-2.5-pro"] === true);

shown = S.shownAtFirst(atGlobal, ["google/gemini-2.5-pro"], STARTERS, "google/gemini-3.8-flash");
ok("what was chosen already wins", JSON.stringify(ticked(shown)) === JSON.stringify(["google/gemini-2.5-pro"]), ticked(shown));

// Control: a preset with no starters ticks every model of a short list, as before.
shown = S.shownAtFirst(["a", "b", "c"], [], undefined, "a");
ok("control: no starters, a short list is all ticked", ticked(shown).length === 3);
const long = Array.from({ length: 13 }, (_, i) => "m" + i);
shown = S.shownAtFirst(long, [], [], "m3");
ok("control: no starters, a long list ticks the tried one", JSON.stringify(ticked(shown)) === JSON.stringify(["m3"]));

// ── {location} reaches the sentence on both pages ──
const result = {
  success: false, error_code: "agent_model_location", chat_model: "google/gemini-3.8-flash",
  location: "us-central1", project: "my-project-123",
  error: "google/gemini-3.8-flash is not served at us-central1, but it answered at global. Set the location to global, or choose another model.",
};
const hub = mixins.hub();
const hubWords = hub.providerCheckError(result, null);
ok("the Settings dialog fills {location}", hubWords.indexOf("us-central1") !== -1 && hubWords.indexOf("{location}") === -1, hubWords);
ok("the Settings dialog fills {model}", hubWords.indexOf("google/gemini-3.8-flash") !== -1, hubWords);

const setup = mixins.providerSetup();
const setupWords = setup.setupError({ ok: true, status: 200, data: Object.assign({}, result, { error_code: "agent_model_nowhere" }) });
ok("the guided setup fills {location}", setupWords.indexOf("us-central1") !== -1 && setupWords.indexOf("{location}") === -1, setupWords);
ok("the guided setup fills {model}", setupWords.indexOf("google/gemini-3.8-flash") !== -1, setupWords);

// Control: without a location in the answer the blank is left, so the two
// checks above read the value the page passed, not the catalog's text.
const bare = hub.providerCheckError(Object.assign({}, result, { location: "" }), null);
ok("control: an answer with no location leaves nothing to fill", bare.indexOf("us-central1") === -1, bare);

// ── The default kept although its location does not serve it is marked ──
const kept = hub.modelOptionLabel({ model: "google/gemini-3.8-flash", served: false });
ok("the Settings list marks a default its location does not serve",
  kept.indexOf("google/gemini-3.8-flash") === 0 && kept.indexOf(CATALOG["common.ui.model_not_served_here"]) !== -1, kept);
ok("control: a served model is its name alone",
  hub.modelOptionLabel({ model: "google/gemini-2.5-pro", served: true }) === "google/gemini-2.5-pro");
ok("control: a row from before `served` existed is its name alone",
  hub.modelOptionLabel({ model: "deepseek-chat" }) === "deepseek-chat");

// ── Settings -> People -> Models (review of 2ebde9601) ──
// The boxes and the "their default" select dropped `served`: an admin could
// make an unserved model a person's default with nothing saying so.
const ops = Object.assign(mixins.ops(), {
  peopleModelOptions: ["vx:gemini-2.5-flash", "vx:gemini-3.8-flash"],
  peopleModelUnserved: ["vx:gemini-3.8-flash"],
});
const peopleKept = ops.peopleModelLabel("vx:gemini-3.8-flash");
ok("People marks a model its location does not serve",
  peopleKept.indexOf("vx:gemini-3.8-flash") === 0 && peopleKept.indexOf(CATALOG["common.ui.model_not_served_here"]) !== -1, peopleKept);
ok("control: People shows a served model as its reference",
  ops.peopleModelLabel("vx:gemini-2.5-flash") === "vx:gemini-2.5-flash");
sandbox.window.t = (key, vars) => "[" + key + "] " + (vars && vars.model);
// Guarded: on a page without it the checks fail on their answer (null),
// not here with a TypeError.
const problem = (state, ref) => (typeof ops.personDefaultProblem === "function"
  ? ops.personDefaultProblem({ models: { allowed: null, default: "", in_use: { ref, state } } }) : null);
ok("People says a default in use is not served",
  problem("not_served", "vx:gemini-3.8-flash") === "[settings.people_models_default_not_served] vx:gemini-3.8-flash");
ok("People says a default in use is offered by no working provider",
  problem("not_offered", "gone:model") === "[settings.people_models_default_not_offered] gone:model");
ok("control: a served default in use says nothing", problem("served", "vx:gemini-2.5-flash") === "");
// The page keeps `served` from the list it reads.
const opsSource = fs.readFileSync(path.join(dir, "settings_ops.js"), "utf8");
ok("People keeps the list's `served`", /peopleModelUnserved = listed\.filter\(\(o\) => o\.served === false\)/.test(opsSource));

// ── Settings -> X: the provider's pinned model its location does not serve ──
const x = Object.assign(mixins.integrations(), {
  xReply: { ai: { provider: "vx" }, ai_options: [{ provider: "vx", models: ["gemini-3.8-flash", "gemini-2.5-flash"],
    unserved: ["gemini-3.8-flash"] }] },
});
const xKept = x.xReplyAIModelLabel("gemini-3.8-flash");
ok("Settings -> X marks it", xKept.indexOf(CATALOG["common.ui.model_not_served_here"]) !== -1, xKept);
ok("control: Settings -> X shows a served model alone", x.xReplyAIModelLabel("gemini-2.5-flash") === "gemini-2.5-flash");

if (fail) { console.error(fail + " failed"); process.exit(1); }
console.log("all passed");
