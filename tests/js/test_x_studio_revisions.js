/* Stale browser responses and confirmations cannot change publication intent. */
"use strict";
const assert = require("assert");
const path = require("path");
global.window = globalThis;
global.document = { documentElement: { lang: "en", getAttribute: () => "ltr" } };
global.showToast = () => {};
require(path.join(__dirname, "../../kazma-ui/kazma_ui/static/js/x_studio.js"));
const response = (data, ok = true) => ({ ok, json: async () => data });
const deferred = () => {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return { promise, resolve };
};

(async () => {
  global.location = { href: "http://localhost/x" };
  global.addEventListener = global.removeEventListener = () => {};
  const navigation = xStudioPage();
  global.history = {state: {current: 1}, replaceState(state, _, url) {
    assert.equal(state.current, 1);
    global.location.href = url.href;
  }};
  global.fetch = async () => response({ok: true, threads: [], items: [], operations: [], entries: []});
  navigation.selectTab('threads');
  assert.equal(navigation.activeTab, 'studio');
  assert.equal(new URL(global.location.href).searchParams.get('tab'), 'threads');
  navigation.selectTab('agent');
  assert.equal(navigation.tab, 'datasets');
  navigation.selectTab('invalid');
  assert.equal(navigation.tab, 'datasets');
  assert.equal(navigation.requestedPanel('inbox'), 'conversations');
  let focus;
  document.getElementById = name => ({ focus() { focus = name; } });
  for (const dir of ['rtl', 'ltr']) {
    document.documentElement.dir = dir;
    navigation.tabsKeydown({ key: 'End', preventDefault() {} });
    assert.equal(focus, 'xs-tab-activity');
    navigation.tabsKeydown({ key: dir === 'rtl' ? 'ArrowRight' : 'ArrowLeft', preventDefault() {} });
    assert.equal(focus, 'xs-tab-insights');
    navigation.tabsKeydown({ key: 'Home', preventDefault() {} });
    assert.equal(focus, 'xs-tab-today');
  }
  global.location.href = 'http://localhost/x';
  const uploader = xStudioPage();
  const crisis = xStudioPage();
  crisis._composerLoaded = true;
  crisis.$nextTick = () => {};
  crisis.onInput = () => {};
  crisis.status = {verified_account_id: '47', can_post:false,
    governance:{level:'crisis',statement_account:'47',statement:'We are investigating.',revision:3}};
  crisis.replyToId = '99';
  global.kazmaConfirm = async () => { crisis.text = 'newer edit'; return true; };
  await crisis.stageStatement();
  assert.equal(crisis.text, 'newer edit');
  global.kazmaConfirm = async () => true;
  await crisis.stageStatement();
  assert.equal(crisis.text, crisis.status.governance.statement);
  assert.equal(crisis.replyToId, '');
  assert.equal(crisis.status.can_post, false);
  uploader.status = {can_post:true, verified_account_id:"123", handle:"harbor"};
  uploader.uploadImage = "data:image/png;base64,AAAA";
  uploader.uploadAlt = "وصف";
  uploader.$refs = {imageFile:{value:"image.png"}};
  uploader.loadHealth = async () => {};
  const transfers = [];
  uploader._mutating = async (verb, path, body) => {
    transfers.push({verb,path,body});
    return response({ok:true, media_id:"55", expires_at:Date.now()/1000 + 1200});
  };
  global.kazmaConfirm = async () => false;
  await uploader.sendImage();
  global.kazmaConfirm = async () => { uploader.uploadAlt = "new"; return true; };
  await uploader.sendImage();
  assert.deepStrictEqual(transfers, []);
  global.kazmaConfirm = async () => true;
  await uploader.sendImage();
  assert.deepStrictEqual(transfers, [{verb:"POST",path:"/api/x/media",body:{
    expected_account_id:"123",encoded:"AAAA",alt_text:"new"}}]);
  assert.equal(uploader.mediaIds, "55");
  assert.equal(uploader.uploadImage, "");
  for (const [code, said] of [["not_uploaded", "upload_not_sent"], ["description_unknown", "description_unknown"],
    ["rejected", "upload_refused"], ["not_sent", "upload_refused"], ["unknown", "upload_unknown"]]) {
    const failing = Object.assign(xStudioPage(), {status: uploader.status, uploadImage: "data:image/png;base64,AAAA",
      uploadAlt: "وصف", _mutating: async () => response({ok:false, code}, false)});
    await failing.sendImage();
    assert.equal(failing.uploadMessage, "x_studio." + said);
  }
  uploader.attachReceipt({state:"unconfirmed", media_id:"99", expires_at:Date.now()/1000 + 1200});
  uploader.attachReceipt({state:"ready", media_id:"98", expires_at:0});
  assert.equal(uploader.mediaIds, "55");
  // A menu jump can destroy the Alpine scope before the first reads settle.
  for (const leave of [true, false]) {
    const studio = xStudioPage(), pendingRead = deferred();
    const watched = [];
    global.fetch = () => pendingRead.promise;
    studio.$watch = field => watched.push(field);
    studio.onInput = () => {};
    const ready = studio.init();
    if (leave) studio.destroy();
    pendingRead.resolve(response({ ok: true }));
    await ready;
    if (leave) assert.deepStrictEqual(watched, []);
    else {
      assert(watched.includes("replyToId"));
      studio.destroy();
    }
  }

  let page = xStudioPage();
  page.drafts = [{ id: "last-good" }];
  global.fetch = async () => response({ ok: false, error: "Database unavailable" }, false);
  await page.loadDrafts();
  assert.strictEqual(page.drafts[0].id, "last-good");
  assert.strictEqual(page.loadStates.drafts.error, "Database unavailable");
  assert.strictEqual(page.loadStates.drafts.loading, false);

  const older = deferred(), newer = deferred();
  let calls = 0;
  global.fetch = () => (++calls === 1 ? older.promise : newer.promise);
  const first = page.loadDrafts(), second = page.loadDrafts();
  newer.resolve(response({ ok: true, drafts: [{ id: "new" }] }));
  await second;
  older.resolve(response({ ok: true, drafts: [{ id: "old" }] }));
  await first;
  assert.strictEqual(page.drafts[0].id, "new");

  page = xStudioPage();
  const previewOld = deferred(), previewNew = deferred();
  calls = 0;
  global.fetch = () => (++calls === 1 ? previewOld.promise : previewNew.promise);
  page._previewSequence = 1;
  const p1 = page.refreshPreview();
  page._previewSequence = 2;
  const p2 = page.refreshPreview();
  previewNew.resolve(response({ ok: true, chars: 22 }));
  await p2;
  previewOld.resolve(response({ ok: true, chars: 11 }));
  await p1;
  assert.strictEqual(page.preview.chars, 22);

  page = xStudioPage();
  page.text = "Reviewed post";
  page.status = { can_post: true, handle: "@demo", verified_account_id: "123" };
  const confirm = deferred();
  let confirmations = 0, sends = 0;
  global.kazmaConfirm = () => { confirmations++; return confirm.promise; };
  page._mutating = async () => { sends++; return response({ ok: true }); };
  const pending = page.postNow();
  await page.postNow();
  assert.strictEqual(page.busy, true);
  assert.strictEqual(confirmations, 1);
  page.text = "Changed during confirmation";
  confirm.resolve(true);
  await pending;
  assert.strictEqual(sends, 0);
  assert.strictEqual(page.busy, false);

  function composer() {
    return Object.assign(xStudioPage(), {
      status: { can_post: true, handle: "@old", verified_username: "demo", verified_account_id: "123" },
      text: "مرحبا", when: "2031-06-02T12:00",
      onInput() {}, loadDrafts() {}, loadQueue() {}, loadStatus() {}, loadAudit() {}
    });
  }
  for (const method of ["postNow", "schedule"]) {
    page = composer();
    page.replyTo({ tweet_id: "654" });
    let prompt, sent;
    global.kazmaConfirm = async options => { prompt = options; return true; };
    page._mutating = async (_, url, payload) => {
      sent = payload;
      return response({ ok: true, posted: true, scheduled: true, tweet_id: "789" });
    };
    await page[method]();
    assert.strictEqual(page.replyToId, "", "Never continue a thread implicitly");
    assert.strictEqual(page.text, "");
    assert.strictEqual(sent.reply_to_id, "654");
    assert.strictEqual(sent.expected_account_id, "123");
    assert.equal(sent.expected_audience, "unknown");
    assert(prompt.message.includes("x_studio.audience_unknown"));
    for (const part of ["@demo", "123", "654", "مرحبا"]) assert(prompt.message.includes(part));
    assert(!prompt.message.includes("@old"));
    if (method === "schedule") assert(prompt.message.includes(sent.when));
    else {
      page.continueThread();
      assert.strictEqual(page.replyToId, "789");
    }
    for (const change of [
      p => { p.status.verified_account_id = "456"; },
      p => { p.replyToId = "789"; },
      p => { p.composeMode = "quote"; p.quoteOf = "555"; },
      p => { p.mediaIds = "456"; },
      ...(method === "schedule" ? [p => { p.when = "2031-07-02T12:00"; }] : [])
    ]) {
      page = composer();
      let attempted = false;
      global.kazmaConfirm = async () => { change(page); return true; };
      page._mutating = async () => { attempted = true; return response({ ok: true }); };
      await page[method]();
      assert(!attempted);
      assert.strictEqual(page.text, "مرحبا");
    }
  }
  // A draft's source age is in the question, and in what is said after it goes.
  const toasts = [];
  global.showToast = (text, kind) => toasts.push([text, kind]);
  for (const [lang, words] of [["en", "Forty days"], ["ar", "أربعون يومًا"]]) {
    document.documentElement.lang = lang;
    for (const method of ["postNow", "schedule"]) {
      page = composer();
      page.proposalId = "prop_a:1";
      page.preview = {notice: {en: "Forty days", ar: "أربعون يومًا"}};
      let asked = "";
      global.kazmaConfirm = async options => { asked = options.message; return true; };
      page._mutating = async () => response({ok: true, posted: true, scheduled: true, notice: page.preview.notice});
      toasts.length = 0;
      await page[method]();
      assert(asked.includes(words));
      assert.deepStrictEqual(toasts[1], [words, "warning"]);
    }
    page = composer();
    page.preview = {notice: {en: "Forty days", ar: "أربعون يومًا"}};
    global.kazmaConfirm = async options => { assert(!options.message.includes(words)); return false; };
    await page.postNow();
    // A held reply says it the same way, before it is approved and after.
    const reply = {summon_id: "7", reply: "Reviewed", notice: page.preview.notice};
    for (const said of [true, false]) {
      let asked = "";
      page = Object.assign(xStudioPage(), {loadConversations: async () => {}});
      page._mutating = async () => response({ok: true, action: "posted", ...(said ? {notice: reply.notice} : {})});
      global.kazmaConfirm = async options => { asked = options.message; return true; };
      toasts.length = 0;
      await page.convAction("approve", said ? reply : {...reply, notice: {}});
      assert.equal(asked.includes(words), said);
      assert.deepStrictEqual(toasts.filter(toast => toast[1] === "warning"), said ? [[words, "warning"]] : []);
    }
  }
  document.documentElement.lang = "en";
  // An opt-out is undone only after its words were shown and a reason chosen.
  global.kazmaInstallSettings = () => true;
  const optedOut = {summon_id: "9", liftWhy: "", opt_out: {state: "asked", at: 12.5, said_at: 10, person: "sam",
    words: "stop the clock", may_lift: true}};
  for (const [status, kind] of [[200, "success"], [409, "error"]]) {
    const sent = [];
    let asked = null;
    page = Object.assign(xStudioPage(), {loadConversations: async () => {}, convWhen: at => "at " + at});
    page._mutating = async (method, url, body) => { sent.push([method, url, body]); return {...response({ok: status === 200}, status === 200), status}; };
    global.kazmaConfirm = async options => { asked = options; return false; };
    await page.liftOptOut(optedOut);
    assert.equal(asked, null);  // no reason yet: nothing is asked
    optedOut.liftWhy = "misread";
    await page.liftOptOut(optedOut);
    assert(asked.message.includes("stop the clock") && asked.message.includes("at 10\n"));
    assert.deepStrictEqual(sent, []);
    global.kazmaConfirm = async () => true;
    toasts.length = 0;
    await page.liftOptOut(optedOut);
    assert.deepStrictEqual(sent, [["POST", "/api/x/reply/opt-out/lift", {summon_id: "9", seen_at: 12.5, why: "misread"}]]);
    assert.equal(toasts[0][1], kind);
    optedOut.liftWhy = "";
  }
  page = Object.assign(xStudioPage(), {loadConversations: async () => {}});
  for (const [answer, kinds] of [[{ok: true, done: true}, []], [{ok: true, done: false}, ["warning"]], [{ok: false, error: "X said no"}, ["error"]]]) {
    page._mutating = async (method, url) => { assert.equal(url, "/api/x/reply/read-rest"); return response(answer, answer.ok); };
    toasts.length = 0;
    page.convLoading = false;
    await page.readTheRest();
    assert.deepStrictEqual(toasts.map(toast => toast[1]), kinds);
  }
  global.showToast = () => {};
  // Another draft, or other words, never borrow the last one's notice.
  page = Object.assign(xStudioPage(), {queueComposerSave() {}, refreshPreview() {}, preview: {notice: {en: "Forty days"}}});
  page.onInput();
  clearTimeout(page._previewTimer);
  assert.equal(page._notice(page.preview), "");
  // A post that was not sent is a new request at the next click; one that may have gone is the same.
  for (const [again, same] of [[true, false], [false, true]]) {
    page = composer();
    const keys = [];
    global.kazmaConfirm = async () => true;
    page._mutating = async (_, url, payload) => { keys.push(payload.idempotency_key); return response({ok:false, retry_allowed:again}, false); };
    await page.postNow();
    await page.postNow();
    assert.equal(keys.length, 2);
    assert.equal(keys[0] === keys[1], same);
  }
  page = composer();
  page.composeMode = "quote";
  page.quoteOf = "https://x.com/example/status/456";
  page.health = { capabilities: { media: "allowed" } };
  page.mediaIds = "777, 888";
  let shown;
  global.kazmaConfirm = async options => { shown = options.message; return false; };
  await page.postNow();
  for (const value of ["456", "777", "888"]) assert(shown.includes(value));
  for (const invalid of ["", "bad", "https://unrelated.test/status/777"]) {
    page.quoteOf = invalid;
    shown = null;
    await page.postNow();
    assert.strictEqual(shown, null);
  }
  page = composer();
  page.replyTo({ tweet_id: "660" });
  page.useDraft({ id: "a", text: "standalone" });
  assert.strictEqual(page.replyToId, "");
  page._mutating = async () => response({});
  global.kazmaConfirm = async () => true;
  await page.schedule();
  assert.strictEqual(page.text, "standalone");

  page = composer();
  page.health = {capabilities: {media: "allowed"}};
  page.mediaIds = "1234";
  const bookings = [];
  page._mutating = async (_, url, payload) => { bookings.push({url, payload}); return response({ok:true, scheduled:true}); };
  global.kazmaConfirm = async options => options.message.includes("1234");
  await page.schedule();
  assert.deepStrictEqual(bookings[0].payload.media_ids, ["1234"]);
  const item = {id: "book", version: 2, media_ids: ["1234"], account_id: "123",
    can_reschedule: true, text: "new date", editWhen: "2031-06-04T15:00"};
  page.queue = [item];
  global.kazmaConfirm = async () => { item.editWhen = "2031-06-04T15:30"; return true; };
  await page.reschedule(item);
  assert.equal(bookings.length, 1);
  global.kazmaConfirm = async options => options.message.includes("1234") && options.message.includes("new date");
  await page.reschedule(item);
  assert.equal(bookings[1].payload.expected_version, 2);

  page = xStudioPage();
  const approveConfirm = deferred();
  global.kazmaConfirm = () => approveConfirm.promise;
  const row = { summon_id: "123", approval_token: "old-revision", reply: "Reviewed reply" };
  const requests = [];
  page._mutating = async (method, url, body) => { requests.push({ method, url, body }); return response({ ok: false, error: "Stale revision" }, false); };
  page.loadConversations = async () => {};
  const approving = page.convAction("approve", row);
  await page.convAction("approve", row);
  row.approval_token = "new-revision";
  approveConfirm.resolve(true);
  await approving;
  assert.strictEqual(requests.length, 1);
  assert.strictEqual(requests[0].body.approval_token, "old-revision");
  assert.strictEqual(page.convBusy, "");

  const removals = [], results = [];
  global.kazmaConfirm = async options => { removals.push(options); return true; };
  global.showToast = (text, type) => results.push(type);
  page._mutating = async () => response({});
  await page.convAction("delete", {...row, can_archive:false});
  assert.strictEqual(removals.length, 0);
  await page.convAction("delete", {...row, can_archive:true, tweet_id:""});
  assert.strictEqual(removals[0].confirmText, "x_studio.archive");
  assert.ok(removals[0].message.includes("x_studio.archive_hint"));
  assert.strictEqual(results[0], "error");
  page._mutating = async () => response({ok:true});
  await page.convAction("delete", {...row, can_archive:true, tweet_id:"99333"});
  assert.strictEqual(removals[1].confirmText, "x_studio.delete_archive");
  assert.ok(removals[1].message.includes("99333"));
  assert.strictEqual(results[1], "success");
  let denial;
  page._mutating = async (_, url, body) => { denial = body; return response({ok:true}); };
  await page.convAction("deny", {...row, issue:"tone"});
  assert.ok(removals[2].message.includes("x_studio.issue_tone"));
  assert.strictEqual(denial.issue, "tone");

  page = xStudioPage();
  const cancelConfirm = deferred();
  global.kazmaConfirm = () => cancelConfirm.promise;
  const booking = { id: "operation", version: 1, can_cancel: true, summary: "Reviewed booking" };
  let sentVersion;
  page._mutating = async (method, url, body) => { sentVersion = body.expected_version; return response({ ok: false }, false); };
  const cancelling = page.cancel(booking);
  booking.version = 2;
  cancelConfirm.resolve(true);
  await cancelling;
  assert.strictEqual(sentVersion, 1);

  page = xStudioPage();
  global.fetch = async () => response({ ok: true, count: 2, next_cursor: "next", items: [
    { id: "held", due_at: 1, state: "awaiting_approval", can_cancel: true },
    { id: "unknown", due_at: 2, state: "outcome_unknown", needs_reconciliation: true },
  ] });
  await page.loadQueue();
  assert.strictEqual(page.queue.length, 2);
  assert.strictEqual(page.queue[1].state, "outcome_unknown");
  assert.strictEqual(page.queueCount, 2);
  assert.strictEqual(page.queueNext, "next");

  const operation = { id: 'uncertain', version: 2, account_id: '123', text: 'Check me' };
  const checks = [];
  page._mutating = async (_, path, body) => {
    checks.push(body);
    return response(body.candidate_id ? { ok: true } : { ok: true, code: 'review_match', candidate_id: '789' });
  };
  page.loadOperations = async () => {};
  await page.checkOnX(operation);
  assert.strictEqual(operation.candidateId, '789');
  global.kazmaConfirm = async () => false;
  await page.checkOnX(operation, '789');
  assert.deepStrictEqual(checks, [{ expected_version: 2 }]);
  global.kazmaConfirm = async () => true;
  await page.checkOnX(operation, '789');
  assert.deepStrictEqual(checks[1], { expected_version: 2, candidate_id: '789' });

  page = xStudioPage();
  const threadConfirm = deferred();
  global.kazmaConfirm = () => threadConfirm.promise;
  const thread = { id: "thread", revision: 7, approval_token: "reviewed-token",
    segments: [{ index: 0, text: "Reviewed segment", state: "awaiting_approval" }] };
  const threadRequests = [];
  global.fetch = async (url, options) => {
    if (options) threadRequests.push({ url, body: JSON.parse(options.body) });
    return response(options ? { ok: true } : { ok: true, threads: [] });
  };
  const publishing = page.threadAction(thread, "publish");
  await page.threadAction(thread, "publish");
  assert.strictEqual(page.threadBusy, true);
  thread.revision = 8; thread.approval_token = "changed-token";
  threadConfirm.resolve(true);
  await publishing;
  assert.strictEqual(threadRequests.length, 1);
  assert.strictEqual(threadRequests[0].body.expected_revision, 7);
  assert.strictEqual(threadRequests[0].body.approval_token, "reviewed-token");
  assert.strictEqual(page.threadBusy, false);

  // One field the account cannot keep never stops the rest from being saved,
  // and Studio says saved only when everything typed is.
  global.t = key => key === "x_studio.composer_left_out" ? "not saved: {fields}" : key;
  global.setTimeout = () => 0;  // only explicit saves run here
  const plan = () => ({ id: "plan", account: "123", zone: "UTC", objective: "Hours", occasion: "Harbor", day: "2040-01-01",
    unit_cents: 25, slots: [{ id: "one", text: "Opening", when: "2040-01-01T12:00" }] });
  const savedPage = () => {
    const studio = xStudioPage();
    Object.assign(studio, { campaign: plan(), _composerLoaded: true, _composerRevision: 1, composerSavedAt: 1, puts: [] });
    studio._composerSaved = studio._composerSignature();
    studio._mutating = async (verb, url, body) => {
      studio.puts.push(JSON.parse(JSON.stringify(body)));
      return response({ ok: true, revision: body.expected_revision + 1, updated_at: 2 });
    };
    return studio;
  };
  page = savedPage();
  page.campaign.unit_cents = 0.5;
  page.text = "A post typed after the rate";
  await page.saveComposer();
  assert.strictEqual(page.puts.length, 1, "The invalid rate must not stop the save");
  assert.strictEqual(page.puts[0].text, "A post typed after the rate");
  assert.strictEqual(page.puts[0].campaign.objective, "Hours");
  assert.strictEqual(page.puts[0].campaign.unit_cents, 25, "The last saved rate stays");
  assert.strictEqual(page.campaign.unit_cents, 0.5, "The field keeps what was typed");
  assert(page.campaignRateRefused());
  assert(page.composerNotice().says.startsWith("not saved: "));
  assert(page.composerNotice().says.includes("x_studio.campaign_unit"));
  await page.saveComposer();
  assert.strictEqual(page.puts.length, 1, "Nothing new to save");
  page.campaign.unit_cents = null;
  assert.strictEqual(page.composerNotice().says, "common.saving", "Never saved while an edit waits");
  await page.saveComposer();
  assert.strictEqual(page.puts[1].campaign.unit_cents, null, "A cleared rate is a choice");
  assert.strictEqual(page.composerNotice().says, "x_studio.composer_saved");

  // "25e" reads as empty. So does a half-typed date. Neither clears what was saved.
  for (const [change, field, value] of [
    [p => p.readCampaignRate({ value: "", validity: { badInput: true } }), p => p.campaign.unit_cents, 25],
    [p => { p.campaign.day = ""; p.noteUnreadable({ dataset: { draftField: "plan" }, validity: { badInput: true } }); },
      p => p.campaign.day, "2040-01-01"],
    [p => { p.campaign.day = "20405-01-01"; }, p => p.campaign.day, "2040-01-01"],
    [p => { p.campaign.slots[0].when = "20405-01-01T12:00"; }, p => p.campaign.slots[0].when, "2040-01-01T12:00"],
    [p => { p.mediaIds = "1 2 3 4 5"; }, p => p.media_ids, []],
    [p => { p.replyToId = "https://x.com/a/status/1?" + "s".repeat(200); }, p => p.reply_to_id, ""],
  ]) {
    page = savedPage();
    page.text = "Kept";
    change(page);
    await page.saveComposer();
    assert.strictEqual(page.puts.length, 1);
    assert.strictEqual(page.puts[0].text, "Kept");
    assert.deepStrictEqual(field(page.puts[0]), value);
    assert(page.composerNotice().says.startsWith("not saved: "), change.toString());
    assert(!page.composerIsSaved());
  }

  // An answer that arrives after a newer edit covers only what was sent.
  page = savedPage();
  let answer = deferred();
  page._mutating = async (verb, url, body) => { page.puts.push(body.text); return answer.promise; };
  page.text = "first";
  let saving = page.saveComposer();
  page.text = "second";
  answer.resolve(response({ ok: true, revision: 2, updated_at: 3 }));
  await saving;
  assert.strictEqual(page.composerNotice().says, "common.saving");
  await page.saveComposer();
  assert.deepStrictEqual(page.puts, ["first", "second"]);

  // A refused save is said, and the next edit is saved. A draft changed in
  // another tab is never saved over.
  for (const status of [503, 409]) {
    page = savedPage();
    const answers = [{ ok: false, status, json: async () => { throw new SyntaxError("not JSON"); } },
      response({ ok: true, revision: 2, updated_at: 3 })];
    page._mutating = async (verb, url, body) => { page.puts.push(body.text); return answers.shift(); };
    page.text = "refused";
    await page.saveComposer();
    assert.strictEqual(page.composerError, "common.request_failed");
    assert.strictEqual(page.composerNotice().says, "x_studio.composer_not_saved");
    page.text = "typed after the refusal";
    await page.saveComposer();
    assert.deepStrictEqual(page.puts, status === 409 ? ["refused"] : ["refused", "typed after the refusal"]);
    assert.strictEqual(page.composerNotice().says, status === 409 ? "x_studio.composer_not_saved" : "x_studio.composer_saved");
  }

  // Leaving during a save still saves the newer text, and the next visit reads
  // the draft back only after that.
  page = savedPage();
  answer = deferred();
  const order = [];
  page._mutating = async (verb, url, body) => {
    order.push("put " + body.text);
    return body.text === "first" ? answer.promise : response({ ok: true, revision: 3, updated_at: 4 });
  };
  page.text = "first";
  page.saveComposer();
  page.text = "second";
  page.destroy();
  global.fetch = async () => { order.push("get"); return response({ ok: true, revision: 3, content: { text: "second" } }); };
  const nextVisit = xStudioPage(), reading = nextVisit.loadComposer();
  answer.resolve(response({ ok: true, revision: 2, updated_at: 3 }));
  await reading;
  assert.deepStrictEqual(order, ["put first", "put second", "get"]);
  assert.strictEqual(nextVisit.text, "second");

  // A save refused after leaving is said on whatever page is open.
  const said = [];
  global.showToast = text => said.push(text);
  page = savedPage();
  page._mutating = async () => response({ ok: false }, false);
  page.text = "lost";
  page.destroy();
  await window.kazmaXComposerLeaving;
  assert.deepStrictEqual(said, ["x_studio.composer_not_saved"]);
  console.log("X Studio retains stale data, ignores old responses, and binds confirmations to exact revisions.");
})().catch(error => { console.error(error); process.exitCode = 1; });
