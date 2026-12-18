/**
 * The page names its space on every call, and two tabs never mix
 * (Spaces S1-06). Run: node tests/js/test_space_scope.js
 *
 * space_scope.js adds the X-Kazma-Space header to every fetch to this
 * server and a `space` query value to event streams, sockets and links. The
 * space is the tab's (the page's meta tag, remembered in sessionStorage),
 * never the session's. The negative control keeps the space in one shared
 * place, as a session would: two tabs then send the same space.
 *
 * What a tab remembers is the account's, and only one of the person's spaces
 * (<meta name="kazma-member-spaces">) sends it anywhere: on live a tab that
 * remembered the owner's space sent the member who signed in next into it,
 * and the server refused the page (2026-12-05). Its control is the owner's
 * same tab, which still goes back to its space.
 *
 * Only on an install that enforces Spaces. On any other install the page
 * names nothing and reloads nothing: an older multi-user install's users and
 * OIDC sign-ins are members of no space, and a page that named the space it
 * was rendered for had every call after its load refused.
 */
"use strict";

const path = require("path");

const scope = require(path.join(
  __dirname, "..", "..", "kazma-ui", "kazma_ui", "static", "js", "space_scope.js"));

const ORIGIN = "https://kazma.example";
let fail = 0;
function assert(name, cond, detail) {
  if (!cond) {
    console.error("FAIL", name, detail === undefined ? "" : JSON.stringify(detail));
    fail += 1;
  } else {
    console.log("OK", name);
  }
}

/** What a tab remembers, as space_scope.js keeps it. */
function entry(account, space) {
  return JSON.stringify({ account: account, space: space });
}

/** The space a store remembers (or null), and for which account. */
function rememberedIn(store) {
  try {
    const value = JSON.parse(store["kazma.space"]);
    return value ? value.space : null;
  } catch (e) {
    return null;
  }
}

const OWNER_SPACES = ["default", "family", "layla-own", "acme"];

/** A window with one tab's page: its meta space, its own sessionStorage.
 *  `enforced` is what the page says about the install (default: enforced);
 *  `who` the signed-in account and its spaces (default: the owner's). */
function makeTab(pageSpace, href, sharedStorage, enforced, who) {
  const pageEnforces = enforced === undefined ? true : enforced;
  const person = who || { account: "owner", spaces: OWNER_SPACES };
  const sent = [];
  const store = sharedStorage || {};
  const win = {
    location: {
      origin: ORIGIN,
      host: "kazma.example",
      href: href || ORIGIN + "/chat",
      replaced: null,
      assigned: null,
      replace(url) { this.replaced = url; },
      assign(url) { this.assigned = url; },
    },
    document: {
      querySelector(sel) {
        if (sel === 'meta[name="kazma-spaces-enforced"]') {
          return { getAttribute: () => (pageEnforces ? "1" : "") };
        }
        if (sel === 'meta[name="kazma-account"]') {
          return { getAttribute: () => (pageEnforces ? person.account : "") };
        }
        if (sel === 'meta[name="kazma-member-spaces"]') {
          return person.spaces === null ? null : { getAttribute: () => (pageEnforces ? person.spaces.join(" ") : "") };
        }
        if (sel !== 'meta[name="kazma-space"]') return null;
        return { getAttribute: () => pageSpace };
      },
      getElementById: () => null,
    },
    sessionStorage: {
      getItem: (k) => (k in store ? store[k] : null),
      setItem: (k, v) => { store[k] = String(v); },
      removeItem: (k) => { delete store[k]; },
    },
    fetch(input, init) {
      const headers = new Headers((init && init.headers) || undefined);
      sent.push({ url: typeof input === "string" ? input : input.url, space: headers.get("X-Kazma-Space"), init });
      return Promise.resolve({ ok: true });
    },
    EventSource: function (url) { this.url = url; },
    WebSocket: function (url, protocols) { this.url = url; this.protocols = protocols; },
  };
  win.WebSocket.OPEN = 1;
  scope.install(win);
  return { win, sent, store };
}

