/**
 * Resizable columns (static/js/modules/resizable_columns.js): one resizer for
 * every side-by-side layout (the owner, 2026-12-04).
 * Run: node tests/js/test_resizable_columns.js
 *
 * Held here, in node with a small fake page:
 * - a width is held inside the column's range and leaves the rest of the
 *   layout its `mainMin`;
 * - the drag and the arrow keys follow the layout's direction: in RTL a
 *   start column sits on the right of its handle;
 * - Home/End go to the min and the max, Enter and a double click reset;
 * - a stored value that is broken or out of range is dropped (the default
 *   stands) and a good one is applied before first paint, as one <style>;
 * - the registry is sane (each column's variable, range and side);
 * - a later drag is the pointer's: a fit pass mid-drag (the layout's box
 *   resized) leaves the dragged width, and a lost capture ends the drag.
 *
 * Negative controls: the module with its RTL flip removed, and with its
 * range check removed, each fail the check that holds the real one.
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const root = path.resolve(__dirname, "..", "..");
const SRC = fs.readFileSync(
  path.join(root, "kazma-ui", "kazma_ui", "static", "js", "modules", "resizable_columns.js"), "utf8",
).replace(/\r\n/g, "\n");

let fail = 0;
function ok(name, cond, detail) {
  if (cond) { console.log("ok  ", name); return; }
  fail += 1;
  console.error("FAIL", name, detail === undefined ? "" : detail);
}

/** Pure functions: the module's CommonJS face. */
function loadApi(src) {
  const sandbox = { module: { exports: {} }, isFinite: undefined };
  vm.runInNewContext(src, sandbox);
  return sandbox.module.exports;
}

function makeStorage(init) {
  const data = new Map(Object.entries(init || {}));
  return {
    data,
    getItem(k) { return data.has(k) ? data.get(k) : null; },
    setItem(k, v) { data.set(k, String(v)); },
    removeItem(k) { data.delete(k); },
  };
}

/**
 * A fake page: one layout box of `layoutWidth` holding a column panel of
 * `panelWidth` and its handle, in direction `dir`.
 */
function makePage({ storage, dir = "ltr", id = "ide-tree", layoutWidth = 1200, panelWidth = 260, panelClass = "", innerWidth = 1400 } = {}) {
  const listeners = {};
  const styles = {};
  const head = { children: [], appendChild(el) { this.children.push(el); } };
  const layout = {
    children: [],
    getBoundingClientRect() { return { width: layoutWidth }; },
  };
  const panel = {
    parentElement: layout,
    classList: { contains(c) { return c === panelClass; } },
    hasAttribute(a) { return a === "data-col-panel"; },
    getBoundingClientRect() { return { width: panelWidth }; },
  };
  const attrs = { "data-col": id };
  const handle = {
    classList: { add() {}, remove() {}, contains() { return false; } },
    getAttribute(a) { return a in attrs ? attrs[a] : null; },
    setAttribute(a, v) { attrs[a] = String(v); },
    hasAttribute(a) { return a in attrs; },
    getClientRects() { return [1]; },
    closest() { return handle; },
    setPointerCapture() {},
    attrs,
  };
  layout.children = [panel, handle];
  const document = {
    readyState: "complete",
    head,
    body: {},
    documentElement: { getAttribute() { return dir; }, classList: { add() {}, remove() {} } },
    addEventListener(type, fn) { (listeners[type] = listeners[type] || []).push(fn); },
    getElementById(i) { return styles[i] || null; },
    createElement() {
      const el = { textContent: "" };
      Object.defineProperty(el, "id", { set(v) { styles[v] = el; }, get() { return "x"; } });
      return el;
    },
    querySelector(sel) { return sel.indexOf("data-col-panel") >= 0 ? panel : null; },
    querySelectorAll(sel) { return sel.indexOf(".col-resizer") >= 0 ? [handle] : []; },
  };
  const window = {
    document,
    localStorage: storage,
    innerWidth,
    getComputedStyle() { return { direction: dir }; },
    addEventListener() {},
    setTimeout(fn) { fn(); },
  };
  window.window = window;
  return { window, document, listeners, styles, handle, panel };
}

function boot(page, src) {
  page.window.isFinite = () => { throw new Error("coercive width check"); };
  vm.runInNewContext(src || SRC, page.window);
  return page.window.KazmaColumns;
}

function fire(page, type, ev) {
  (page.listeners[type] || []).forEach((fn) => fn(Object.assign({
    preventDefault() {}, target: page.handle, button: 0, pointerId: 1,
  }, ev)));
}

