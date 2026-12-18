/**
 * window.kazmaCopyText (static/js/copy_text.js): the one copy in the web UI.
 *
 * Its three paths in order -- the async clipboard, a selected textarea and
 * execCommand('copy'), the text shown selected in a dialog -- the words it
 * says in English and Arabic, and a marked button that comes back after a
 * moment whatever the outcome (the live code block kept its cross,
 * 2026-12-18). A small DOM of its own: the helper's surface is narrow.
 * The browser cases are tests/e2e/_copy_browser_cases.py.
 *
 * Run: node tests/js/test_copy_text.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const SRC = fs.readFileSync(
  path.join(__dirname, "..", "..", "kazma-ui", "kazma_ui", "static", "js", "copy_text.js"), "utf8");

let failures = 0;
function check(name, cond, detail) {
  if (cond) console.log("ok  ", name);
  else { failures += 1; console.error("FAIL", name, detail === undefined ? "" : JSON.stringify(detail)); }
}

// ── a small DOM ────────────────────────────────────────────────────────────

function makeDom() {
  const doc = { activeElement: null, commands: [], selection: null };

  class El {
    constructor(tag) {
      this.tagName = tag.toUpperCase();
      this.children = [];
      this.parentNode = null;
      this.attrs = {};
      this.style = {};
      this.className = "";
      this._text = "";
      this.value = "";
      this.selectionStart = 0;
      this.selectionEnd = 0;
      this.selectionDirection = "none";
      this.open = false;
      this.listeners = {};
      const el = this;
      this.classList = {
        has: (c) => el.className.split(/\s+/).includes(c),
        contains: (c) => el.className.split(/\s+/).includes(c),
        toggle: (c, on) => {
          const set = new Set(el.className.split(/\s+/).filter(Boolean));
          if (on) set.add(c); else set.delete(c);
          el.className = Array.from(set).join(" ");
        },
        remove: (...cs) => {
          el.className = el.className.split(/\s+/).filter((c) => c && !cs.includes(c)).join(" ");
        },
      };
    }
    get isConnected() {
      let n = this;
      while (n) { if (n === doc.body) return true; n = n.parentNode; }
      return false;
    }
    get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
    set textContent(v) { this._text = String(v); this.children = []; }
    set innerHTML(v) { this._html = String(v); }
    get id() { return this.attrs.id || ""; }
    set id(v) { this.attrs.id = String(v); }
    get title() { return this.attrs.title || ""; }
    set title(v) { this.attrs.title = String(v); }
    setAttribute(k, v) { this.attrs[k] = String(v); }
    getAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null; }
    hasAttribute(k) { return Object.prototype.hasOwnProperty.call(this.attrs, k); }
    removeAttribute(k) { delete this.attrs[k]; }
    appendChild(c) { if (c.parentNode) c.remove(); c.parentNode = this; this.children.push(c); return c; }
    remove() {
      if (!this.parentNode) return;
      this.parentNode.children = this.parentNode.children.filter((c) => c !== this);
      this.parentNode = null;
      if (doc.activeElement === this || (doc.activeElement && !doc.activeElement.isConnected)) doc.activeElement = doc.body;
    }
    addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
    focus() { doc.activeElement = this; (this.listeners.focus || []).forEach((fn) => fn()); }
    select() { this.selectionStart = 0; this.selectionEnd = this.value.length; }
    setSelectionRange(a, b, dir) { this.selectionStart = a; this.selectionEnd = b; this.selectionDirection = dir || "none"; }
    showModal() { this.open = true; this.attrs.open = ""; }
    close() { this.open = false; delete this.attrs.open; }
    matches(sel) {
      if (sel === "dialog[open]") return this.tagName === "DIALOG" && this.hasAttribute("open");
      if (sel.startsWith(".")) return this.classList.contains(sel.slice(1));
      return this.tagName === sel.toUpperCase();
    }
    closest(sel) {
      let n = this;
      while (n && n.matches) { if (n.matches(sel)) return n; n = n.parentNode; }
      return null;
    }
    all() { return this.children.flatMap((c) => [c, ...c.all()]); }
    querySelector(sel) {
      const parts = sel.split(/\s+/);
      let pool = [this];
      for (const part of parts) pool = pool.flatMap((n) => n.all().filter((c) => c.matches(part)));
      return pool[0] || null;
    }
  }

  doc.body = new El("body");
  doc.activeElement = doc.body;
  doc.createElement = (tag) => new El(tag);
  doc.getSelection = () => doc.selection;
  doc.execCommand = () => false;
  return { doc, El };
}

function makeSelection(ranges) {
  return {
    ranges: ranges.slice(),
    get rangeCount() { return this.ranges.length; },
    getRangeAt(i) { return this.ranges[i]; },
    removeAllRanges() { this.ranges = []; },
    addRange(r) { this.ranges.push(r); },
  };
}

const ARABIC = {
  "common.copy.copied": "تم النسخ",
  "common.copy.not_copied": "لم يُنسخ",
  "common.copy.manual_title": "انسخ هذا النص",
  "common.copy.manual_hint": "لم يسمح هذا المتصفح بالنسخ.",
  "common.close": "إغلاق",
};

/** A fresh page with the helper loaded. */
function page({ clipboard = "ok", command = false, lang = "en", catalog = true } = {}) {
  const { doc, El } = makeDom();
  const timers = [];
  const toasts = [];
  const written = [];
  const win = {
    document: doc,
    navigator: {},
    WeakMap,
    Promise,
    setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
    clearTimeout: (id) => { if (timers[id - 1]) timers[id - 1].fn = null; },
    showToast: (message, type, ms) => toasts.push({ message, type, ms }),
  };
  if (catalog) {
    win.kazmaT = (key, english) => (lang === "ar" && ARABIC[key]) || english;
  }
  if (clipboard === "ok") {
    win.navigator.clipboard = { writeText: (t) => { written.push(t); return Promise.resolve(); } };
  } else if (clipboard === "denied") {
    win.navigator.clipboard = {
      writeText: (t) => { written.push(t); return Promise.reject(new Error("NotAllowedError")); },
    };
  } else if (clipboard === "throws") {
    win.navigator.clipboard = { writeText: () => { throw new Error("no"); } };
  }
  doc.execCommand = (name) => {
    const a = doc.activeElement;
    doc.commands.push({
      name, tag: a && a.tagName, connected: a && a.isConnected,
      selected: a && typeof a.value === "string" ? a.value.slice(a.selectionStart, a.selectionEnd) : null,
    });
    if (command === "throws") throw new Error("refused");
    return command === true;
  };
  win.window = win;
  vm.createContext(win);
  vm.runInContext(SRC, win);
  const button = new El("button");
  button.textContent = "\u2398";
  button.setAttribute("data-copy-mark", "");
  button.setAttribute("title", "Copy code");
  button.setAttribute("aria-label", "Copy code");
  button.className = "copy-btn";
  doc.body.appendChild(button);
  const flush = () => { while (timers.some((t) => t.fn)) { const t = timers.find((x) => x.fn); const fn = t.fn; t.fn = null; fn(); } };
  return { win, doc, El, button, toasts, written, timers, flush };
}