// ── A chat the person moved to another space is opened there (S2-12) ─────
{
  const { win, store } = makeTab("family");
  win.kazmaSpace.openChat("default", "s & 1");
  // A path on this server, never an absolute address (Sonar S6105).
  assert("the moved chat is opened by a path on this server", win.location.assigned.charAt(0) === "/"
    && win.location.assigned.charAt(1) !== "/", win.location.assigned);
  const opened = new URL(win.location.assigned, ORIGIN);
  assert("the moved chat is opened where it lives", opened.pathname === "/chat"
    && opened.searchParams.get("s") === "s & 1" && opened.searchParams.get("space") === "default", opened.href);
  assert("and the tab stays in that space", rememberedIn(store) === "default", store);
  const other = makeTab("family");
  other.win.kazmaSpace.openChat("default", "");
  other.win.kazmaSpace.openChat("//evil.example", "s1");
  assert("no chat or no valid space: the tab stays", other.win.location.assigned === null, other.win.location);
  const off = makeTab("family", undefined, undefined, false);
  off.win.kazmaSpace.openChat("default", "s1");
  assert("nothing on an install that does not enforce Spaces", off.win.location.assigned === null);
}

// ── Every request to this server names the space ────────────────────────
{
  const { win, sent } = makeTab("family");
  win.fetch("/api/chat/sessions");
  win.fetch(ORIGIN + "/api/memory/v2/health", { method: "GET", headers: { Accept: "application/json" } });
  win.fetch("/api/chat/stream", { method: "POST", body: "{}" });
  assert("a relative fetch names the space", sent[0].space === "family", sent[0]);
  assert("an absolute same-origin fetch names the space", sent[1].space === "family", sent[1]);
  assert("the caller's own headers are kept",
    new Headers(sent[1].init.headers).get("Accept") === "application/json");
  assert("a POST names the space and keeps its body",
    sent[2].space === "family" && sent[2].init.body === "{}" && sent[2].init.method === "POST", sent[2]);

  win.fetch("https://elsewhere.example/api/x");
  assert("another site is never told the space", sent[3].space === null, sent[3]);

  win.fetch("/api/x", { headers: { "X-Kazma-Space": "chosen" } });
  assert("a caller that names a space itself is not overridden", sent[4].space === "chosen", sent[4]);

  const es = new win.EventSource("/api/swarm/tasks/t1/stream");
  assert("an event stream carries the space in its address",
    es.url === "/api/swarm/tasks/t1/stream?space=family", es.url);
  const es2 = new win.EventSource("/api/x?a=1#frag");
  assert("an address keeps its own query and fragment", es2.url === "/api/x?a=1&space=family#frag", es2.url);
  const ws = new win.WebSocket("wss://kazma.example/ws/chat/abc", ["p"]);
  assert("a socket carries the space", ws.url === "wss://kazma.example/ws/chat/abc?space=family", ws.url);
  assert("a socket keeps its protocols and constants",
    ws.protocols[0] === "p" && win.WebSocket.OPEN === 1);
  const foreign = new win.WebSocket("wss://elsewhere.example/ws");
  assert("a socket to another host is not told the space",
    foreign.url === "wss://elsewhere.example/ws", foreign.url);

  assert("a link gets the space", win.kazmaSpace.url("/api/chat/files/f1") === "/api/chat/files/f1?space=family");
  assert("a link that names a space keeps it",
    win.kazmaSpace.url("/api/chat/files/f1?space=other") === "/api/chat/files/f1?space=other");
  assert("an off-site link is left alone",
    win.kazmaSpace.url("https://elsewhere.example/x") === "https://elsewhere.example/x");
  assert("the tab knows its space", win.kazmaSpace.id === "family");
}