const api = loadApi(SRC);
const C = api.COLUMNS;

// ---- the registry ----------------------------------------------------------
for (const id of Object.keys(C)) {
  const s = C[id];
  ok(`${id}: its variable is --col-${id}`, s.cssVar === `--col-${id}`, s.cssVar);
  ok(`${id}: a range`, s.min > 0 && s.min < s.max, [s.min, s.max]);
  ok(`${id}: a side`, s.side === "start" || s.side === "end", s.side);
  ok(`${id}: room for the rest`, s.mainMin >= 240, s.mainMin);
}
ok("every id has a dash and no dot (not a catalog key)", Object.keys(C).every((id) => /^[a-z0-9]+(-[a-z0-9]+)+$/.test(id)));

// ---- clamping --------------------------------------------------------------
ok("below the min is the min", api.clampWidth("ide-tree", 20, 0) === C["ide-tree"].min);
ok("above the max is the max", api.clampWidth("ide-tree", 5000, 0) === C["ide-tree"].max);
ok("inside the range stays", api.clampWidth("ide-tree", 300, 0) === 300);
ok("the rest keeps its mainMin", api.clampWidth("ide-tree", 500, 700) === 700 - C["ide-tree"].mainMin);
ok("never below the min even with no room", api.clampWidth("ide-tree", 500, 100) === C["ide-tree"].min);
ok("not a number is the min", api.clampWidth("ide-tree", NaN, 0) === C["ide-tree"].min);
ok("an unknown column is 0", api.clampWidth("nope-nope", 300, 0) === 0);

// ---- a stored value --------------------------------------------------------
ok("a whole number in range is kept", api.parseStored("ide-tree", "300") === 300);
ok("spaces around it are fine", api.parseStored("ide-tree", " 300 ") === 300);
for (const bad of ["300px", "abc", "", "1e3", "-5", "30.5", "99999", "10", "null", "{}"]) {
  ok(`broken stored value ${JSON.stringify(bad)} falls back`, api.parseStored("ide-tree", bad) === null);
}
ok("a missing value falls back", api.parseStored("ide-tree", null) === null);

// ---- direction -------------------------------------------------------------
ok("LTR start: moving right widens", api.widthDelta("start", "ltr", 10) === 10);
ok("RTL start: moving right narrows", api.widthDelta("start", "rtl", 10) === -10);
ok("LTR end: moving right narrows", api.widthDelta("end", "ltr", 10) === -10);
ok("RTL end: moving right widens", api.widthDelta("end", "rtl", 10) === 10);

// ---- keys ------------------------------------------------------------------
ok("ArrowRight in LTR widens a start column by a step",
  api.keyWidth("ide-tree", "ArrowRight", false, 300, "ltr", 0) === 300 + api.STEP);
ok("ArrowRight in RTL narrows a start column",
  api.keyWidth("ide-tree", "ArrowRight", false, 300, "rtl", 0) === 300 - api.STEP);
ok("ArrowLeft in RTL widens a start column",
  api.keyWidth("ide-tree", "ArrowLeft", false, 300, "rtl", 0) === 300 + api.STEP);
ok("ArrowLeft in LTR widens an end column",
  api.keyWidth("ide-chat", "ArrowLeft", false, 400, "ltr", 0) === 400 + api.STEP);
ok("Shift takes the big step",
  api.keyWidth("ide-tree", "ArrowRight", true, 300, "ltr", 0) === 300 + api.BIG_STEP);
ok("Home is the min", api.keyWidth("ide-tree", "Home", false, 300, "ltr", 0) === C["ide-tree"].min);
ok("End is the max the room allows", api.keyWidth("ide-tree", "End", false, 300, "ltr", 800) === 800 - C["ide-tree"].mainMin);
ok("a step never passes the max", api.keyWidth("ide-tree", "ArrowRight", false, C["ide-tree"].max, "ltr", 0) === C["ide-tree"].max);
ok("another key is not the resizer's", api.keyWidth("ide-tree", "a", false, 300, "ltr", 0) === null);

