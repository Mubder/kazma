"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { test } = require("node:test");

const source = fs.readFileSync("kazma-ui/kazma_ui/static/js/modules/dialog_guard.js", "utf8");
for (const deferred of [true, false]) {
  test("rejected discard keeps typed input, deferred=" + deferred, async () => {
    const listeners = {};
    const document = { addEventListener(name, fn) { listeners[name] = fn; } };
    const window = {
      addEventListener() {},
      async kazmaConfirm() { throw new Error("confirmation unavailable"); },
    };
    vm.runInNewContext(source.replace("export function", "function") + "\ninstallDialogGuard();",
      { window, document, setTimeout });
    const overlay = {};
    listeners.input({ target: { closest: () => overlay } });
    const guard = window.KazmaDialogGuard;
    let closed = false;
    const event = { currentTarget: deferred ? document : window };
    assert.equal(await guard.escape(event, overlay, () => { closed = true; }), false);
    assert.equal(closed, false);
    assert.equal(guard.typedIn(overlay), true);
  });
}
