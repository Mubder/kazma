/**
 * Each person's colour on the page (person_colours.js, Spaces).
 * Run: node tests/js/test_person_colours.js
 *
 * - The top line: one person's colour in a personal space; equal parts of
 *   every member's colour in a shared one, in their order, right to left in
 *   Arabic. Built from the --person-<id> tokens, never a written colour.
 * - The header chip: a dot per member, and "N people" for a shared space.
 * - A person's message row: its author's colour, own or other, the reader's
 *   own "You" tag and initial; a row of someone no longer in the space is
 *   drawn in the neutral ink; a row naming no author (written before Spaces
 *   was enforced, or whose author was in doubt) is nobody's -- the neutral
 *   ink, the start side, no "You" -- unless this tab sent it (data-own).
 *   The review of 5 Dec, M1: such a row was drawn as the reader's own, so
 *   a member saw the owner's old messages as theirs.
 * - Control: on a page that does not enforce Spaces nothing is set at all.
 */
"use strict";

const assert = require("assert");
const path = require("path");
const { makeDocument } = require("./_dom.js");

const colours = require(path.join(__dirname, "..", "..", "kazma-ui", "kazma_ui", "static", "js", "person_colours.js"));

let failures = 0;
function test(name, fn) {
  try {
    fn();
    console.log("ok   " + name);
  } catch (e) {
    failures += 1;
    console.log("FAIL " + name + "\n     " + (e && e.stack ? e.stack : e));
  }
}

function page(opts) {
  const { document, El, ROOT } = makeDocument();
  ROOT.setAttribute("dir", opts.rtl ? "rtl" : "ltr");
  const metas = { "kazma-spaces-enforced": opts.enforced ? "1" : "", "kazma-space": opts.space,
                  "kazma-account": opts.me };
  for (const [name, content] of Object.entries(metas)) {
    const meta = new El("meta");
    meta.setAttribute("name", name);
    meta.setAttribute("content", content);
    ROOT.appendChild(meta);
  }
  const byId = {};
  for (const id of ["person-line", "space-dots", "space-people"]) {
    const el = new El(id === "person-line" ? "div" : "span");
    el.setAttribute("id", id);
    el.hidden = true;
    el.style = {};
    ROOT.appendChild(el);
    byId[id] = el;
  }
  document.getElementById = (id) => byId[id] || null;
  const rows = (opts.rows || []).map((author) => {
    const row = new El("div");
    row.className = "message message-user";
    if (author === "<sent here>") row.setAttribute("data-own", "1");
    else if (author) row.setAttribute("data-author", author);
    const avatar = new El("div");
    avatar.className = "message-avatar message-avatar-user";
    avatar.textContent = "You";
    row.appendChild(avatar);
    const content = new El("div");
    content.className = "message-content";
    const meta = new El("div");
    meta.className = "message-meta";
    content.appendChild(meta);
    row.appendChild(content);
    row.ownerDocument = document;
    ROOT.appendChild(row);
    return row;
  });
  // The page's words and counts (base.html's kazmaT / kazmaCount).
  global.window = {
    kazmaT: (key, fallback) => fallback,
    kazmaCount: (key, n) => (key === "spaces.people_count" ? n + " people" : "?"),
  };
  return { document, ROOT, byId, rows };
}

const SHARED = [
  { id: "me-space", personal: true, members: [{ account: "owner", name: "Mona", colour: "sky" }] },
  { id: "trip", personal: false, members: [
    { account: "owner", name: "Mona", colour: "sky" },
    { account: "psara", name: "Sara", colour: "amber" },
  ] },
];

