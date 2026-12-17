/**
 * kazmaErrorLines / kazmaErrorText: any refused answer reads as words.
 *
 * Settings -> X showed FastAPI's 422 list as "[object Object],[object Object]"
 * (2026-12-17): the page put `data.detail`, a list of {loc, msg, type}, where
 * a sentence goes. Every shape an answer comes in -- a sentence, the 422 list,
 * {error}, {problems} -- reads as lines in the page's language, the field
 * named from the catalog, never a raw object.
 *
 * Run: node tests/js/test_error_words.js
 */
"use strict";

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const SRC = path.join(__dirname, "..", "..", "kazma-ui", "kazma_ui", "static", "js", "error_words.js");

// A few catalog entries in both languages, as the page's catalog has them.
const CATALOG = {
  "common.answer.field_problem": { en: "{field}: {problem}", ar: "{field}: {problem}" },
  "common.answer.field_item": { en: "{field} {n}", ar: "{field} {n}" },
  "common.answer.field_path": { en: "{parent} › {field}", ar: "{parent} › {field}" },
  "common.answer.field_named": { en: "“{name}”", ar: "«{name}»" },
  "common.answer.whole_request": { en: "The request was not in the expected form.", ar: "لم يكن الطلب بالشكل المتوقع." },
  "common.answer.problem.missing": { en: "is required", ar: "مطلوب" },
  "common.answer.problem.empty": { en: "cannot be empty", ar: "لا يمكن أن يكون فارغًا" },
  "common.answer.problem.string_pattern_mismatch": { en: "is not in the expected format", ar: "ليس بالصيغة المتوقعة" },
  "common.answer.problem.literal_error": { en: "must be one of the offered choices", ar: "يجب أن يكون أحد الخيارات المتاحة" },
  "common.answer.problem.int_type": { en: "must be a whole number", ar: "يجب أن يكون عددًا صحيحًا" },
  "common.answer.problem.less_than_equal": { en: "must be at most {le}", ar: "يجب ألا يزيد على {le}" },
  "common.answer.problem.invalid": { en: "is not accepted", ar: "غير مقبول" },
  "common.answer.field.job_review.active": { en: "Active reply job", ar: "مهمة الردّ النشطة" },
  "common.answer.field.editorial_review.notes": { en: "Approved note", ar: "ملاحظة معتمدة" },
  "common.answer.field.editorial_review.notes.day": { en: "Publication date", ar: "تاريخ النشر" },
  "common.answer.field.subjects": { en: "Subject", ar: "الموضوع" },
};

function page(lang) {
  const sandbox = { KAZMA_LANG: lang };
  sandbox.window = sandbox;
  sandbox.tOr = (key, fallback) => (CATALOG[key] ? CATALOG[key][lang] || CATALOG[key].en : fallback);
  sandbox.kazmaT = (key, fallback, vars) => {
    let text = sandbox.tOr(key, fallback);
    for (const k in vars || {}) text = text.split("{" + k + "}").join(String(vars[k]));
    return text;
  };
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(SRC, "utf8"), sandbox, { filename: SRC });
  // Lines as an array of this realm, for deepStrictEqual.
  const lines = sandbox.kazmaErrorLines;
  sandbox.kazmaErrorLines = (answer) => Array.from(lines(answer));
  return sandbox;
}

// The answer Settings -> X got: FastAPI's 422 with two problems.
const REFUSED = {
  detail: [
    { loc: ["body", "job_review", "active"], msg: "Input should be 'personal', 'brand'", type: "literal_error",
      input: "", ctx: { expected: "'personal', 'brand'" } },
    { loc: ["body", "editorial_review", "notes", 0, "day"], msg: "String should match pattern '^[0-9]{4}$'",
      type: "string_pattern_mismatch", input: "" },
  ],
};

const en = page("en");
const ar = page("ar");

// English: one line per problem, the field in the catalog's words.
assert.deepStrictEqual(en.kazmaErrorLines(REFUSED), [
  "Active reply job: must be one of the offered choices",
  "Approved note 1 › Publication date: is not in the expected format",
]);
// Arabic: the same lines in Arabic, no English word in them.
const arabic = ar.kazmaErrorLines(REFUSED);
assert.deepStrictEqual(arabic, [
  "مهمة الردّ النشطة: يجب أن يكون أحد الخيارات المتاحة",
  "ملاحظة معتمدة 1 › تاريخ النشر: ليس بالصيغة المتوقعة",
]);
assert(arabic.every((line) => !/[A-Za-z]/.test(line)), arabic.join("\n"));
// One text for a toast; never a raw object, never the value posted.
for (const sandbox of [en, ar]) {
  const text = sandbox.kazmaErrorText(REFUSED, "fallback");
  assert(!text.includes("[object"), text);
  assert(!text.includes("^[0-9]"), text);
  assert.strictEqual(text, sandbox.kazmaErrorLines(REFUSED).join(" · "));
}
// Negative control: the shape the page had shows the objects.
assert.strictEqual(String([REFUSED.detail]), "[object Object],[object Object]");

