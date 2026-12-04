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
//
// Each option is a provider:model reference, and a new or edited worker's
// provider is read from it (review of 3b2daaed2): a bare model name went to
// the first provider listing it, so a model picked under the provider that
// serves it was booked on one that does not.
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const assert = require("assert");

const source = fs.readFileSync(path.join(__dirname, "../../kazma-ui/kazma_ui/static/js/swarm.js"), "utf8")
  .replace(/\r\n/g, "\n");
const start = source.indexOf("  // Provider -> models map");
const end = source.indexOf("  function refreshStatus(", start);
const wstart = source.indexOf("  function addWorker()");
const wend = source.indexOf("  async function removeWorker(", wstart);
const sstart = source.indexOf("  function saveEditWorker()");
const send = source.indexOf("  function loadWorkerMetrics(", sstart);
assert(wstart > 0 && wend > wstart && sstart > 0 && send > sstart, "the worker forms' code was not found");
const FORMS = source.slice(wstart, wend) + source.slice(sstart, send);
assert(start > 0 && end > start, "the model picker's code was not found");
const PICKER = source.slice(start, end);

async function settle() {
  for (let i = 0; i < 6; i++) await new Promise((resolve) => setImmediate(resolve));
}

function page(code, answers) {
  const fields = { "add-model-select": { innerHTML: "", value: "" }, "edit-worker-model": { innerHTML: "", value: "" },
    "add-name": { value: "w1" }, "edit-worker-name": { value: "w1" } };
  const asked = [];
  const sent = [];
  const context = {
    $: (id) => fields[id] || null,
    esc: (s) => String(s),
    t: (key) => "[" + key + "]",
    showError: (m) => { throw new Error("showError: " + m); },
    showToast: () => {}, refreshStatus: () => {}, closeEditWorker: () => {},
    modelOptions: { models: ["zz-unlisted"], providers: ["aa-first"], defaults: { llm_model: "" } },
    fetch: async (url, init) => {
      asked.push(url);
      if (init && init.body) { sent.push(JSON.parse(init.body)); return { ok: true, json: async () => ({}) }; }
      return answers.shift()();
    },
  };
  vm.createContext(context);
  vm.runInContext(code + "\n" + FORMS + "\nthis.populate = populateSwarmModelSelects;"
    + " this.defaultRef = typeof defaultModelRef === 'function' ? defaultModelRef : null;"
    + " this.split = typeof splitModelRef === 'function' ? splitModelRef : null;"
    + " this.addWorker = addWorker; this.saveEditWorker = saveEditWorker;"
    // Guarded: on a page without it the checks below fail on what they
    // test, not here with a ReferenceError.
    + " this.render = renderSwarmModelSelect; this.refFor = typeof refFor === 'function' ? refFor : null;", context);
  return Object.assign({ fields, selects: fields, asked, sent }, {
    populate: context.populate,
    // The new worker's model and provider, both read from the one default
    // reference (null where the page has no such reference).
    defaultModel: () => (context.defaultRef && context.split ? context.split(context.defaultRef()).model : null),
    defaultProvider: () => (context.defaultRef && context.split ? context.split(context.defaultRef()).provider : null),
    addWorker: context.addWorker, saveEditWorker: context.saveEditWorker, render: context.render, refFor: context.refFor });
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
// The same model under two providers: Agent Platform at a region (not
// served there) listed first, AI Studio (served) second.
const twoProviders = () => ({ ok: true, json: async () => ({ default: "vx:gemini-3.8-flash",
  options: [option("vx", "gemini-3.8-flash", false), option("studio", "gemini-3.8-flash")] }) });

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
    const p = page(PICKER, [vertex]);
    p.populate();
    await settle();
    assert.deepStrictEqual(p.asked, ["/api/models/options"]);
    const html = p.selects["add-model-select"].innerHTML;
    const kept = html.split("</option>").find((o) => o.includes('value="vx:gemini-3.8-flash"'));
    const served = html.split("</option>").find((o) => o.includes('value="vx:gemini-2.5-flash"'));
    assert.ok(kept && kept.includes("[common.ui.model_not_served_here]"), html);
    assert.ok(served && !served.includes("model_not_served_here"), html);
    // A new worker is preselected on a model its location serves, with the
    // provider of that same option.
    assert.strictEqual(p.defaultModel(), "gemini-2.5-flash");
    assert.strictEqual(p.defaultProvider(), "vx");
    assert.ok(served.includes(" selected"), html);
  }

  // One model under two providers (review of 3b2daaed2): picked under the
  // provider that serves it, the worker is made on that provider.
  {
    const p = page(PICKER, [twoProviders]);
    p.populate();
    await settle();
    const html = p.selects["add-model-select"].innerHTML;
    assert.ok(html.includes('value="vx:gemini-3.8-flash"') && html.includes('value="studio:gemini-3.8-flash"'), html);
    // The default is the served one, never the first listed, never the
    // unfiltered models[0] or providers[0] of another list.
    assert.strictEqual(p.defaultModel(), "gemini-3.8-flash");
    assert.strictEqual(p.defaultProvider(), "studio");
    p.fields["add-model-select"].value = "studio:gemini-3.8-flash";
    p.addWorker();
    await settle();
    assert.deepStrictEqual([p.sent[0].model, p.sent[0].provider], ["gemini-3.8-flash", "studio"]);
    p.fields["edit-worker-model"].value = "studio:gemini-3.8-flash";
    p.saveEditWorker();
    await settle();
    assert.deepStrictEqual(p.sent[1], { model: "gemini-3.8-flash", provider: "studio" });
    // Editing a worker preselects its own provider's option.
    assert.strictEqual(typeof p.refFor, "function", "the page has no refFor");
    assert.strictEqual(p.refFor("vx", "gemini-3.8-flash"), "vx:gemini-3.8-flash");
    assert.strictEqual(p.refFor("", "gemini-3.8-flash"), "studio:gemini-3.8-flash");
    assert.strictEqual(p.refFor("", "not-listed"), "");
  }

  // An old worker with no provider whose model is listed only unserved
  // keeps it on its edit form (review of 5088c16fd): '' left no option.
  {
    const p = page(PICKER, [vertex]);
    p.populate();
    await settle();
    assert.strictEqual(typeof p.refFor, "function", "the page has no refFor");
    assert.strictEqual(p.refFor("", "gemini-3.8-flash"), "vx:gemini-3.8-flash");
  }

  // Control: the old lookup by name books the pick on the first provider.
  {
    const old = PICKER + "\nfunction providerForModel(m) { for (var i = 0; i < providerModelMap.length; i++) {"
      + " if (providerModelMap[i].models.indexOf(m) !== -1) return providerModelMap[i].name; } return ''; }"
      + "\nthis.oldProvider = providerForModel;";
    const context = { $: () => null, esc: String, t: String, modelOptions: { defaults: {} },
      fetch: async () => twoProviders() };
    vm.createContext(context);
    vm.runInContext(old + "\nthis.populate = populateSwarmModelSelects;", context);
    context.populate();
    await settle();
    assert.strictEqual(context.oldProvider("gemini-3.8-flash"), "vx", "the control did not reproduce the old booking");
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