// ── A page with no space names none ─────────────────────────────────────
{
  const { win, sent } = makeTab("");
  win.fetch("/api/auth/status");
  assert("the login page sends no space", sent[0].space === null, sent[0]);
  for (const bad of ["Family", "../x", "a b", "x".repeat(65)]) {
    const tab = makeTab(bad);
    tab.win.fetch("/api/x");
    assert("a malformed space is never sent: " + bad, tab.sent[0].space === null, tab.sent[0]);
  }
}

// ── Two tabs in two spaces do not mix ───────────────────────────────────
{
  const a = makeTab("family");
  const b = makeTab("layla-own");
  a.win.fetch("/api/chat/sessions");
  b.win.fetch("/api/chat/sessions");
  a.win.fetch("/api/chat/sessions");
  assert("tab A always names its own space",
    a.sent.every((s) => s.space === "family"), a.sent.map((s) => s.space));
  assert("tab B always names its own space",
    b.sent.every((s) => s.space === "layla-own"), b.sent.map((s) => s.space));
}

// ── A tab stays in its space across a reload or a bare link ─────────────
{
  const store = {};
  const first = makeTab("family", ORIGIN + "/chat?space=family", store);
  assert("the tab remembers its space", rememberedIn(store) === "family", store);
  assert("and for whose sign-in", JSON.parse(store["kazma.space"]).account === "owner", store);
  assert("no reload when the page matches the tab", first.win.location.replaced === null);

  // The same tab opens /memory with no space: the server drew the person's
  // first space. The page loads again for the tab's space instead.
  const second = makeTab("default", ORIGIN + "/memory", store);
  assert("a bare link reloads the page for the tab's space",
    second.win.location.replaced === "/memory?space=family", second.win.location.replaced);

  // A link that names a space is a choice: the tab moves to it.
  const third = makeTab("default", ORIGIN + "/memory?space=default", store);
  assert("a link that names a space wins", third.win.location.replaced === null);
  assert("and the tab remembers the new space", rememberedIn(store) === "default", store);

  third.win.kazmaSpace.switchTo("family");
  assert("switching loads the page for the chosen space",
    third.win.location.assigned === "/memory?space=family", third.win.location.assigned);
  third.win.location.assigned = null;
  third.win.kazmaSpace.switchTo("Bad Id");
  assert("a malformed space is not switched to", third.win.location.assigned === null);
}

// ── An install that does not enforce Spaces: the page is as it was ──────
{
  const { win, sent, store } = makeTab("default", ORIGIN + "/chat", {}, false);
  win.fetch("/api/chat/sessions");
  win.fetch("/api/chat/stream", { method: "POST", body: "{}" });
  assert("not enforced: a fetch names no space",
    sent.every((s) => s.space === null), sent.map((s) => s.space));
  const es = new win.EventSource("/api/swarm/tasks/t1/stream");
  assert("not enforced: an event stream's address is unchanged",
    es.url === "/api/swarm/tasks/t1/stream", es.url);
  const ws = new win.WebSocket("wss://kazma.example/ws/chat/abc");
  assert("not enforced: a socket's address is unchanged",
    ws.url === "wss://kazma.example/ws/chat/abc", ws.url);
  assert("not enforced: a link is unchanged",
    win.kazmaSpace.url("/api/chat/files/f1") === "/api/chat/files/f1");
  assert("not enforced: the page still knows the space it was drawn for",
    win.kazmaSpace.id === "default");
  assert("not enforced: nothing is remembered for the tab", !("kazma.space" in store), store);
  win.kazmaSpace.switchTo("family");
  assert("not enforced: there is nothing to switch to", win.location.assigned === null);

  // The tab was used by a user of tenant "acme"; now another sign-in's page
  // loads in it, drawn for "default". The page stays where the server put it.
  const stale = { "kazma.space": entry("owner", "acme") };
  const next = makeTab("default", ORIGIN + "/memory", stale, false);
  assert("not enforced: a space remembered from another sign-in reloads nothing",
    next.win.location.replaced === null, next.win.location.replaced);
  next.win.fetch("/api/memory/v2/health");
  assert("not enforced: and its calls name no space", next.sent[0].space === null, next.sent[0]);

  // Control: the same tab on a page that names its space whatever the
  // install is (the script as first written) is sent to the old space, and
  // names the drawn one on every call: what an older install then refused.
  const control = makeTab("default", ORIGIN + "/memory", { "kazma.space": entry("owner", "acme") }, true);
  assert("control: naming regardless of the install sends the tab to the old space",
    control.win.location.replaced === "/memory?space=acme", control.win.location.replaced);
  const naming = makeTab("default", ORIGIN + "/chat", {}, true);
  naming.win.fetch("/api/chat/sessions");
  assert("control: naming regardless of the install names the drawn space",
    naming.sent[0].space === "default", naming.sent[0]);
}

