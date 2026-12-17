/**
 * Model details says the day a catalog price was read, the page's way.
 * Run: node tests/js/test_model_price_day.js
 *
 * Every catalog price was shown under one month for the whole catalog
 * ("as of 2026-11"). Each price now has its own day, and one its maker gave
 * a last day says so once that day has passed. The day is written the page's
 * way: 2026-12-17 as the list has it reads turned round in an Arabic line.
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const jsDir = path.join(__dirname, "..", "..", "kazma-ui", "kazma_ui", "static", "js");

let fail = 0;
function ok(name, cond, detail) {
  if (!cond) {
    fail++;
    console.error("FAIL", name, detail === undefined ? "" : detail);
  } else {
    console.log("ok  ", name);
  }
}

function page(lang) {
  const sandbox = { console, Intl, Date, document: { documentElement: { lang: lang } } };
  sandbox.window = sandbox;
  sandbox.globalThis = sandbox;
  for (const f of ["locale_format.js", "settings_hub.js"]) {
    vm.runInNewContext(fs.readFileSync(path.join(jsDir, f), "utf8"), sandbox, { filename: f });
  }
  const hub = sandbox.KazmaSettingsMixins.hub();
  hub.modelDetailsCatalogAsOf = "2026-11-08";
  return hub;
}

const catalog = (more) => Object.assign(
  { price: { input: 3, output: 15, source: "catalog" }, price_read_on: "2026-12-17", price_ended: "" }, more);

const en = page("en");
ok("the price's own day is said", en.modelPriceSource(catalog()) === "Kazma's catalog, as of Dec 17, 2026",
  en.modelPriceSource(catalog()));
ok("a price that ended says so", en.modelPriceSource(catalog({ price_ended: "2026-12-31" }))
  === "Kazma's catalog, as of Dec 17, 2026; this price ended on Dec 31, 2026",
  en.modelPriceSource(catalog({ price_ended: "2026-12-31" })));
ok("a row with no day says the catalog's", en.modelPriceSource(catalog({ price_read_on: "" })).endsWith("Nov 8, 2026"),
  en.modelPriceSource(catalog({ price_read_on: "" })));
ok("your price and the provider's have no day", en.modelPriceSource(catalog({ price: { source: "owner" } })) === "your price"
  && en.modelPriceSource(catalog({ price: { source: "provider" } })) === "the provider's list");

const ar = page("ar");
const day = ar.modelPriceDay("2026-12-17");
ok("Arabic has its own form of the day", day !== "2026-12-17" && day.includes("17") && day.includes("2026"), day);
ok("what is not a day is left as it is", ar.modelPriceDay("2026-11") === "2026-11" && ar.modelPriceDay("") === "");

// The end of a model: said beside its name, the owner's choice unchanged.
ok("a model shut down says since when", en.modelEndLine({ stopped: true, stops_on: "2026-12-11" })
  === "No longer served since Dec 11, 2026", en.modelEndLine({ stopped: true, stops_on: "2026-12-11" }));
ok("one whose day is not known says it is gone", en.modelEndLine({ stopped: true, stops_on: "" }) === "No longer served");
ok("one about to stop says the day", en.modelEndLine({ stopped: false, stops_on: "2027-01-14" })
  === "Its provider stops serving it on Jan 14, 2027");
ok("a model with no end says nothing", en.modelEndLine({ stopped: false, stops_on: "" }) === "" && en.modelEndLine(null) === "");

process.exit(fail ? 1 : 0);