// A field the catalog has no label for is named by its own name; its
// nearest labelled parent names the item. A bound is filled in.
assert.deepStrictEqual(en.kazmaErrorLines({ detail: [
  { loc: ["body", "subjects", 1, "evidence_max_age_days"], type: "less_than_equal", msg: "x", ctx: { le: 3650 } },
  { loc: ["body", "poll_interval_s"], type: "int_parsing", msg: "Input should be a valid integer" },
] }), [
  "Subject 2 › “evidence max age days”: must be at most 3650",
  "“poll interval s”: must be a whole number",
]);
assert.deepStrictEqual(ar.kazmaErrorLines({ detail: [
  { loc: ["body", "subjects", 1, "evidence_max_age_days"], type: "less_than_equal", msg: "x", ctx: { le: 3650 } },
] }), ["الموضوع 2 › «evidence max age days»: يجب ألا يزيد على 3650"]);

// A kind the catalog does not word: the server's English on an English
// page, the catalog's general word on an Arabic one.
const own = { detail: [{ loc: ["body", "editorial_review", "notes", 0], type: "value_error",
  msg: "Value error, Choose an end date within one year of the start." }] };
assert.deepStrictEqual(en.kazmaErrorLines(own), ["Approved note 1: Choose an end date within one year of the start."]);
assert.deepStrictEqual(ar.kazmaErrorLines(own), ["ملاحظة معتمدة 1: غير مقبول"]);
// No field at all: the request as a whole.
assert.deepStrictEqual(ar.kazmaErrorLines({ detail: [{ loc: ["body"], type: "json_invalid", msg: "JSON decode error" }] }),
  ["لم يكن الطلب بالشكل المتوقع."]);

// Every other shape an answer comes in.
assert.deepStrictEqual(en.kazmaErrorLines("Invalid credentials"), ["Invalid credentials"]);
assert.deepStrictEqual(en.kazmaErrorLines({ detail: "database is locked" }), ["database is locked"]);
assert.deepStrictEqual(en.kazmaErrorLines({ ok: false, error: "protected key" }), ["protected key"]);
assert.deepStrictEqual(en.kazmaErrorLines({ ok: false, error: "Fix these first.", problems: ["Subject 'a': no view", "Subject 'b': no match"] }),
  ["Subject 'a': no view", "Subject 'b': no match"]);
assert.deepStrictEqual(en.kazmaErrorLines({ detail: { code: "no_credit", message: "The account has no credit." } }),
  ["The account has no credit."]);
assert.deepStrictEqual(en.kazmaErrorLines({ problems: [{ code: "x" }, { nested: true }], error: "Refused." }), ["Refused."]);
// The list a route words itself and FastAPI's list together: the list is
// worded in the page's language.
assert.deepStrictEqual(ar.kazmaErrorLines({ error: "Fix these first.", problems: ["Active reply job: must be one of the offered choices"],
  detail: [REFUSED.detail[0]] }), ["مهمة الردّ النشطة: يجب أن يكون أحد الخيارات المتاحة"]);
// Nothing to say: the caller's fallback; a repeated line once.
for (const nothing of [null, undefined, {}, { detail: [] }, { problems: [] }, { ok: false }, [{}], { detail: {} }]) {
  assert.strictEqual(en.kazmaErrorText(nothing, "Save failed"), "Save failed", JSON.stringify(nothing));
}
assert.strictEqual(en.kazmaErrorText(null), "");
assert.deepStrictEqual(en.kazmaErrorLines({ problems: ["same", "same"] }), ["same"]);

// A page without a catalog (the sign-in page) still reads in English.
const bare = { window: null };
bare.window = bare;
vm.createContext(bare);
vm.runInContext(fs.readFileSync(SRC, "utf8"), bare, { filename: SRC });
assert.deepStrictEqual(Array.from(bare.kazmaErrorLines(REFUSED)), [
  "“job review › active”: must be one of the offered choices",
  "“editorial review › notes” 1 › “day”: is not in the expected format",
]);

console.log("test_error_words: all checks passed");
