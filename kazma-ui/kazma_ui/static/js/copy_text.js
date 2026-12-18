/* Kazma copy: the one way a page puts text on the clipboard.
 *
 * A chat code block's copy button showed a cross and kept it (live,
 * 2026-12-18): that browser denied the async clipboard
 * (navigator.permissions said clipboard-write "denied"), and the button
 * called navigator.clipboard.writeText with nothing after a refusal.
 * Embedded and in-app browsers and some phones refuse it even on a click.
 * Twelve places called it directly, each with its own half of a fallback.
 *
 *   window.kazmaCopyText(text, options) -> Promise<{copied, how}>
 *
 * Three paths, in this order; `how` names the one that worked:
 *
 *   'clipboard'  navigator.clipboard.writeText;
 *   'command'    a hidden textarea holding the text, selected, then
 *                document.execCommand('copy'); the textarea is removed and
 *                the focus and selection the page had are put back;
 *   'manual'     neither: a dialog shows the whole text, selected, with the
 *                words to press Ctrl+C (Command-C), or press and hold on a
 *                phone;
 *   'none'       nothing to copy, or no page to show it on.
 *
 * The person is told in the catalog's words: "Copied" (a toast), or the
 * dialog's hint. Options:
 *
 *   button  a button to mark for a moment, copied or not copied (its class
 *           and its name; its glyph too when it carries data-copy-mark),
 *           then put back as it was, whatever the outcome;
 *   copied  the toast's words on success (default "Copied"); false: none;
 *   ms      how long that toast stays (default 2 s);
 *   title   the dialog's heading (default "Copy this text");
 *   words   {catalog key: text}, for a page without the catalog
 *           (second_factor.html).
 *
 * Gates: tests/test_copy_goes_through_one_helper.py (no page writes to the
 * clipboard but through this file) and the browser cases in
 * tests/e2e/_copy_browser_cases.py (each path, English and Arabic).
 */
