/**
 * Soft navigation loads a page of another build whole (2026-12-17).
 *
 * A tab keeps the shell scripts it loaded (base.html: auth-guard.js,
 * error_words.js...); soft navigation swaps the page and runs only the
 * page's own scripts. After an update a tab opened before it would run the
 * new Settings scripts beside the old shell, which has no
 * window.kazmaErrorText: a save's error path threw instead of saying why.
 * nav.js compares the incoming page's <meta name="kazma-build"> with the
 * tab's (KazmaBuildWatch) and loads another build's page whole.
 *
 * Run: node tests/js/test_soft_nav_other_build.js
 */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const UI = path.join(__dirname, "../../kazma-ui/kazma_ui/static/js/modules");
const read = (name) => fs.readFileSync(path.join(UI, name), "utf8").replace(/\r\n/g, "\n");

/** Click a link whose page was rendered by *incoming*; this tab is build "aaa". */
async function clickPageOfBuild(incoming, navSource) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "kazma-nav-build-"));
  const navFile = path.join(dir, "nav.mjs");
  fs.writeFileSync(navFile, navSource);
  const watchFile = path.join(dir, "build_watch.mjs");
  fs.writeFileSync(watchFile, read("build_watch.js"));
  const documentEvents = new Map();
  const left = [];
  global.window = { addEventListener() {}, removeEventListener() {}, dispatchEvent: (e) => left.push(e.type) };
  global.location = { href: "http://localhost/chat", origin: "http://localhost", pathname: "/chat", search: "" };
  window.location = global.location;
  global.history = { state: { kazmaNavIndex: 1, kazmaNavHistory: "h" }, replaceState(s) { this.state = s; }, pushState(s) { this.state = s; }, go() {} };
  global.document = {
    querySelectorAll: () => [], querySelector: () => ({ innerHTML: "" }),
    documentElement: { classList: { toggle() {} } }, body: { classList: { toggle() {} } },
    addEventListener: (type, fn) => documentEvents.set(type, fn),
  };
  global.DOMParser = class {
    parseFromString() {
      return { querySelector: (sel) => (sel === 'meta[name="kazma-build"]'
        ? { getAttribute: () => incoming } : { innerHTML: "" }), title: "" };
    }
  };
  global.fetch = async () => ({ status: 200, ok: true, redirected: false, url: "",
    headers: { get: () => "text/html" }, text: async () => "<html></html>" });
  const { buildNoticeDue } = await import(pathToFileURL(watchFile).href);
  window.KazmaBuildWatch = { pageBuild: "aaa", due: buildNoticeDue };
  const nav = await import(pathToFileURL(navFile).href);
  nav.initSoftNav();
  const anchor = { href: "http://localhost/settings", origin: "http://localhost", target: "", hasAttribute: () => false };
  documentEvents.get("click")({ button: 0, target: { closest: () => anchor }, preventDefault() {} });
  for (let i = 0; i < 8; i++) await new Promise(setImmediate);
  fs.rmSync(dir, { recursive: true, force: true });
  return { href: window.location.href, swapped: left.includes("kazma:shell-leave") };
}

// The swap itself stops at this harness's bare DOM and falls back (it says so
// with console.warn); what is measured is whether it was started.
console.warn = () => {};

(async () => {
  // Another build: loaded whole, the page is never swapped into this shell.
  const other = await clickPageOfBuild("bbb", read("nav.js"));
  assert.equal(other.href, "http://localhost/settings");
  assert.equal(other.swapped, false, "another build's page is not swapped in");

  // Control: the same build goes on to the soft swap.
  const same = await clickPageOfBuild("aaa", read("nav.js"));
  assert.equal(same.swapped, true, "the same build is swapped in");
  // An unknown build on either side changes nothing either.
  assert.equal((await clickPageOfBuild("unknown", read("nav.js"))).swapped, true);

  // Negative control: without the check another build's page is swapped in.
  const shipped = read("nav.js").replace(/            \/\/ A page another build rendered:[\s\S]*?\n            }\n/, "");
  assert.notEqual(shipped, read("nav.js"), "negative control: the check is in nav.js");
  assert.equal((await clickPageOfBuild("bbb", shipped)).swapped, true);

  console.log("test_soft_nav_other_build: all checks passed");
})().catch((error) => { console.error(error); process.exit(1); });