test("the line is one token, or equal parts in order, mirrored in RTL", () => {
  assert.strictEqual(colours.lineBackground([], false), "");
  assert.strictEqual(colours.lineBackground(["sky"], false), "var(--person-sky)");
  assert.strictEqual(colours.lineBackground(["sky", "amber"], false),
    "linear-gradient(to right, var(--person-sky) 0% 50%, var(--person-amber) 50% 100%)");
  assert.strictEqual(colours.lineBackground(["sky", "amber"], true),
    "linear-gradient(to left, var(--person-sky) 0% 50%, var(--person-amber) 50% 100%)");
  const three = colours.lineBackground(["sky", "rose", "teal"], false);
  assert.ok(three.includes("var(--person-rose) 33.333% 66.667%"), three);
  // A name not of the palette is never put in a style.
  assert.strictEqual(colours.lineBackground(["red;}", "sky"], false), "var(--person-sky)");
  assert.ok(!/#[0-9a-f]{3,6}|rgb/i.test(three));
});

test("a shared space: the line, the chip and each person's row", () => {
  const p = page({ enforced: true, space: "trip", me: "owner",
                   rows: ["owner", "psara", "pgone", "", "<sent here>"] });
  assert.strictEqual(colours.apply(p.document, SHARED), true);
  assert.strictEqual(p.ROOT.getAttribute("data-person-colours"), "on");
  assert.strictEqual(p.byId["person-line"].hidden, false);
  assert.ok(p.byId["person-line"].style.background.startsWith("linear-gradient(to right, var(--person-sky)"));
  const dots = p.byId["space-dots"].children.map((d) => d.getAttribute("data-person-colour"));
  assert.deepStrictEqual(dots, ["sky", "amber"]);
  assert.strictEqual(p.byId["space-people"].textContent, "2 people");
  assert.strictEqual(p.byId["space-people"].hidden, false);

  const [mine, sara, gone, unnamed, sent] = p.rows;
  assert.ok(mine.classList.contains("message-own") && !mine.classList.contains("message-other"));
  assert.strictEqual(mine.getAttribute("data-person-colour"), "sky");
  assert.strictEqual(mine.querySelector(".message-author").textContent, "You");
  assert.strictEqual(mine.querySelector(".message-avatar").textContent, "M");
  assert.ok(sara.classList.contains("message-other"));
  assert.strictEqual(sara.getAttribute("data-person-colour"), "amber");
  assert.strictEqual(sara.querySelector(".message-author"), null, "chat.js writes another member's name");
  assert.strictEqual(gone.getAttribute("data-person-colour"), "none");
  assert.ok(gone.classList.contains("message-other"));
  // No author named: nobody's -- never guessed to be the reader's.
  assert.ok(unnamed.classList.contains("message-other") && !unnamed.classList.contains("message-own"));
  assert.strictEqual(unnamed.getAttribute("data-person-colour"), "none");
  assert.strictEqual(unnamed.querySelector(".message-author"), null, "no You tag");
  assert.strictEqual(unnamed.querySelector(".message-avatar").textContent, "");
  // A row this tab sent (no author recorded yet): the reader's own.
  assert.ok(sent.classList.contains("message-own"));
  assert.strictEqual(sent.getAttribute("data-person-colour"), "sky");
  assert.strictEqual(sent.querySelector(".message-author").textContent, "You");
  // Marking twice adds no second tag.
  colours.mark(mine);
  assert.strictEqual(mine.querySelectorAll(".message-author").length, 1);
});

test("a personal space: the person's colour, and no count", () => {
  const p = page({ enforced: true, space: "me-space", me: "owner", rtl: true, rows: ["owner"] });
  colours.apply(p.document, SHARED);
  assert.strictEqual(p.byId["person-line"].style.background, "var(--person-sky)");
  assert.strictEqual(p.byId["space-people"].hidden, true);
  assert.strictEqual(p.byId["space-dots"].children.length, 1);
});

test("RTL: a shared space's parts run right to left", () => {
  const p = page({ enforced: true, space: "trip", me: "owner", rtl: true });
  colours.apply(p.document, SHARED);
  assert.ok(p.byId["person-line"].style.background.startsWith("linear-gradient(to left, "));
});

test("control: with Spaces off nothing is drawn or marked", () => {
  const p = page({ enforced: false, space: "trip", me: "owner", rows: ["psara"] });
  assert.strictEqual(colours.apply(p.document, SHARED), false);
  assert.strictEqual(p.ROOT.getAttribute("data-person-colours"), null);
  assert.strictEqual(p.byId["person-line"].hidden, true);
  assert.strictEqual(p.byId["space-dots"].children.length, 0);
  assert.strictEqual(p.rows[0].getAttribute("data-person-colour"), null);
  assert.ok(!p.rows[0].classList.contains("message-other"));
});

if (failures) {
  console.log(failures + " failed");
  process.exit(1);
}
console.log("all passed");