(function () {
    "use strict";
    if (typeof window.kazmaCopyText === "function") return;

    // English for each catalog key, used where the page has no catalog.
    var ENGLISH = {
        "common.copy.copied": "Copied",
        "common.copy.not_copied": "Not copied",
        "common.copy.failed": "Could not copy",
        "common.copy.manual_title": "Copy this text",
        "common.copy.manual_hint": "This browser did not allow copying. The text is selected: press Ctrl+C (⌘C on a Mac), or on a phone press and hold it, then choose Copy.",
        "common.close": "Close",
    };

    // How long a button shows the outcome before it is itself again.
    var MARK_MS = 2000;
    var GLYPH = { copied: "✓", failed: "✗" };
    var CLOSE_ICON = '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"'
        + ' stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M18 6L6 18M6 6l12 12"/></svg>';

    var marks = new WeakMap();
    var dialog = null;

    function words(key, opts) {
        var given = opts && opts.words;
        if (given && typeof given[key] === "string" && given[key]) return given[key];
        var english = ENGLISH[key] || key;
        if (typeof window.kazmaT === "function") return window.kazmaT(key, english);
        return english;
    }

    function toast(message, type, ms) {
        if (typeof window.showToast === "function") window.showToast(message, type, ms || (type === "success" ? 2000 : 5000));
    }

    // ── 1. the async clipboard ───────────────────────────────────────────
    function viaClipboard(text) {
        var api = window.navigator && window.navigator.clipboard;
        if (!api || typeof api.writeText !== "function") return Promise.resolve(false);
        try {
            return Promise.resolve(api.writeText(text)).then(function () { return true; }, function () { return false; });
        } catch (e) {
            return Promise.resolve(false);
        }
    }

    // ── 2. a selected textarea and the copy command ──────────────────────
    function openDialogOf(node) {
        return node && typeof node.closest === "function" ? node.closest("dialog[open]") : null;
    }

    function putBack(active, field, selection, ranges) {
        if (active && active !== window.document.body && typeof active.focus === "function" && active.isConnected) {
            try { active.focus({ preventScroll: true }); } catch (e) { /* the page goes on without it */ }
        }
        if (field) {
            try { active.setSelectionRange(field.start, field.end, field.direction || "none"); } catch (e) { /* not a text field now */ }
            return;
        }
        if (!selection) return;
        try {
            selection.removeAllRanges();
            ranges.forEach(function (range) { selection.addRange(range); });
        } catch (e) { /* the selection is the page's to make again */ }
    }

    function viaCommand(text, near) {
        var doc = window.document;
        if (!doc || !doc.body || typeof doc.execCommand !== "function") return false;
        var active = doc.activeElement;
        var selection = typeof doc.getSelection === "function" ? doc.getSelection() : null;
        var ranges = [];
        if (selection) for (var i = 0; i < selection.rangeCount; i++) ranges.push(selection.getRangeAt(i));
        var field = null;
        try {
            if (active && typeof active.setSelectionRange === "function" && typeof active.selectionStart === "number") {
                field = { start: active.selectionStart, end: active.selectionEnd, direction: active.selectionDirection };
            }
        } catch (e) {
            field = null;  // an input type with no text selection
        }
        var area = doc.createElement("textarea");
        area.value = text;
        area.setAttribute("readonly", "");
        area.setAttribute("aria-hidden", "true");
        area.setAttribute("tabindex", "-1");
        area.className = "copy-buffer";
        // In the viewport, invisible, nothing scrolls; 12pt: a phone zooms into smaller type.
        var look = area.style;
        look.position = "fixed";
        look.top = "0";
        look.left = "0";
        look.width = "1px";
        look.height = "1px";
        look.padding = "0";
        look.border = "0";
        look.margin = "0";
        look.opacity = "0";
        look.pointerEvents = "none";
        look.fontSize = "12pt";
        // Outside an open modal dialog nothing can be selected (it is inert).
        (openDialogOf(near) || openDialogOf(active) || doc.body).appendChild(area);
        var copied = false;
        try {
            area.focus({ preventScroll: true });
            area.select();
            area.setSelectionRange(0, area.value.length);
            copied = doc.execCommand("copy") === true;
        } catch (e) {
            copied = false;
        }
        area.remove();
        putBack(active, field, selection, ranges);
        return copied;
    }

    // ── 3. the text shown selected, to copy by hand ──────────────────────
    function manualDialog() {
        if (dialog && dialog.isConnected) return dialog;
        var doc = window.document;
        dialog = doc.createElement("dialog");
        dialog.id = "kazma-copy-manual";
        dialog.className = "shell-dialog copy-manual";
        dialog.setAttribute("aria-labelledby", "kazma-copy-manual-title");
        dialog.setAttribute("aria-describedby", "kazma-copy-manual-hint");
        var form = doc.createElement("form");
        form.method = "dialog";
        var heading = doc.createElement("h2");
        heading.id = "kazma-copy-manual-title";
        var close = doc.createElement("button");
        close.type = "submit";
        close.className = "btn-icon copy-manual-close";
        close.innerHTML = CLOSE_ICON;
        form.appendChild(heading);
        form.appendChild(close);
        var hint = doc.createElement("p");
        hint.id = "kazma-copy-manual-hint";
        hint.className = "copy-manual-hint";
        var area = doc.createElement("textarea");
        area.className = "form-textarea copy-manual-text";
        area.readOnly = true;
        area.spellcheck = false;
        area.setAttribute("dir", "auto");
        area.setAttribute("translate", "no");
        area.setAttribute("aria-labelledby", "kazma-copy-manual-title");
        area.setAttribute("aria-describedby", "kazma-copy-manual-hint");
        // Back in the field, the whole text is selected again.
        area.addEventListener("focus", function () { area.select(); });
        dialog.appendChild(form);
        dialog.appendChild(hint);
        dialog.appendChild(area);
        doc.body.appendChild(dialog);
        return dialog;
    }

    function showManual(text, opts) {
        var doc = window.document;
        if (!doc || !doc.body) return false;
        var box = manualDialog();
        box.querySelector("h2").textContent = (opts && opts.title) || words("common.copy.manual_title", opts);
        box.querySelector(".copy-manual-hint").textContent = words("common.copy.manual_hint", opts);
        box.querySelector(".copy-manual-close").setAttribute("aria-label", words("common.close", opts));
        var area = box.querySelector("textarea");
        area.value = text;
        // Tall enough for the text as it wraps, up to ten rows (then it scrolls).
        var rows = text.split("\n").reduce(function (n, line) { return n + Math.max(1, Math.ceil(line.length / 64)); }, 0);
        area.rows = Math.min(10, Math.max(3, rows));
        try {
            if (box.open) box.close();
            if (typeof box.showModal === "function") box.showModal();
            else box.setAttribute("open", "");
        } catch (e) {
            box.setAttribute("open", "");
        }
        try { area.focus({ preventScroll: true }); } catch (e) { /* shown either way */ }
        area.select();
        area.setSelectionRange(0, area.value.length);
        return true;
    }

    // ── the button and the words ─────────────────────────────────────────
    function putAttr(node, name, value) {
        if (value === null) node.removeAttribute(name);
        else node.setAttribute(name, value);
    }

    function mark(button, copied, opts) {
        var kept = marks.get(button);
        if (!kept) {
            kept = {
                glyph: button.hasAttribute("data-copy-mark") ? button.textContent : null,
                title: button.getAttribute("title"),
                label: button.getAttribute("aria-label"),
                timer: 0,
            };
            marks.set(button, kept);
        }
        if (kept.timer) clearTimeout(kept.timer);
        var said = words(copied ? "common.copy.copied" : "common.copy.not_copied", opts);
        if (kept.glyph !== null) button.textContent = copied ? GLYPH.copied : GLYPH.failed;
        button.classList.toggle("copied", copied);
        button.classList.toggle("copy-failed", !copied);
        button.setAttribute("aria-label", said);
        if (kept.title !== null) button.setAttribute("title", said);
        kept.timer = setTimeout(function () {
            marks.delete(button);
            if (kept.glyph !== null) button.textContent = kept.glyph;
            button.classList.remove("copied", "copy-failed");
            putAttr(button, "title", kept.title);
            putAttr(button, "aria-label", kept.label);
        }, MARK_MS);
    }

    function report(how, opts) {
        var copied = how === "clipboard" || how === "command";
        if (opts.button) mark(opts.button, copied, opts);
        if (copied) {
            if (opts.copied !== false) {
                toast(typeof opts.copied === "string" && opts.copied ? opts.copied : words("common.copy.copied", opts),
                    "success", opts.ms);
            }
        } else if (how === "none") {
            toast(words("common.copy.failed", opts), "warning");
        }
        // 'manual': the dialog says what to do.
    }

    function kazmaCopyText(text, options) {
        var opts = options || {};
        var value = text === null || text === undefined ? "" : String(text);
        if (!value) return Promise.resolve({ copied: false, how: "none" });
        return viaClipboard(value).then(function (written) {
            var how = "none";
            if (written) how = "clipboard";
            else if (viaCommand(value, opts.button)) how = "command";
            else if (showManual(value, opts)) how = "manual";
            report(how, opts);
            return { copied: how === "clipboard" || how === "command", how: how };
        });
    }

    window.kazmaCopyText = kazmaCopyText;
})();