// ---- before first paint ----------------------------------------------------
{
  const storage = makeStorage({
    "kazma.col.ide-tree": "300",
    "kazma.col.ide-chat": "banana",
    "kazma.col.documents-list": "5000",
    "kazma.col.unrelated": "300",
  });
  const page = makePage({ storage });
  boot(page);
  const css = page.styles["kazma-column-widths"] && page.styles["kazma-column-widths"].textContent;
  ok("a good stored width is applied at once", /--col-ide-tree:300px/.test(css || ""), css);
  ok("as one rule that outranks :root", /^html:root\{/.test(css || ""), css);
  ok("a broken stored width is not applied", !/--col-ide-chat/.test(css), css);
  ok("an out-of-range stored width is not applied", !/--col-documents-list/.test(css), css);
  ok("a broken stored width is dropped", !storage.data.has("kazma.col.ide-chat"));
  ok("an out-of-range stored width is dropped", !storage.data.has("kazma.col.documents-list"));
  ok("a key that is not a column is left alone", storage.data.get("kazma.col.unrelated") === "300");
  ok("the handle gets its aria values", page.handle.attrs["aria-valuenow"] === "300"
    && page.handle.attrs["aria-valuemin"] === String(C["ide-tree"].min), page.handle.attrs);
}
{
  const page = makePage({ storage: null });
  page.window.localStorage = undefined;
  let threw = false;
  try { boot(page); } catch (e) { threw = e; }
  ok("no storage (private mode) does not break the page", !threw, threw);
}

// ---- the keyboard, through the page's listener ------------------------------
for (const [dir, key, expect] of [["ltr", "ArrowRight", 260 + 16], ["rtl", "ArrowRight", 260 - 16], ["rtl", "ArrowLeft", 260 + 16]]) {
  const storage = makeStorage();
  const page = makePage({ storage, dir });
  boot(page);
  fire(page, "keydown", { key });
  ok(`${dir} ${key}: stored ${expect}`, storage.getItem("kazma.col.ide-tree") === String(expect), storage.getItem("kazma.col.ide-tree"));
  ok(`${dir} ${key}: aria-valuenow follows`, page.handle.attrs["aria-valuenow"] === String(expect), page.handle.attrs["aria-valuenow"]);
}
{
  const storage = makeStorage({ "kazma.col.ide-tree": "400" });
  const page = makePage({ storage });
  boot(page);
  fire(page, "keydown", { key: "Enter" });
  ok("Enter forgets the stored width", storage.getItem("kazma.col.ide-tree") === null);
  ok("and the column takes its layout's own width", !/--col-ide-tree/.test(page.styles["kazma-column-widths"].textContent));
}
{
  const storage = makeStorage({ "kazma.col.ide-tree": "400" });
  const page = makePage({ storage });
  boot(page);
  fire(page, "dblclick", {});
  ok("a double click forgets the stored width", storage.getItem("kazma.col.ide-tree") === null);
}
{
  const storage = makeStorage();
  const page = makePage({ storage });
  boot(page);
  page.handle.getClientRects = () => [];
  fire(page, "keydown", { key: "ArrowRight" });
  ok("a hidden handle (stacked columns) does nothing", storage.getItem("kazma.col.ide-tree") === null);
}

// ---- dragging --------------------------------------------------------------
for (const [dir, dx, expect] of [["ltr", 40, 300], ["rtl", 40, 220], ["rtl", -40, 300]]) {
  const storage = makeStorage();
  const page = makePage({ storage, dir });
  boot(page);
  fire(page, "pointerdown", { clientX: 500 });
  fire(page, "pointermove", { clientX: 500 + dx });
  ok(`${dir} drag ${dx}: the width follows while dragging`, /--col-ide-tree:/.test(page.styles["kazma-column-widths"].textContent)
    && storage.getItem("kazma.col.ide-tree") === null);
  fire(page, "pointerup", {});
  ok(`${dir} drag ${dx}: kept on release`, storage.getItem("kazma.col.ide-tree") === String(expect), storage.getItem("kazma.col.ide-tree"));
}
{
  const storage = makeStorage();
  const page = makePage({ storage, layoutWidth: 700 });
  boot(page);
  fire(page, "pointerdown", { clientX: 500 });
  fire(page, "pointermove", { clientX: 2000 });
  fire(page, "pointerup", {});
  ok("a drag never takes the main area's room", storage.getItem("kazma.col.ide-tree") === String(700 - C["ide-tree"].mainMin),
    storage.getItem("kazma.col.ide-tree"));
}

// ---- a stored width is fitted to the room on load ----------------------------
{
  // Stored on a wide monitor at the column's max; opened on a narrow layout.
  const max = C["ide-tree"].max;
  const storage = makeStorage({ "kazma.col.ide-tree": String(max) });
  const page = makePage({ storage, layoutWidth: 700 });
  boot(page);
  const css = page.styles["kazma-column-widths"].textContent;
  const fitted = 700 - C["ide-tree"].mainMin;
  ok("a stored width wider than the room is applied as the room allows",
    css.indexOf(`--col-ide-tree:${fitted}px`) >= 0, css);
  ok("the other column keeps its mainMin", fitted + C["ide-tree"].mainMin <= 700);
  ok("the stored width itself is kept for a wider window", storage.getItem("kazma.col.ide-tree") === String(max));
  ok("aria-valuenow says the width shown", page.handle.attrs["aria-valuenow"] === String(fitted), page.handle.attrs);
}

// ---- only a swap that brings a handle re-binds --------------------------------
{
  const storage = makeStorage();
  const page = makePage({ storage });
  let observed = null;
  page.window.MutationObserver = function (cb) { observed = cb; this.observe = function () {}; };
  boot(page);
  ok("the page is watched for swaps", typeof observed === "function");
  page.handle.attrs["aria-valuenow"] = "stale";
  observed([{ addedNodes: [{ nodeType: 3 }, { nodeType: 1, matches() { return false; }, querySelector() { return null; } }] }]);
  ok("a streamed node with no handle measures nothing", page.handle.attrs["aria-valuenow"] === "stale");
  observed([{ addedNodes: [{ nodeType: 1, matches() { return false; }, querySelector() { return page.handle; } }] }]);
  ok("a swap that brings a handle binds it", page.handle.attrs["aria-valuenow"] === "260", page.handle.attrs["aria-valuenow"]);
}

// ---- focus re-reads a handle that was bound hidden -----------------------------
{
  const storage = makeStorage();
  const page = makePage({ storage });
  boot(page);
  page.handle.attrs["aria-valuenow"] = "0";
  fire(page, "focusin", {});
  ok("focus re-reads the column's width", page.handle.attrs["aria-valuenow"] === "260", page.handle.attrs["aria-valuenow"]);
}

// ---- another pointer's release does not end the drag ---------------------------
{
  const storage = makeStorage();
  const page = makePage({ storage });
  boot(page);
  fire(page, "pointerdown", { clientX: 500, pointerId: 1 });
  fire(page, "pointermove", { clientX: 540, pointerId: 1 });
  fire(page, "pointerup", { pointerId: 2 });
  ok("a second finger lifting keeps the drag going", storage.getItem("kazma.col.ide-tree") === null);
  fire(page, "pointerup", { pointerId: 1 });
  ok("the dragging pointer's release keeps the width", storage.getItem("kazma.col.ide-tree") === "300", storage.getItem("kazma.col.ide-tree"));
}

// ---- the side menu's room is the window, not its parent ----------------------
{
  // The fixed menu's parent box is no measure of the room beside it.
  const max = C["shell-sidebar"].max;
  const storage = makeStorage({ "kazma.col.shell-sidebar": String(max) });
  const wide = makePage({ storage, id: "shell-sidebar", panelClass: "sidebar", layoutWidth: 300, innerWidth: 1600 });
  boot(wide);
  ok("the side menu keeps its stored width in a wide window",
    wide.styles["kazma-column-widths"].textContent.indexOf(`--col-shell-sidebar:${max}px`) >= 0,
    wide.styles["kazma-column-widths"].textContent);
  const narrow = makePage({ storage, id: "shell-sidebar", panelClass: "sidebar", layoutWidth: 300, innerWidth: 900 });
  boot(narrow);
  const fitted = 900 - C["shell-sidebar"].mainMin;
  ok("a narrow window leaves the page its room beside the menu",
    narrow.styles["kazma-column-widths"].textContent.indexOf(`--col-shell-sidebar:${fitted}px`) >= 0,
    narrow.styles["kazma-column-widths"].textContent);
}
{
  const byParent = SRC.replace("if (panel.classList.contains('sidebar')) return root.innerWidth || 0;", "");
  ok("control: the window rule was found in the source", byParent !== SRC);
  const storage = makeStorage({ "kazma.col.shell-sidebar": String(C["shell-sidebar"].max) });
  const page = makePage({ storage, id: "shell-sidebar", panelClass: "sidebar", layoutWidth: 300, innerWidth: 1600 });
  boot(page, byParent);
  ok("control: measured by its parent the menu is squeezed to its min",
    page.styles["kazma-column-widths"].textContent.indexOf(`--col-shell-sidebar:${C["shell-sidebar"].min}px`) >= 0,
    page.styles["kazma-column-widths"].textContent);
}

// ---- a later drag is the pointer's, not the stored width's (2026-12-05) ------
// The owner: the first drag took, every later one shook in place. A drag
// resizes its layout's box; the box's observer asked for a fit, and the fit
// put the last drag's stored width back every frame.
function watchedPage(src, storage) {
  const page = makePage({ storage, panelWidth: 300 });
  let resized = null;
  page.window.ResizeObserver = function (cb) { resized = cb; this.observe = function () {}; };
  boot(page, src);
  return { page, resize() { resized([]); } };
}
function css(page) { return page.styles["kazma-column-widths"].textContent; }
{
  const storage = makeStorage({ "kazma.col.ide-tree": "300" });
  const { page, resize } = watchedPage(SRC, storage);
  const steps = [];
  for (const [down, to] of [[500, 540], [540, 600], [600, 570]]) {
    fire(page, "pointerdown", { clientX: down });
    fire(page, "pointermove", { clientX: to });
    const moved = css(page);
    resize();  // the layout's box changed size: a fit pass, mid-drag
    steps.push([moved, css(page)]);
    fire(page, "pointerup", {});
  }
  steps.forEach(([moved, fitted], i) => {
    ok(`drag ${i + 1}: a fit mid-drag leaves the dragged width`, moved === fitted, [moved, fitted]);
  });
  // The fake panel measures 300 at each drag's start: the last drag (-30) ends at 270.
  ok("three drags in a row each take", storage.getItem("kazma.col.ide-tree") === "270", storage.getItem("kazma.col.ide-tree"));
  const before = css(page);
  resize();
  ok("a fit after the drag writes nothing new", css(page) === before, [before, css(page)]);
}
{
  const storage = makeStorage({ "kazma.col.ide-tree": "300" });
  const { page } = watchedPage(SRC, storage);
  fire(page, "pointerdown", { clientX: 500 });
  fire(page, "pointermove", { clientX: 550 });
  fire(page, "lostpointercapture", {});
  ok("a lost capture ends the drag and keeps its width", storage.getItem("kazma.col.ide-tree") === "350", storage.getItem("kazma.col.ide-tree"));
  fire(page, "pointermove", { clientX: 700 });
  ok("no drag is left open after a lost capture", /--col-ide-tree:350px/.test(css(page)), css(page));
}
{
  const fitsDragged = SRC.replace("if (drag && drag.id === id) return;", "");
  ok("control: the drag guard was found in the source", fitsDragged !== SRC);
  const storage = makeStorage({ "kazma.col.ide-tree": "300" });
  const { page, resize } = watchedPage(fitsDragged, storage);
  fire(page, "pointerdown", { clientX: 500 });
  fire(page, "pointermove", { clientX: 560 });
  resize();
  ok("control: without the guard a fit mid-drag puts the stored width back",
    /--col-ide-tree:300px/.test(css(page)), css(page));
}

// ---- negative controls -----------------------------------------------------
{
  const noFlip = SRC.replace("var sign = dir === 'rtl' ? -1 : 1;", "var sign = 1;");
  ok("control: the RTL flip was found in the source", noFlip !== SRC);
  const broken = loadApi(noFlip);
  ok("control: without the flip, RTL drags the wrong way", broken.widthDelta("start", "rtl", 10) !== -10);
}
{
  const noRange = SRC.replace("if (!Number.isFinite(n) || n < spec.min || n > spec.max) return null;", "if (!Number.isFinite(n)) return null;");
  ok("control: the range check was found in the source", noRange !== SRC);
  const broken = loadApi(noRange);
  ok("control: without it an out-of-range value is kept", broken.parseStored("ide-tree", "99999") !== null);
}

{
  const noFit = SRC.replace("var fit = clampWidth(id, stored, availableFor(panel));", "var fit = stored;");
  ok("control: the fit was found in the source", noFit !== SRC);
  const storage = makeStorage({ "kazma.col.ide-tree": String(C["ide-tree"].max) });
  const page = makePage({ storage, layoutWidth: 700 });
  boot(page, noFit);
  ok("control: without the fit the stored max squeezes the rest",
    page.styles["kazma-column-widths"].textContent.indexOf(`--col-ide-tree:${C["ide-tree"].max}px`) >= 0);
}

if (fail) {
  console.error(`\n${fail} failed`);
  process.exit(1);
}
console.log("\nall passed");