// ── A tab's space is its account's (live, 2026-12-05) ───────────────────
{
  const LAYLA = { account: "layla", spaces: ["layla-own", "family"] };
  // The owner's tab remembered the owner's space; the member signs in in the
  // same tab and the server draws /chat for the member's own space.
  const store = {};
  makeTab("default", ORIGIN + "/chat?space=default", store);
  assert("the owner's tab remembers the owner's space", rememberedIn(store) === "default", store);
  const member = makeTab("layla-own", ORIGIN + "/chat", store, true, LAYLA);
  assert("the member's page stays in the member's own space", member.win.location.replaced === null,
    member.win.location.replaced);
  assert("and the tab now remembers the member's space, as theirs",
    rememberedIn(store) === "layla-own" && JSON.parse(store["kazma.space"]).account === "layla", store);
  member.win.fetch("/api/chat/sessions");
  assert("and the member's calls name the member's space", member.sent[0].space === "layla-own", member.sent[0]);

  // Control: the owner's same tab, with the owner's entry, still goes back
  // to the space it remembers.
  const owners = { "kazma.space": entry("owner", "family") };
  const owner = makeTab("default", ORIGIN + "/chat", owners);
  assert("control: the owner's tab goes back to the owner's remembered space",
    owner.win.location.replaced === "/chat?space=family", owner.win.location.replaced);

  // Control: the same entry read for the account it names does steer, so the
  // member's case above is decided by the account, not by chance.
  assert("control: the owner's entry answers the owner",
    scope.remembered({ getItem: () => entry("owner", "default"), removeItem() {} }, "owner") === "default");
  assert("and never another account",
    scope.remembered({ getItem: () => entry("owner", "default"), removeItem() {} }, "layla") === "");

  // An entry of the old form (a bare id: no account) is dropped.
  const old = { "kazma.space": "default" };
  const fromOld = makeTab("layla-own", ORIGIN + "/memory", old, true, LAYLA);
  assert("an entry that names no account sends the page nowhere", fromOld.win.location.replaced === null);
  assert("and is replaced by this account's", rememberedIn(old) === "layla-own", old);

  // The person's own entry for a space they are no longer in: dropped.
  const left = { "kazma.space": entry("layla", "family") };
  const out = makeTab("layla-own", ORIGIN + "/memory", left, true, { account: "layla", spaces: ["layla-own"] });
  assert("a space the person is not in any more sends the page nowhere", out.win.location.replaced === null,
    out.win.location.replaced);
  assert("and is forgotten", rememberedIn(left) === "layla-own", left);

  // A page that does not say the person's spaces trusts no entry.
  const unsaid = { "kazma.space": entry("layla", "family") };
  const quiet = makeTab("layla-own", ORIGIN + "/memory", unsaid, true, { account: "layla", spaces: null });
  assert("no list of spaces: no remembered space is gone to", quiet.win.location.replaced === null);

  // A page drawn for no account remembers nothing and goes nowhere.
  const none = { "kazma.space": entry("owner", "family") };
  const anon = makeTab("default", ORIGIN + "/chat", none, true, { account: "", spaces: ["default", "family"] });
  assert("no account: the page goes nowhere", anon.win.location.replaced === null);
  assert("and nothing is remembered for the tab", !("kazma.space" in none), none);

  // Signing out forgets the tab's space.
  const out2 = {};
  const tab = makeTab("family", ORIGIN + "/chat?space=family", out2);
  assert("before signing out the tab remembers", rememberedIn(out2) === "family", out2);
  tab.win.kazmaSpace.forget();
  assert("signing out forgets the tab's space", !("kazma.space" in out2), out2);
}

