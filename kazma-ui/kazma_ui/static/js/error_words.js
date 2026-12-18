/* Kazma error words: what a refused request says, in the reader's language.
 *
 * A server answers a refusal in several shapes: a sentence ({error} or
 * {detail: "..."}), a list of problems ({problems: [...]}), or FastAPI's
 * validation list ({detail: [{loc, msg, type}, ...]}). Pages read
 * `data.detail` as if it were always a sentence and showed the list as
 * "[object Object],[object Object]" (Settings -> X, 2026-12-17).
 *
 * This is the one reading of such an answer:
 *
 *   window.kazmaErrorLines(answer) -> string[]
 *   window.kazmaErrorText(answer, fallback) -> string
 *
 * Each line is readable text in the page's language. A validation item names
 * its field in plain words: the catalog's common.answer.field.<path>, where
 * the path is the item's loc without "body" and without list positions
 * (e.g. "editorial_review.notes.day"); a path with no label is named by its
 * nearest labelled parent, else by its own name. The kind of problem is
 * worded from the catalog (common.answer.problem.*). A raw object is never
 * shown. The server's own English sentence for a problem the catalog does
 * not word is kept on an English page only. The server words the same list
 * the same way, in English, for callers that are not a page
 * (kazma_ui/error_envelope.py worded_validation).
 *
 * Gates: tests/js/test_error_words.js (the shapes, English and Arabic) and
 * tests/test_error_answers_are_worded.py (no page shows an answer's
 * `.detail` except through these).
 */
