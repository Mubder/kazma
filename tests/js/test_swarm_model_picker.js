"use strict";
// The Swarm page's model picker says when the provider list could not be
// read (2026-10-15). A refused or failed /api/providers read left the picker
// on "— no models available —": a claim about the install the page never
// received. It now says the read failed; models an earlier read gave stay
// offered; an answer with no usable model still says there are none. Run on
// the real loader and renderer sliced from swarm.js; the old loader (a
// refused read read as "no providers") is the negative control.
//
// The list is /api/models/options (review of 2ebde9601): a model its
// provider's location does not serve is marked, and a new worker is not
// preselected on it. The picker read /api/providers' discovered and listed
// models, which nothing asks the location about.
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const source = fs.readFileSync(path.join(__dirname, "../../kazma-ui/kazma_ui/static/js/swarm.js"), "utf8")
  .replace(/\r\n/g, "\n");
const start = source.indexOf("  // Provider -> models map");
const end = source.indexOf("  function providerForModel(", start);
const dstart = source.indexOf("  function defaultModelOption(");
const dend = source.indexOf("  function defaultProviderOption(", dstart);
assert(dstart > 0 && dend > dstart, "the default model's code was not found");
const DEFAULT = source.slice(dstart, dend);
assert(start > 0 && end > start, "the model picker's code was not found");
const PICKER = source.slice(start, end);

async function settle() {
  for (let i = 0; i < 6; i++) await new Promise((resolve) => setImmediate(resolve));
}

function page(code, answers, llmModel) {
  const selects = { "add-model-select": { innerHTML: "", value: "" }, "edit-worker-model": { innerHTML: "", value: "" } };
  const asked = [];
  const context = {
    $: (id) => selects[id] || null,
    esc: (s) => String(s),
    t: (key) => "[" + key + "]",
    modelOptions: { models: [], defaults: { llm_model: llmModel || "" } },
    fetch: async (url) => { asked.push(url); return answers.shift()(); },
  };
  vm.createContext(context);
  vm.runInContext(code + "\n" + DEFAULT + "\nthis.populate = populateSwarmModelSelects; this.defaultModel = defaultModelOption;", context);
  return { selects, asked, populate: context.populate, defaultModel: context.defaultModel };
}

const refused = () => ({ ok: false, status: 503, json: async () => ({ error: "unavailable" }) });
const offline = () => { throw new TypeError("Failed to fetch"); };
const option = (provider, model, served) => ({ ref: provider + ":" + model, provider, provider_label: provider, model,
  local: false, served: served !== false });
const none = () => ({ ok: true, json: async () => ({ default: "", options: [] }) });
const two = () => ({ ok: true, json: async () => ({ default: "deepseek:deepseek-chat",
  options: [option("deepseek", "deepseek-chat"), option("deepseek", "deepseek-reasoner")] }) });
const vertex = () => ({ ok: true, json: async () => ({ default: "vx:gemini-3.8-flash",
  options: [option("vx", "gemini-2.5-flash"), option("vx", "gemini-3.8-flash", false)] }) });

(async () => {
  // A refused read and a network failure: the picker says the read failed.
  for (const failure of [refused, offline]) {
    const p = page(PICKER, [failure]);
    p.populate();
    await settle();
    for (const id of ["add-model-select", "edit-worker-model"]) {
      assert.ok(p.selects[id].innerHTML.includes("[swarm.models_load_failed]"), id + ": " + p.selects[id].innerHTML);
      assert.ok(!p.selects[id].innerHTML.includes("[swarm.no_models]"), id);
    }
  }

  // The server answered and no provider has a model: that IS "no models".
  {
    const p = page(PICKER, [none]);
    p.populate();
    await settle();
    assert.ok(p.selects["add-model-select"].innerHTML.includes("[swarm.no_models]"));
  }

  // A later failed read keeps the models an earlier one gave.
  {
    const p = page(PICKER, [two, refused]);
    p.populate();
    await settle();
    assert.ok(p.selects["add-model-select"].innerHTML.includes("deepseek-reasoner"));
    p.populate();
    await settle();
    assert.ok(p.selects["add-model-select"].innerHTML.includes("deepseek-reasoner"),
      "a failed refresh dropped models the page had read");
    assert.ok(!p.selects["add-model-select"].innerHTML.includes("models_load_failed"));
  }

  // The list every picker reads, and its mark (review of 2ebde9601).
  {
    const p = page(PICKER, [vertex], "gemini-3.8-flash");
    p.populate();
    await settle();
    assert.deepStrictEqual(p.asked, ["/api/models/options"]);
    const html = p.selects["add-model-select"].innerHTML;
    const kept = html.split("</option>").find((o) => o.includes('value="gemini-3.8-flash"'));
    const served = html.split("</option>").find((o) => o.includes('value="gemini-2.5-flash"'));
    assert.ok(kept && kept.includes("[common.ui.model_not_served_here]"), html);
    assert.ok(served && !served.includes("model_not_served_here"), html);
    // A new worker is preselected on a model its location serves.
    assert.strictEqual(p.defaultModel(), "gemini-2.5-flash");
    assert.ok(served.includes(" selected"), html);
  }

  // Negative control: the old loader read a refused answer as an empty list.
  {
    const old = PICKER
      .replace(/\.then\(function\(r\) \{\n\s*if \(!r\.ok\) throw new Error\('HTTP ' \+ r\.status\);\n\s*return r\.json\(\);\n\s*\}\)/,
        ".then(function(r) { return r.ok ? r.json() : []; })")
      .replace("if (!options) throw new Error('model options unavailable');", "options = options || [];");
    assert.notStrictEqual(old, PICKER, "the control must change the loader");
    const p = page(old, [refused]);
    p.populate();
    await settle();
    assert.ok(p.selects["add-model-select"].innerHTML.includes("[swarm.no_models]"),
      "the control did not reproduce the old answer: " + p.selects["add-model-select"].innerHTML);
  }
  console.log("swarm model picker: a failed providers read is said, never 'no models'");
})().catch((err) => { console.error(err); process.exit(1); });