// ── What a page keeps about where the person is names account and space ─
{
  assert("enforced: a key names the account and the space",
    scope.storageKey("kazma.chatSessionId", "layla", "family", true) === "kazma.chatSessionId:layla:family");
  assert("not enforced: the key is as it was",
    scope.storageKey("kazma.chatSessionId", "", "default", false) === "kazma.chatSessionId");
  assert("a malformed account or space is never part of a key",
    scope.storageKey("k", "../x", "Bad Id", true) === "k:-:-");
  const owner = makeTab("default", ORIGIN + "/chat?space=default", {});
  const member = makeTab("layla-own", ORIGIN + "/chat", {}, true, { account: "layla", spaces: ["layla-own"] });
  const team = makeTab("family", ORIGIN + "/chat?space=family", {});
  const keys = [owner, member, team].map((t) => t.win.kazmaSpace.storageKey("kazma.chatSessionId"));
  assert("two accounts and two spaces keep apart", new Set(keys).size === 3, keys);
  const off = makeTab("default", ORIGIN + "/chat", {}, false);
  assert("the page of an install that does not enforce Spaces keeps its old key",
    off.win.kazmaSpace.storageKey("kazma.chatSessionId") === "kazma.chatSessionId");
}

// ── Negative control: a space kept where every tab reads it mixes them ───
{
  // What keeping the space in the session would do: one value for the
  // browser, so the tab that switched last decides for both.
  const session = { space: "family" };
  function sessionFetch(log) {
    return scope.wrapFetch((input, init) => {
      log.push(new Headers(init.headers).get("X-Kazma-Space"));
      return Promise.resolve();
    }, () => session.space, ORIGIN);
  }
  const logA = [];
  const logB = [];
  const fetchA = sessionFetch(logA);
  const fetchB = sessionFetch(logB);
  fetchA("/api/chat/sessions");
  session.space = "layla-own"; // tab B switches
  fetchB("/api/chat/sessions");
  fetchA("/api/chat/sessions"); // tab A's next call
  assert("control: with one shared space, tab A's call lands in tab B's space",
    logA[0] === "family" && logA[1] === "layla-own", logA);
}

// The menu shows the current space, including a single personal space.
function fakeMenu() {
  const doc = {createElement: () => ({
    attrs: {}, children: [], listeners: {},
    append(...nodes) { this.children.push(...nodes); },
    setAttribute(key, value) { this.attrs[key] = value; },
    addEventListener(name, fn) { this.listeners[name] = fn; },
  })};
  return {
    children: [], ownerDocument: doc,
    get firstChild() { return this.children[0]; },
    replaceChildren() { this.children = []; },
    append(node) { this.children.push(node); },
  };
}
{
  const words = {label: "My Space", personal: "Personal", shared: "Shared"};
  const chosen = [];
  const one = fakeMenu();
  assert("one space: checked with its kind",
    scope.fillSwitcher(one, [{ id: "default", name: "", personal: true }], "default", (id) => chosen.push(id), words)
    && one.firstChild.attrs["aria-checked"] === "true" && one.firstChild.children[1].textContent === "Personal");

  const two = fakeMenu();
  const shown = scope.fillSwitcher(two, [
    { id: "default", name: "", personal: true },
    { id: "family", name: "<b>Family</b>", personal: false },
    { id: "Bad Id", name: "x", personal: false },
  ], "family", (id) => chosen.push(id), words);
  assert("two spaces: the switcher is shown", shown && two.children[1].attrs.role === "menuitemradio");
  assert("a malformed space is not offered", two.children.length === 2, two.children.length);
  assert("a personal space with no name takes the page's word", two.children[0].children[0].textContent === "My Space");
  assert("a space's name is set as text, never as markup", two.children[1].children[0].textContent === "<b>Family</b>");
  assert("the tab's space is the chosen option", two.children[1].attrs["aria-checked"] === "true" && two.children[0].attrs["aria-checked"] === "false");
  two.children[0].listeners.click();
  assert("choosing a space asks to switch to it", chosen.length === 1 && chosen[0] === "default", chosen);
}