(function () {
    "use strict";
    if (typeof window.kazmaErrorLines === "function") return;

    // Where FastAPI says a value came from; not part of the field's name.
    var PLACES = { body: 1, query: 1, path: 1, header: 1, cookie: 1 };

    // The bound a problem names ({ge} and the like), kept from `ctx`.
    var BOUNDS = ["ge", "gt", "le", "lt", "min_length", "max_length"];

    // English for each catalog key, used where the page has no catalog.
    var ENGLISH = {
        "common.answer.field_problem": "{field}: {problem}",
        "common.answer.field_item": "{field} {n}",
        "common.answer.field_path": "{parent} › {field}",
        "common.answer.field_named": "“{name}”",
        "common.answer.whole_request": "The request was not in the expected form.",
        "common.answer.problem.missing": "is required",
        "common.answer.problem.empty": "cannot be empty",
        "common.answer.problem.string_too_short": "is shorter than allowed (minimum: {min_length})",
        "common.answer.problem.string_too_long": "is longer than allowed (maximum: {max_length})",
        "common.answer.problem.too_short": "has fewer entries than allowed (minimum: {min_length})",
        "common.answer.problem.too_long": "has more entries than allowed (maximum: {max_length})",
        "common.answer.problem.string_pattern_mismatch": "is not in the expected format",
        "common.answer.problem.literal_error": "must be one of the offered choices",
        "common.answer.problem.int_type": "must be a whole number",
        "common.answer.problem.float_type": "must be a number",
        "common.answer.problem.bool_type": "must be on or off",
        "common.answer.problem.string_type": "must be text",
        "common.answer.problem.list_type": "must be a list",
        "common.answer.problem.dict_type": "is not in the expected form",
        "common.answer.problem.extra_forbidden": "is not accepted here",
        "common.answer.problem.greater_than_equal": "must be at least {ge}",
        "common.answer.problem.greater_than": "must be more than {gt}",
        "common.answer.problem.less_than_equal": "must be at most {le}",
        "common.answer.problem.less_than": "must be less than {lt}",
        "common.answer.problem.invalid": "is not accepted",
    };

    // Pydantic's kinds that read the same as another's.
    var SAME = {
        int_parsing: "int_type", int_from_float: "int_type",
        float_parsing: "float_type", decimal_parsing: "float_type", decimal_type: "float_type",
        bool_parsing: "bool_type",
        enum: "literal_error",
        tuple_type: "list_type", set_type: "list_type",
        model_type: "dict_type", model_attributes_type: "dict_type", dataclass_type: "dict_type",
        date_parsing: "string_pattern_mismatch", date_from_datetime_parsing: "string_pattern_mismatch",
        datetime_parsing: "string_pattern_mismatch", url_parsing: "string_pattern_mismatch",
        uuid_parsing: "string_pattern_mismatch", json_invalid: "string_pattern_mismatch",
    };

    function fill(text, vars) {
        if (vars) for (var k in vars) text = text.split("{" + k + "}").join(String(vars[k]));
        return text;
    }

    function words(key, vars) {
        var english = ENGLISH[key] || key;
        if (typeof window.kazmaT === "function") return window.kazmaT(key, english, vars);
        if (typeof window.tOr === "function") return fill(window.tOr(key, english), vars);
        return fill(english, vars);
    }

    function english() {
        var lang = window.KAZMA_LANG ||
            (typeof document !== "undefined" && document.documentElement && document.documentElement.lang) || "en";
        return String(lang).slice(0, 2).toLowerCase() === "en";
    }

    function own(object, key) {
        return Object.prototype.hasOwnProperty.call(object, key);
    }

    // The server's own sentence for an item (pydantic prefixes its
    // validators' messages with "Value error, ").
    function serverSentence(item) {
        var msg = typeof item.msg === "string" ? item.msg.trim() : "";
        return msg.replace(/^(Value error|Assertion failed), */, "");
    }

    function problemOf(item) {
        var type = typeof item.type === "string" ? item.type : "";
        var kind = own(SAME, type) ? SAME[type] : type;
        var ctx = item.ctx && typeof item.ctx === "object" ? item.ctx : {};
        var vars = {};
        BOUNDS.forEach(function (name) {
            if (typeof ctx[name] === "number" || typeof ctx[name] === "string") vars[name] = ctx[name];
        });
        if (kind === "string_too_short" && !(Number(vars.min_length) > 1)) kind = "empty";
        if (kind && own(ENGLISH, "common.answer.problem." + kind)) {
            var needs = (ENGLISH["common.answer.problem." + kind].match(/\{(\w+)\}/g) || [])
                .map(function (p) { return p.slice(1, -1); });
            if (needs.every(function (name) { return own(vars, name); })) {
                return words("common.answer.problem." + kind, vars);
            }
        }
        // A kind the catalog does not word: the server's sentence is
        // English, so an English page keeps it; any other reads the
        // catalog's general word.
        var said = serverSentence(item);
        return said && english() ? said : words("common.answer.problem.invalid");
    }

    // The catalog's label for a field's path, or "".
    function labelOf(path) {
        var key = "common.answer.field." + path;
        if (typeof window.kazmaT === "function") return window.kazmaT(key, "");
        if (typeof window.tOr === "function") return window.tOr(key, "");
        return "";
    }

    // The nearest labelled path within names[0..end): [label, its length].
    function nearest(names, end) {
        for (var n = end; n > 0; n--) {
            var label = labelOf(names.slice(0, n).join("."));
            if (label) return [label, n];
        }
        return ["", 0];
    }

    // A path the catalog has no label for, by its own names.
    function named(names) {
        var shown = names.filter(function (name) { return name.charAt(0) !== "["; })
            .map(function (name) { return name.replace(/_/g, " "); }).join(" › ");
        return shown ? words("common.answer.field_named", { name: shown }) : "";
    }

    // A field in plain words, e.g. "Subject 2 › Maximum evidence age (days)".
    function fieldOf(loc) {
        var parts = (Array.isArray(loc) ? loc : [loc]).filter(function (p) {
            return p !== null && p !== undefined && p !== "";
        });
        if (parts.length && own(PLACES, String(parts[0]))) parts = parts.slice(1);
        var names = [];
        var index = null;
        var at = 0;
        parts.forEach(function (part) {
            if (typeof part === "number" || /^[0-9]+$/.test(String(part))) {
                if (index === null) { index = Number(part); at = names.length; }
            } else {
                names.push(String(part));
            }
        });
        if (!names.length) return "";
        var whole = nearest(names, names.length);
        if (index === null) return whole[0] || named(names);
        var head = nearest(names, at)[0] || named(names.slice(0, at));
        var item = head ? words("common.answer.field_item", { field: head, n: index + 1 }) : "";
        var inner = whole[1] > at ? whole[0] : named(names.slice(at));
        if (item && inner) return words("common.answer.field_path", { parent: item, field: inner });
        return item || inner;
    }

    function itemLines(item) {
        if (item === null || item === undefined) return [];
        if (typeof item === "string") return item.trim() ? [item.trim()] : [];
        if (typeof item === "number") return [String(item)];
        if (Array.isArray(item)) {
            return item.reduce(function (all, one) { return all.concat(itemLines(one)); }, []);
        }
        if (typeof item !== "object") return [];
        if (own(item, "loc") || (own(item, "type") && own(item, "msg"))) {
            var field = fieldOf(item.loc);
            var problem = problemOf(item);
            return [field ? words("common.answer.field_problem", { field: field, problem: problem })
                : (english() && serverSentence(item)) || words("common.answer.whole_request")];
        }
        // An object of its own ({code, message} and the like): its sentence.
        var keys = ["message", "error", "detail", "msg", "reason"];
        for (var i = 0; i < keys.length; i++) {
            if (typeof item[keys[i]] === "string" && item[keys[i]].trim()) return [item[keys[i]].trim()];
        }
        return [];
    }

    function linesOf(answer) {
        if (answer === null || answer === undefined) return [];
        if (typeof answer !== "object" || Array.isArray(answer)) return itemLines(answer);
        // A validation list says the most, then a list of problems, then
        // the sentence the answer carries.
        if (Array.isArray(answer.detail) && answer.detail.length) return itemLines(answer.detail);
        if (Array.isArray(answer.problems) && answer.problems.length) {
            var problems = itemLines(answer.problems);
            if (problems.length) return problems;
        }
        var keys = ["error", "detail", "message", "reason"];
        for (var i = 0; i < keys.length; i++) {
            var value = answer[keys[i]];
            if (typeof value === "string" && value.trim()) return [value.trim()];
        }
        if (answer.detail && typeof answer.detail === "object") return itemLines(answer.detail);
        return [];
    }

    window.kazmaErrorLines = function (answer) {
        var seen = {};
        return linesOf(answer).filter(function (line) {
            if (own(seen, line)) return false;
            seen[line] = true;
            return true;
        });
    };

    window.kazmaErrorText = function (answer, fallback) {
        var lines = window.kazmaErrorLines(answer);
        if (lines.length) return lines.join(" · ");
        return fallback === undefined || fallback === null ? "" : String(fallback);
    };
})();
