/* Removing an MCP server asks first (2026-10-02), and says what the server
   answered (2026-12-14).

   A removal also forgets the keys saved for the server (the vault), and the
   card's Remove sent the DELETE at the first click. removeMcpServer asks
   through kazmaConfirm, naming the server; declining sends nothing, and a
   page that cannot ask removes nothing. The delete goes through kazmaSave to
   the card's own (URL-encoded) path: the card goes and "removed" is said
   only on {"status": "ok"}; a refusal or a 500 is said as an error and the
   card stays (the htmx button toasted "removed" after any response). */
"use strict";

const assert = require("assert");
const path = require("path");

const { removeMcpServer } = require(path.join(
  __dirname, "..", "..", "kazma-ui", "kazma_ui", "static", "js", "mcp.js",
));

function fakeCard(name, endpoint) {
  const card = {
    removed: false,
    remove() { this.removed = true; },
    querySelector: (sel) => (sel === "h3" ? { textContent: `  ${name}  ` } : null),
  };
  const button = {
    disabled: false,
    getAttribute: (attr) => (attr === "data-mcp-remove" ? endpoint : null),
    closest: (sel) => (sel === ".mcp-card" ? card : null),
  };
  return { card, button };
}

(async () => {
  const requests = [];
  let reply = { status: "ok" };
  const toasts = [];
  const asked = [];
  let answer = false;
  global.window = {
    kazmaConfirm: async (opts) => { asked.push(opts); return answer; },
    // kazmaSave's contract (auth-guard.js): the body on success, else a
    // rejection carrying the server's reason, its status and its body.
    kazmaSave: async (url, opts) => {
      requests.push([url, opts && opts.method]);
      if (reply instanceof Error) throw reply;
      return reply;
    },
    showToast: (message, type) => toasts.push([type, message]),
  };
  const name = "my server";
  const url = "/api/mcp/servers/my%20server";

  // Declined: asked, with the name; nothing sent; the card stays.
  let { card, button } = fakeCard(name, url);
  await removeMcpServer(button);
  assert.strictEqual(asked.length, 1, "removal asks first");
  assert.ok(asked[0].title.includes(name), asked[0].title);
  assert.strictEqual(asked[0].danger, true);
  assert.deepStrictEqual(requests, [], "a declined removal sends nothing");
  assert.strictEqual(card.removed, false);

  // Confirmed and accepted: one DELETE to the card's own path; the card goes.
  answer = true;
  ({ card, button } = fakeCard(name, url));
  await removeMcpServer(button);
  assert.deepStrictEqual(requests, [[url, "DELETE"]]);
  assert.strictEqual(card.removed, true);
  assert.deepStrictEqual(toasts, [["success", "Server removed"]]);

  // Refused (200 {"status": "error"}, kazmaSave rejects): said, card stays.
  for (const [failure, said] of [
    [Object.assign(new Error("Removed in-memory but not persisted: disk full"), { status: 200 }),
      "Failed to remove server: Removed in-memory but not persisted: disk full"],
    [Object.assign(new Error("HTTP 500"), { status: 500, body: null }),
      "Failed to remove server: Request failed (500)"],
  ]) {
    toasts.length = 0;
    reply = failure;
    ({ card, button } = fakeCard(name, url));
    await removeMcpServer(button);
    assert.strictEqual(card.removed, false, "a failed removal keeps the card");
    assert.strictEqual(button.disabled, false, "and its button");
    assert.deepStrictEqual(toasts, [["error", said]]);
  }

  // An answer that is not {"status": "ok"} is not a removal.
  toasts.length = 0;
  reply = { status: "pending" };
  ({ card, button } = fakeCard(name, url));
  await removeMcpServer(button);
  assert.strictEqual(card.removed, false);
  assert.deepStrictEqual(toasts, [["error", "Failed to remove server: The server did not confirm the removal."]]);

  // A page that cannot ask removes nothing.
  requests.length = 0;
  reply = { status: "ok" };
  delete global.window.kazmaConfirm;
  ({ card, button } = fakeCard(name, url));
  await removeMcpServer(button);
  assert.deepStrictEqual(requests, [], "no dialog, no delete");
  assert.strictEqual(card.removed, false);

  console.log("MCP removal asks first, and says what the server answered.");
})().catch((err) => {
  console.error(err);
  process.exitCode = 1;
});