// ── The header says which space and which kind (Spaces S2-12) ────────────
{
  const WORDS = { "data-personal": "Personal", "data-shared": "Shared", "data-project": "Shared, with a project",
    "data-personal-label": "My Space" };
  function fakeDoc(switcherShown) {
    const els = {};
    for (const id of ["space-kind", "space-name", "new-private-chat", "space-switcher"]) {
      els[id] = {
        hidden: id === "space-switcher" ? !switcherShown : true,
        textContent: "",
        attrs: {},
        getAttribute(name) { return WORDS[name] || this.attrs[name] || null; },
        setAttribute(name, value) { this.attrs[name] = value; },
      };
    }
    return { els, getElementById: (id) => els[id] || null };
  }
  const SPACES = [
    { id: "layla-own", name: "", personal: true, kind: "sandboxed" },
    { id: "family", name: "Family", personal: false, kind: "sandboxed" },
    { id: "dev", name: "<b>Dev</b>", personal: false, kind: "host" },
  ];

  const own = fakeDoc(true);
  const mine = scope.showSpace(own, SPACES, "layla-own");
  assert("in the personal space the kind is personal",
    own.els["space-kind"].textContent === "Personal" && own.els["space-kind"].hidden === false);
  assert("no private chat offered in the personal space", own.els["new-private-chat"].hidden === true);
  assert("the personal space is found", mine && mine.id === "layla-own");
  assert("with a switcher, the name is the switcher's to show", own.els["space-name"].hidden === false && own.els["space-name"].textContent === "My Space");

  const family = fakeDoc(true);
  scope.showSpace(family, SPACES, "family");
  assert("a plain shared space says shared", family.els["space-kind"].textContent === "Shared"
    && family.els["space-kind"].attrs["data-kind"] === "shared");
  assert("a shared space offers a new private chat", family.els["new-private-chat"].hidden === false);

  const dev = fakeDoc(false);
  scope.showSpace(dev, [SPACES[0], SPACES[2]].slice(1), "dev");
  assert("a shared space with a project folder says so",
    dev.els["space-kind"].textContent === "Shared, with a project");
  assert("with no switcher the name is shown, as text",
    dev.els["space-name"].hidden === false && dev.els["space-name"].textContent === "<b>Dev</b>");
  assert("no personal space known: no private chat offered", dev.els["new-private-chat"].hidden === true);

  const lone = fakeDoc(false);
  scope.showSpace(lone, [SPACES[0]], "layla-own");
  assert("one personal space with no name takes the page's word",
    lone.els["space-name"].textContent === "My Space" && lone.els["space-name"].hidden === false);
}