const TEXT = "C:\\Users\\someone\\AppData\\Local\\Kazma\\logs\\" + "x".repeat(40) + "\n  indented line";

async function main() {
  // 1. The async clipboard copies: it says so, the button shows a check and comes back.
  {
    const p = page({ clipboard: "ok", lang: "ar" });
    p.button.focus();
    const got = await p.win.kazmaCopyText(TEXT, { button: p.button });
    check("clipboard: how", got.how === "clipboard" && got.copied === true, got);
    check("clipboard: the exact text", p.written.length === 1 && p.written[0] === TEXT, p.written);
    check("clipboard: no copy command", p.doc.commands.length === 0, p.doc.commands);
    check("clipboard: said in Arabic", p.toasts.length === 1 && p.toasts[0].message === "تم النسخ" && p.toasts[0].type === "success", p.toasts);
    check("clipboard: a check on the button", p.button.textContent === "\u2713" && p.button.classList.contains("copied"), p.button.textContent);
    check("clipboard: the button's name says it", p.button.getAttribute("aria-label") === "تم النسخ" && p.button.getAttribute("title") === "تم النسخ");
    check("clipboard: the mark goes after a moment", p.timers.length === 1 && p.timers[0].ms >= 1000 && p.timers[0].ms <= 3000, p.timers);
    p.flush();
    check("clipboard: the button comes back", p.button.textContent === "\u2398" && !p.button.classList.contains("copied")
      && p.button.getAttribute("aria-label") === "Copy code" && p.button.getAttribute("title") === "Copy code", p.button.attrs);
  }

  // 2. Refused: the copy command copies the exact text from a selected field, then
  //    the field is gone and the focus and selection the page had are back.
  {
    const p = page({ clipboard: "denied", command: true });
    const range = { r: 1 };
    p.doc.selection = makeSelection([range]);
    p.button.focus();
    const got = await p.win.kazmaCopyText(TEXT, { button: p.button, copied: "Copied to clipboard" });
    check("command: how", got.how === "command" && got.copied === true, got);
    check("command: the clipboard was asked first", p.written.length === 1, p.written);
    const cmd = p.doc.commands[0] || {};
    check("command: copy on the whole text, selected", p.doc.commands.length === 1 && cmd.name === "copy"
      && cmd.tag === "TEXTAREA" && cmd.connected && cmd.selected === TEXT, cmd);
    check("command: the field is removed", !p.doc.body.all().some((n) => n.tagName === "TEXTAREA"));
    check("command: the focus is back on the button", p.doc.activeElement === p.button);
    check("command: the page's selection is back", p.doc.selection.rangeCount === 1 && p.doc.selection.getRangeAt(0) === range);
    check("command: the site's words", p.toasts.length === 1 && p.toasts[0].message === "Copied to clipboard", p.toasts);
    check("command: a check, then back", p.button.textContent === "\u2713");
    p.flush();
    check("command: the button comes back", p.button.textContent === "\u2398" && p.button.getAttribute("aria-label") === "Copy code");
  }

  // 3. A text field's own selection is put back, not the document's.
  {
    const p = page({ clipboard: "missing", command: true });
    const field = new p.El("input");
    field.value = "hello world";
    p.doc.body.appendChild(field);
    field.focus();
    field.setSelectionRange(2, 5, "backward");
    await p.win.kazmaCopyText("abc");
    check("field: focus and selection back", p.doc.activeElement === field && field.selectionStart === 2
      && field.selectionEnd === 5 && field.selectionDirection === "backward", [field.selectionStart, field.selectionEnd]);
  }

  // 4. Inside an open modal dialog the field goes in the dialog (outside it nothing can be selected).
  {
    const p = page({ clipboard: "denied", command: true });
    const host = new p.El("dialog");
    host.showModal();
    p.doc.body.appendChild(host);
    host.appendChild(p.button);
    let where = null;
    const exec = p.doc.execCommand;
    p.doc.execCommand = (name) => { where = p.doc.activeElement.parentNode; return exec(name); };
    await p.win.kazmaCopyText("in a dialog", { button: p.button });
    check("dialog: the field was inside the open dialog", where === host);
  }

  // 5. Both refused: the dialog shows the whole text selected, in the page's language;
  //    the button shows a cross and comes back.
  for (const lang of ["en", "ar"]) {
    const p = page({ clipboard: "denied", command: false, lang });
    p.button.focus();
    const got = await p.win.kazmaCopyText(TEXT, { button: p.button });
    check(`manual ${lang}: how`, got.how === "manual" && got.copied === false, got);
    const box = p.doc.body.querySelector("dialog");
    check(`manual ${lang}: a dialog, open`, !!box && box.open && box.classList.contains("shell-dialog"));
    const area = box && box.querySelector("textarea");
    check(`manual ${lang}: the whole text`, area && area.value === TEXT, area && area.value);
    check(`manual ${lang}: selected and focused`, area && area.selectionStart === 0 && area.selectionEnd === TEXT.length
      && p.doc.activeElement === area);
    check(`manual ${lang}: read-only, the text's own direction`, area && area.readOnly === true
      && area.getAttribute("dir") === "auto" && area.getAttribute("translate") === "no");
    const heading = box.querySelector("h2").textContent;
    const hint = box.querySelector(".copy-manual-hint").textContent;
    const close = box.querySelector(".copy-manual-close").getAttribute("aria-label");
    if (lang === "ar") {
      check("manual ar: Arabic words", heading === "انسخ هذا النص" && hint === ARABIC["common.copy.manual_hint"] && close === "إغلاق", [heading, hint, close]);
    } else {
      check("manual en: the keys to press", heading === "Copy this text" && /Ctrl\+C/.test(hint) && /\u2318C/.test(hint)
        && /press and hold/.test(hint) && close === "Close", [heading, hint]);
    }
    check(`manual ${lang}: named by its heading`, area.getAttribute("aria-labelledby") === box.querySelector("h2").id
      && box.getAttribute("aria-labelledby") === box.querySelector("h2").id);
    check(`manual ${lang}: no "Copied" said`, p.toasts.length === 0, p.toasts);
    check(`manual ${lang}: a cross on the button`, p.button.textContent === "\u2717" && p.button.classList.contains("copy-failed"));
    p.flush();
    check(`manual ${lang}: the button comes back`, p.button.textContent === "\u2398" && !p.button.classList.contains("copy-failed")
      && p.button.getAttribute("aria-label") === "Copy code");
    // A second refusal reuses the one dialog, with the new text and a heading of the site's.
    await p.win.kazmaCopyText("second", { title: "Session ID" });
    const boxes = p.doc.body.all().filter((n) => n.tagName === "DIALOG");
    check(`manual ${lang}: one dialog, reused`, boxes.length === 1 && boxes[0].querySelector("textarea").value === "second"
      && boxes[0].querySelector("h2").textContent === "Session ID");
  }

  // 6. A copy command that throws, and no async clipboard at all, end in the dialog too.
  {
    const p = page({ clipboard: "throws", command: "throws" });
    const got = await p.win.kazmaCopyText("x");
    check("throws: manual", got.how === "manual" && p.doc.body.querySelector("dialog") !== null, got);
    const q = page({ clipboard: "missing", command: false });
    const got2 = await q.win.kazmaCopyText("y");
    check("no clipboard api: manual", got2.how === "manual", got2);
  }

  // 7. A page without the catalog passes its words.
  {
    const p = page({ clipboard: "denied", command: false, catalog: false });
    await p.win.kazmaCopyText("codes", { words: { "common.copy.manual_title": "انسخ هذا النص" } });
    check("words: the page's own", p.doc.body.querySelector("h2").textContent === "انسخ هذا النص");
    check("words: English for the rest", /Ctrl\+C/.test(p.doc.body.querySelector(".copy-manual-hint").textContent));
  }

  // 8. Two clicks in a row: the second does not keep the first's check as "the original".
  {
    const p = page({ clipboard: "ok" });
    await p.win.kazmaCopyText("a", { button: p.button });
    await p.win.kazmaCopyText("b", { button: p.button });
    p.flush();
    check("twice: the glyph comes back", p.button.textContent === "\u2398" && p.button.getAttribute("aria-label") === "Copy code");
  }

  // 9. Nothing to copy: nothing said, nothing shown; copied:false keeps quiet on success.
  {
    const p = page({ clipboard: "ok" });
    const got = await p.win.kazmaCopyText("", { button: p.button });
    check("empty: none", got.how === "none" && p.toasts.length === 0 && p.written.length === 0, got);
    await p.win.kazmaCopyText("z", { copied: false });
    check("copied:false: no toast", p.toasts.length === 0, p.toasts);
  }

  // 10. The control: the code block's old call, under the same refusal, copied nothing
  //     and kept its cross.
  {
    const p = page({ clipboard: "denied", command: true });
    const btn = p.button;
    function oldCopyCode(text) {
      return p.win.navigator.clipboard.writeText(text).then(function () {
        btn.textContent = "\u2713";
      }).catch(function () {
        btn.textContent = "\u2717";
      });
    }
    await oldCopyCode(TEXT);
    p.flush();
    check("control: the old call never reached the copy command", p.doc.commands.length === 0);
    check("control: the old button kept its cross", btn.textContent === "\u2717");
  }

  if (failures) {
    console.error(`${failures} failure(s)`);
    process.exit(1);
  }
  console.log("all passed");
}

main().catch((e) => { console.error(e); process.exit(1); });
