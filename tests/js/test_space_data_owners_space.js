/**
 * "This space's data" in the admin's own space is information, not an error.
 *
 * The server answers the admin's space 409 `owners_space`: it holds the
 * install's data and is backed up with it. The page drew that expected answer
 * in red. It is ordinary text now; every other failure stays an error.
 *
 * Runs the real loadSpaceData of settings_ops.js and the two notices'
 * conditions from settings.html.
 * Run: node tests/js/test_space_data_owners_space.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const ui = path.join(__dirname, "..", "..", "kazma-ui", "kazma_ui");
const read = (rel) => fs.readFileSync(path.join(ui, rel), "utf8").replace(/\r\n/g, "\n");
const src = read("static/js/settings_ops.js");
const html = read("templates/settings.html");
const tab = html.slice(html.indexOf('id="settings-space-data"'), html.indexOf('id="space-members"'));

let fail = 0;
function ok(name, cond, detail) {
  if (cond) { console.log("OK " + name); return; }
  fail += 1;
  console.log("FAIL " + name + "  " + JSON.stringify(detail === undefined ? "" : detail));
}

/** The notices the tab shows after the count answered *status* / *body*. */
async function notices(status, body) {
  const sb = {
    console, showToast() {}, t: (key) => "[" + key + "]", tOr: (key) => "[" + key + "]",
    kazmaSpace: { id: "space-1" }, kazmaGetJson: async () => null,
    fetch: async () => {
      if (status === 0) throw new Error("offline");
      return { ok: status < 400, status, json: async () => body };
    },
  };
  sb.kazmaT = (key) => sb.t(key);
  sb.window = sb;
  vm.runInNewContext(src, sb);
  const ops = sb.KazmaSettingsMixins.ops();
  await ops.loadSpaceData();
  const shown = [];
  for (const [tag] of tab.matchAll(/<(?:div|p) class="notice tone-[^>]*>/g)) {
    const when = tag.match(/x-show="([^"]*)"/)[1];
    // eslint-disable-next-line no-new-func
    if (new Function("scope", "with (scope) { return (" + when + "); }")(ops)) shown.push(tag.match(/tone-(\w+)/)[1]);
  }
  return { shown, error: ops.spaceDataError, loaded: ops.spaceDataLoaded };
}

(async () => {
  const owners = await notices(409, { ok: false, error: "owners_space" });
  ok("the admin's own space is information", owners.shown.join() === "info", owners);
  ok("and no error text is kept", owners.error === "", owners);
  for (const [status, body] of [[409, { error: "shared_data" }], [403, { error: "not_yours" }],
    [503, { error: "identity_unavailable" }], [500, {}], [0, {}]]) {
    const other = await notices(status, body);
    ok(status + " " + (body.error || "") + " stays an error", other.shown.join() === "danger" && !!other.error, other);
  }
  const fine = await notices(200, { personal: true, chats: 3 });
  ok("a counted space shows neither", fine.shown.length === 0 && fine.loaded, fine);
  process.exit(fail ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