// ── A person's own space reads "My Space", whatever it was named (2026-12) ──
// The admin's People page makes a person's personal space named after them;
// on live (11 Dec) a member's header read their own name where the owner's
// read "My Space". The page's word wins for the person's own space, in each
// language; a shared space keeps its name.
{
  const NAMED = [
    { id: "p-rehearsal", name: "Rehearsal Member", personal: true, kind: "sandboxed" },
    { id: "family", name: "Family", personal: false, kind: "sandboxed" },
  ];
  for (const [lang, word] of [["en", "My Space"], ["ar", "مساحتي"]]) {
    const select = fakeMenu();
    scope.fillSwitcher(select, NAMED, "p-rehearsal", () => {}, {label: word});
    assert(`${lang}: the switcher calls the person's own named space by the page's word`,
      select.children[0].children[0].textContent === word, select.children[0].children[0].textContent);
    assert(`${lang}: a shared space keeps its name in the switcher`, select.children[1].children[0].textContent === "Family");

    const els = {};
    for (const id of ["space-kind", "space-name", "new-private-chat", "space-switcher"]) {
      els[id] = {
        hidden: id === "space-switcher", textContent: "", attrs: {},
        getAttribute(name) {
          if (name === "data-personal-label") return word;
          return { "data-personal": "Personal", "data-shared": "Shared" }[name] || this.attrs[name] || null;
        },
        setAttribute(name, value) { this.attrs[name] = value; },
      };
    }
    const doc = { getElementById: (id) => els[id] || null };
    scope.showSpace(doc, [NAMED[0]], "p-rehearsal");
    assert(`${lang}: the header calls the person's own named space by the page's word`,
      els["space-name"].textContent === word && els["space-name"].hidden === false, els["space-name"].textContent);
    const shared = { getElementById: (id) => els[id] || null };
    scope.showSpace(shared, NAMED, "family");
    assert(`${lang}: the header calls a shared space by its name`, els["space-name"].textContent === "Family");
  }
  assert("spaceLabel: own space is the word", scope.spaceLabel(NAMED[0], "My Space") === "My Space");
  assert("spaceLabel: a shared space is its name", scope.spaceLabel(NAMED[1], "My Space") === "Family");
  assert("spaceLabel: a shared space with no name is its id",
    scope.spaceLabel({ id: "x-1", name: "", personal: false }, "My Space") === "x-1");
}

// ── An address the browser requests by itself names the space (2026-12-18)
// A chat picture drawn as a bare <img> carried no header: a person in two
// spaces had it refused (400 space_required) and saw an empty box. The one
// helper, window.kazmaSpaceUrl, names the space; a template's fixed link
// carries data-space-named and is named when the page is there.
{
  function linkDoc(links) {
    return {
      querySelectorAll: (sel) => (sel === "[data-space-named]" ? links : []),
    };
  }
  function link(attrs) {
    return {
      attrs: Object.assign({}, attrs),
      getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; },
      setAttribute(name, value) { this.attrs[name] = value; },
    };
  }
  const { win } = makeTab("family");
  assert("kazmaSpaceUrl names the tab's space",
    win.kazmaSpaceUrl("/api/chat/files/f1") === "/api/chat/files/f1?space=family");
  assert("kazmaSpaceUrl keeps a download's own query",
    win.kazmaSpaceUrl("/api/chat/files/f1?download=1") === "/api/chat/files/f1?download=1&space=family");
  assert("kazmaSpaceUrl leaves another site alone",
    win.kazmaSpaceUrl("https://elsewhere.example/x") === "https://elsewhere.example/x");
  const exportLink = link({ href: "/api/memory/v2/export", "data-space-named": "" });
  const img = link({ src: "/api/chat/files/f2", "data-space-named": "" });
  const named = win.kazmaSpace.nameLinks(linkDoc([exportLink, img]));
  assert("a template's fixed link is named", exportLink.attrs.href === "/api/memory/v2/export?space=family", exportLink.attrs);
  assert("a template's fixed image is named", img.attrs.src === "/api/chat/files/f2?space=family", img.attrs);
  assert("and named once", named === 2 && win.kazmaSpace.nameLinks(linkDoc([exportLink, img])) === 0);
  // Negative control: a link with no mark is not this helper's to change.
  assert("the helper names only what it is given", scope.nameLinks(linkDoc([]), "family", ORIGIN) === 0);

  const off = makeTab("default", ORIGIN + "/chat", {}, false);
  assert("not enforced: kazmaSpaceUrl gives the address back",
    off.win.kazmaSpaceUrl("/api/chat/files/f1") === "/api/chat/files/f1");
  const kept = link({ href: "/api/memory/v2/export", "data-space-named": "" });
  assert("not enforced: a fixed link is unchanged",
    off.win.kazmaSpace.nameLinks(linkDoc([kept])) === 0 && kept.attrs.href === "/api/memory/v2/export");

  // A tab that reloads for its remembered space has no kazmaSpace yet: the
  // helper is still there and changes nothing.
  const store = { "kazma.space": entry("owner", "family") };
  const reloading = makeTab("default", ORIGIN + "/memory", store);
  assert("a reloading page has the helper", typeof reloading.win.kazmaSpaceUrl === "function"
    && reloading.win.kazmaSpace === undefined
    && reloading.win.kazmaSpaceUrl("/api/x") === "/api/x");
}

