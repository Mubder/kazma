"use strict";
// Every retained research session can be reached from the Research page.
//
// The history keeps more sessions than one page of the list shows (256
// research runs, 1,024 chat searches), and the page asked only for the
// newest: the oldest could not be listed, archived or deleted from it. The
// list answers with a cursor for its older page; the page shows "Show
// older" while there is one, and the click adds that page. Run through the
// real loader with fetch stubbed, in both languages; a list with no older
// page shows no button (the negative control).
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

const source = fs.readFileSync(
  path.join(__dirname, '../../kazma-ui/kazma_ui/static/js/research.js'), 'utf8',
).replace(/\r\n/g, '\n');

const NOW = Date.parse('2026-12-17T10:00:00Z') / 1000;
const NEW = { id: 'rs_new', topic: 'Newest run', depth: 'deep', status: 'done', created_at: NOW - 60 };
const OLD = { id: 'rs_oldest', topic: 'Oldest run', depth: 'deep', status: 'done', created_at: NOW - 86400 * 90 };

async function page(lang, { older }) {
  const elements = new Map();
  const element = id => {
    if (!elements.has(id)) elements.set(id, { innerHTML: '', textContent: '', style: {} });
    return elements.get(id);
  };
  const requested = [];
  const window = {
    KAZMA_LANG: lang,
    t: key => key,
    KAZMA_I18N: { 'research.ui.show_older': { en: 'Show older', ar: 'عرض الأقدم' } },
    KazmaFormat: { relative: () => 'now', date: () => 'today' },
    kazmaCount: (key, n) => n + '',
  };
  vm.runInNewContext(source, {
    window,
    document: { readyState: 'loading', addEventListener() {}, getElementById: element, hidden: false },
    fetch: async url => {
      requested.push(url);
      let body = { tasks: [] };
      if (url.includes('cursor=')) body = { sessions: [OLD], next_cursor: '' };
      else if (url.includes('kind=research')) body = { sessions: [NEW], next_cursor: older ? 'cursor-after-new' : '' };
      else if (url.includes('/sessions')) body = { sessions: [], next_cursor: '' };
      else if (url.includes('/papers')) body = { papers: [] };
      return { ok: true, json: async () => body };
    },
  });
  const settle = async () => { for (let i = 0; i < 8; i++) await new Promise(r => setImmediate(r)); };
  window.KazmaResearch.load();
  await settle();
  return { window, list: () => element('research-list').innerHTML, requested, settle };
}

for (const lang of ['en', 'ar']) {
  const label = lang === 'ar' ? 'عرض الأقدم' : 'Show older';

  test(`${lang}: an older page is offered and its sessions are listed`, async () => {
    const shown = await page(lang, { older: true });
    assert.ok(shown.list().includes('data-act="older"') && shown.list().includes(label));
    assert.ok(!shown.list().includes('rs_oldest'));
    shown.window.KazmaResearch.loadOlder('research');
    await shown.settle();
    assert.ok(shown.requested.some(url => url.includes('kind=research') && url.includes('cursor=cursor-after-new')));
    assert.ok(shown.list().includes('data-task-id="session:rs_oldest"'), 'the oldest session can be acted on');
    assert.ok(!shown.list().includes('data-act="older"'), 'no button once the last page is shown');
  });

  test(`${lang}: negative control, a list with no older page has no button`, async () => {
    const shown = await page(lang, { older: false });
    assert.ok(shown.list().includes('session:rs_new'));
    assert.ok(!shown.list().includes('data-act="older"'));
  });
}
