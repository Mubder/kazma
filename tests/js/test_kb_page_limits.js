// Run from the checkout with node tests/js/test_kb_page_limits.js.
const assert = require("node:assert/strict");
global.window = {
  KazmaFormat: { number: String },
  kazmaCount: (key, count, values) => JSON.stringify({ key, count, ...values }),
  kazmaT: (key, fallback, values) => JSON.stringify({ key, ...values }),
  showToast() {},
};
require("../../kazma-ui/kazma_ui/static/js/kb.js");

async function run() {
  const page = window.knowledgePage();
  page.form = { id: "docs", seed_url: "https://example.test/", scope: "site" };
  page.pageCap = 1000;
  page.delayMs = 300;
  page.previewResult = { page_cap: 1000, scopes: { site: { pages: 239 } } };
  assert.equal(page.chosenLimit(), 239);
  const delay = JSON.parse(page.delayEstimate());
  assert.equal(delay.count, 239);
  assert.deepEqual(JSON.parse(delay.seconds), {key: "knowledge.wait_seconds", count: 72, n: "72"});
  assert.deepEqual(page.limitChoices(), [200, 500, 1000]);
  page.previewResult.page_cap = page.pageCap = 200;
  assert.equal(page.chosenLimit(), 200);
  assert.equal(page.previewOverCap(), true);
  const warning = JSON.parse(page.limitWarning());
  assert.equal(warning.count, 200);
  assert.deepEqual(JSON.parse(warning.left), {key: "knowledge.pages_count", count: 39, n: "39"});
  assert.deepEqual(page.limitChoices(), [200]);

  const sent = [];
  global.fetch = async (url, options) => {
    sent.push(JSON.parse(options.body));
    return { json: async () => ({ ok: true, job_id: "abc" }) };
  };
  page._pollJob = () => {};
  page.pageLimit = "0";
  page.canLiftLimit = true;
  window.kazmaConfirm = async () => false;
  await page.ingest("site");
  assert.equal(sent.length, 0);
  window.kazmaConfirm = async () => true;
  await page.ingest("site");
  assert.equal(sent[0].max_pages, 0);
  page.form = { id: "docs", seed_url: "https://example.test/", scope: "site" };
  await page.ingest("site");
  assert.equal(sent[1].max_pages, null);
  page.form = { id: "docs", seed_url: "https://example.test/", scope: "site" };
  page.pageLimit = "200";
  await page.ingest("site");
  assert.equal(sent[2].max_pages, 200);
  let continued;
  page.activeJob = { job_id: "docs:abc", after: 200, next_pages: 39 };
  global.fetch = async url => {
    continued = url;
    return { json: async () => ({ ok: true, job_id: "docs:abc" }) };
  };
  await page.resumeCrawl();
  assert.equal(continued, undefined);
  await page.resumeCrawl(true);
  assert.equal(continued, "/api/kb/jobs/docs%3Aabc/resume?after=200");
  page.activeJob = { job_id: "docs:abc", resume_available: true };
  await page.resumeCrawl();
  assert.equal(continued, "/api/kb/jobs/docs%3Aabc/resume");
}
run().catch(error => { console.error(error); process.exitCode = 1; });