// ── Every navigation is a path on this server (Sonar S6105, 2026-12-18) ─
// The tab's remembered space comes from its storage, and the page's address
// from its location: neither may send the tab to another host. Each place
// that moves the tab (the reload into the remembered space, switching,
// opening a moved chat, a new private chat) goes to a path built by
// spacePath -- pathname, query, fragment -- or nowhere.
{
  for (const bad of ["//evil.example", "evil.example/x", "Family", "a b", "", "x".repeat(65)]) {
    const store = { "kazma.space": entry("owner", bad) };
    const tab = makeTab("default", ORIGIN + "/memory", store, true,
      { account: "owner", spaces: OWNER_SPACES.concat([bad]) });
    assert("a remembered space that is no space id never navigates: " + JSON.stringify(bad),
      tab.win.location.replaced === null && tab.win.location.assigned === null, tab.win.location);
  }
  // The page's own address begins "//host" in its path: the way back to the
  // tab's space stays on this server.
  const store = { "kazma.space": entry("owner", "family") };
  const odd = makeTab("default", ORIGIN + "//evil.example/memory?x=1#top", store);
  assert("a path that begins '//' never becomes another host",
    odd.win.location.replaced === "/evil.example/memory?x=1&space=family#top", odd.win.location.replaced);
  const { win } = makeTab("family");
  for (const bad of ["//evil.example", "https://evil.example/", "Bad Id"]) {
    win.kazmaSpace.switchTo(bad);
    win.kazmaSpace.openChat(bad, "s1");
  }
  assert("switching or opening a chat in no valid space goes nowhere", win.location.assigned === null, win.location);
  win.kazmaSpace.openChat("default", "//evil.example");
  assert("a chat id is a query value, never an address",
    win.location.assigned === "/chat?s=%2F%2Fevil.example&space=default", win.location.assigned);
  assert("spacePath: another site is not this server's", scope.spacePath("https://evil.example/x", ORIGIN, "family") === "");
  assert("spacePath: no space id, no path", scope.spacePath("/chat", ORIGIN, "//evil.example") === "");
  assert("spacePath: this server's page in a space",
    scope.spacePath(ORIGIN + "/memory?a=1#f", ORIGIN, "family") === "/memory?a=1&space=family#f");
  // Negative control: the address the old reload built from the page's own
  // location was absolute, and a path that began "//" stayed "//" as a path.
  const old = new URL(ORIGIN + "//evil.example/memory");
  old.searchParams.set("space", "family");
  assert("negative control: the old target was an absolute address with a '//' path",
    old.toString().indexOf(ORIGIN + "//evil.example") === 0 && old.pathname.indexOf("//") === 0);
}

process.exit(fail ? 1 : 0);
