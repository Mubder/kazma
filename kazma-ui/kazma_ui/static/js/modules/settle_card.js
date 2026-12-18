/**
 * The settle card of a chat's unknown outcomes (review 7, R7-2).
 *
 * Something a chat sent outside Kazma whose outcome is unknown, and that no
 * card settled, keeps the chat where its receipts are: a move or a fork is
 * refused with `effect_unknown`. The chat page and the Time Travel page then
 * offer this card. It lists each such action -- its tool and when, never what
 * it sent or where -- and answers "It went out" or "Skip" on exactly the
 * receipts it showed (POST /api/chat/threads/{thread}/unknown-outcomes;
 * effect_journal.settle_unknown). Only the person whose call it was, or an
 * owner of the space, answers: the card says who when the reader may not,
 * and then offers no answer at all.
 *
 * window.KazmaSettleCard.offer(threadId, {toast}) -> Promise<boolean>:
 * true when it was settled. tests/js/test_settle_card.js holds the card.
 */
(function () {
  'use strict';

  function tx(key, fallback, vars) {
    if (typeof window.kazmaT === 'function') return window.kazmaT(key, fallback, vars);
    var text = fallback;
    for (var k in (vars || {})) text = text.split('{' + k + '}').join(String(vars[k]));
    return text;
  }

  function esc(text) {
    return String(text == null ? '' : text).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  // A value set into a sentence of either direction keeps its own.
  function isolate(text) { return '\u2068' + String(text == null ? '' : text) + '\u2069'; }

  function when(item) {
    try {
      if (item.at && window.KazmaFormat && typeof window.KazmaFormat.dateTime === 'function') {
        return window.KazmaFormat.dateTime(item.at) || item.when || '';
      }
    } catch (e) { /* the server's UTC text */ }
    return item.when || '';
  }

  function url(threadId) {
    return '/api/chat/threads/' + encodeURIComponent(threadId) + '/unknown-outcomes';
  }

  /** The receipts the reader may answer: the card is bound to exactly these. */
  function receiptsOf(card) {
    return ((card && card.items) || []).filter(function (i) { return i && i.may_answer && i.receipt; })
      .map(function (i) { return String(i.receipt); });
  }

  /** Who may settle what the reader may not ("" when the reader may settle all). */
  function onlyText(card) {
    var items = (card && card.items) || [];
    var theirs = items.filter(function (i) { return !i.may_answer; });
    if (!theirs.length) return '';
    var names = [];
    theirs.forEach(function (i) {
      (i.answered_by_names || []).forEach(function (n) { if (n && names.indexOf(n) < 0) names.push(n); });
    });
    return names.length
      ? tx('chat.settle_only', 'Only these can settle it: {names}.', { names: names.map(isolate).join(', ') })
      : tx('chat.settle_only_unnamed', 'Only the person who asked for it, or an owner of this space, can settle it.');
  }

  /** The card's body: what it asks, each action (tool, when), who may answer. */
  function bodyHtml(card) {
    var items = (card && card.items) || [];
    var html = '<p class="confirm-message">' + esc(tx('chat.settle_body',
      'Kazma does not know whether these happened. Check each where it was sent, then choose: “It went out” (it stands as done), or “Skip” (you have seen it and decided; Kazma still asks before that tool runs again). Either answer lets the chat be moved or forked.')) +
      '</p><ul>';
    items.forEach(function (i) {
      html += '<li dir="auto" data-settle-item="' + esc(i.receipt) + '">' +
        esc(tx('chat.settle_item', '{tool} at {when}', { tool: isolate(i.tool), when: isolate(when(i)) })) + '</li>';
    });
    html += '</ul>';
    var only = onlyText(card);
    if (only) html += '<p class="confirm-message" data-settle-only>' + esc(only) + '</p>';
    return html;
  }

  /** The card's buttons: its answers when the reader may give one, then
   *  Cancel (last: Enter never settles). *pick(answer)* is each one's handler. */
  function actions(card, pick) {
    var out = [];
    var answerable = receiptsOf(card).length > 0;
    if (answerable) {
      out.push({ label: tx('chat.hitl_effect_went_out', 'It went out'), variant: 'btn-primary', close: true,
                 handler: pick('went_out') });
      out.push({ label: tx('chat.hitl_effect_skip', 'Skip'), variant: 'btn-outline', close: true,
                 handler: pick('skip') });
    }
    out.push({ label: answerable ? tx('common.cancel', 'Cancel') : tx('common.close', 'Close'),
               variant: 'btn-ghost', close: true, handler: pick('') });
    return out;
  }

  /** Why an answer was not taken, in the page's language. */
  function errorText(code) {
    if (code === 'not_yours') {
      return tx('chat.settle_err_not_yours', 'Not settled: only the person who asked for it, or an owner of this space, can settle it.');
    }
    if (code === 'gone') return tx('chat.settle_none', 'Nothing is left to settle. Try again.');
    return tx('chat.settle_err_unread', 'Not settled: it could not be read just now. Try again in a moment.');
  }

  function choose(card) {
    return new Promise(function (resolve) {
      var modal = window.Alpine && typeof window.Alpine.store === 'function' && window.Alpine.store('modal');
      if (!modal) { resolve(''); return; }
      var done = false;
      function pick(value) { return function () { if (!done) { done = true; resolve(value); } }; }
      modal.show({ title: tx('chat.settle_title', 'Did it go out?'), body: bodyHtml(card), size: 'md',
                   onClose: pick(''), actions: actions(card, pick) });
    });
  }

  /** Show the settle card of *threadId*'s unknown outcomes; true when settled. */
  async function offer(threadId, opts) {
    var toast = (opts && opts.toast) || function () {};
    var card = await window.kazmaGetJson(url(threadId), { unwatched: true });
    if (!card || !card.ok) { toast(errorText('unread'), 'error'); return false; }
    if (!(card.items || []).length) { toast(errorText('gone'), 'info'); return false; }
    var said = await choose(card);
    if (!said) return false;
    try {
      await window.kazmaSave(url(threadId), { method: 'POST', body: { receipts: receiptsOf(card), answer: said } });
    } catch (e) {
      toast(errorText(e && e.body && e.body.error), 'error');
      return false;
    }
    toast(tx('chat.settle_done', 'Settled. The chat can be moved or forked now.'), 'success');
    return true;
  }

  window.KazmaSettleCard = { offer: offer, bodyHtml: bodyHtml, actions: actions, receiptsOf: receiptsOf,
                             errorText: errorText };
})();
