/* Slash-command catalog for the Web composer (extracted from chat.js).
   chat.js reads window.KAZMA_SLASH_COMMANDS; keep this file loaded first.

   A command's description is interface text: it comes from the catalog in
   the page's language through window.kazmaT (base.html defines it before
   this script), the English here being the fallback. The menu used to hold
   English only, so typing "/" in an Arabic chat opened twenty English lines
   (live, 2026-09-28).
*/
(function (root) {
  "use strict";
  function d(key, en) {
    var f = root.kazmaT;
    return typeof f === "function" ? f(key, en) : en;
  }
  root.KAZMA_SLASH_COMMANDS = [
    { cmd: '/yolo', desc: d('chat.slash.yolo', 'Skip danger-tool approvals for this session (TTL)') },
    { cmd: '/yolo off', desc: d('chat.slash.yolo_off', 'Restore HITL approvals + clear tool grants') },
    { cmd: '/yolo status', desc: d('chat.slash.yolo_status', 'Show YOLO / grant status for this session') },
    { cmd: '/long', desc: d('chat.slash.long', 'Long budget for the next task') },
    { cmd: '/long on', desc: d('chat.slash.long_on', 'Long budget — approvals stay on') },
    { cmd: '/long mission', desc: d('chat.slash.long_mission', 'Same as Long: the Long budget for the next task') },
    { cmd: '/long yolo', desc: d('chat.slash.long_yolo', 'Long budget and skip danger-tool approvals') },
    { cmd: '/unrestricted', desc: d('chat.slash.unrestricted', 'Unrestricted budget, and YOLO') },
    { cmd: '/unrestricted off', desc: d('chat.slash.unrestricted_off', 'Back to Standard, and restore approvals') },
    { cmd: '/long off', desc: d('chat.slash.long_off', 'Back to Standard (approvals unchanged)') },
    { cmd: '/plan', desc: d('chat.slash.plan', 'Show plan-mode status (inspect then propose)') },
    { cmd: '/plan on', desc: d('chat.slash.plan_on', 'Plan mode — write/exec tools blocked until /plan go') },
    { cmd: '/plan go', desc: d('chat.slash.plan_go', 'Approve the plan and execute (HITL still on)') },
    { cmd: '/plan off', desc: d('chat.slash.plan_off', 'Leave plan mode') },
    { cmd: '/new', desc: d('chat.slash.new', 'Start a new chat session') },
    { cmd: '/reset', desc: d('chat.slash.reset', 'Clear this conversation history') },
    { cmd: '/steer', insert: '/steer ', desc: d('chat.slash.steer', 'Queue a note for the running task — edit, then Enter') },
    { cmd: '/steer!', insert: '/steer! ', desc: d('chat.slash.steer_bang', 'Pause the running task and inject a requirement') },
    { cmd: '/abort', desc: d('chat.slash.abort', 'Stop and abandon the running task') },
    { cmd: '/help', desc: d('chat.slash.help', 'List available slash commands') },
  ];
  var catalogNode = root.document && root.document.getElementById('kazma-command-catalog');
  if (catalogNode) {
    var catalog = JSON.parse(catalogNode.textContent);
    catalog.forEach(function (entry) {
      var cmd = '/' + entry.name;
      var existing = root.KAZMA_SLASH_COMMANDS.find(function (row) { return row.cmd === cmd; });
      var row = existing || {
        cmd: cmd,
        insert: cmd + (entry.arguments ? ' ' : ''),
        desc: root.KAZMA_LANG === 'ar' ? entry.description_ar : entry.description,
      };
      if (entry.arguments) row.desc += ' · ' + entry.arguments;
      if (entry.page) row.desc += ' · ' + d('chat.slash.page_action', 'Manage on its page');
      if (entry.admin_options) row.desc += ' · ' + d('chat.slash.admin_options', 'Some options require an administrator');
      if (!existing) root.KAZMA_SLASH_COMMANDS.push(row);
    });
  }

  // The catalog and the matching composer buttons offer the same actions.
  // Keep the array identity: chat keeps a reference across session switches.
  var get = root.kazmaGetJson;
  var bar = root.document && root.document.getElementById('capacity-bar');
  if (!bar || !get || !get.observe) return;
  var commands = root.KAZMA_SLASH_COMMANDS;
  var catalogRows = commands.slice();
  var requires = new Map([
    ['/long', 'long_allowed'], ['/long on', 'long_allowed'],
    ['/mission', 'long_allowed'], ['/long mission', 'long_allowed'],
    ['/plan on', 'plan_allowed'], ['/yolo', 'yolo_allowed'],
    ['/long yolo', 'yolo_allowed'], ['/unrestricted', 'unrestricted_allowed']
  ]);
  var version = 0;
  var session = '';
  var requested;
  var expiry;

  function offers(snapshot) {
    function allowed(command) {
      var key = requires.get(command);
      return !key || !!(snapshot && snapshot[key] === true);
    }
    var voiceAllowed = snapshot && snapshot.voice_allowed === true &&
      root.navigator.mediaDevices && root.navigator.mediaDevices.getUserMedia;
    document.querySelectorAll('#voice-btn, #voice-live-btn').forEach(function (button) {
      button.toggleAttribute('data-unavailable', !voiceAllowed);
    });
    if (snapshot && !voiceAllowed && root.KazmaVoice) root.KazmaVoice.teardown();
    commands.splice(0, commands.length);
    catalogRows.forEach(function (row) {
      if (allowed(row.cmd)) commands.push(row);
    });
    bar.querySelectorAll('.capacity-pill[data-cap]').forEach(function (button) {
      // When permission ends the off action must still be reachable.
      button.toggleAttribute('data-unavailable', !allowed(button.dataset.cap));
    });
    document.querySelectorAll('.welcome-hints .hint-chip').forEach(function (button) {
      var command = (button.getAttribute('onclick') || '').match(/sendPrompt\('(\/[^']+)'\)/);
      if (command && requires.has(command[1])) button.hidden = !allowed(command[1]);
    });
  }

  function busy(value) {
    bar.querySelectorAll('.capacity-pill[data-cap], .capacity-reset').forEach(function (button) {
      button.disabled = value;
    });
  }

  function current() {
    return root.KazmaChat && root.KazmaChat.currentSessionId && root.KazmaChat.currentSessionId();
  }

  offers(null);
  var release = get.observe('/api/chat/capacity', function () {
    var request = ++version;
    var chat = current();
    requested = chat;
    // A command can finish streaming before its new preset arrives. Never
    // choose between on and off from the previous snapshot in that gap.
    busy(true);
    return function (snapshot) {
      if (!bar.isConnected || version !== request || current() !== chat) return;
      busy(false);
      offers(snapshot && snapshot.ok ? snapshot : null);
      clearTimeout(expiry);
      if (snapshot && snapshot.yolo_active && snapshot.yolo_remaining_seconds != null) {
        expiry = setTimeout(function () {
          if (bar.isConnected && current() === chat) root.KazmaChat.refreshCapacity();
        }, Math.min(2147483647, (Math.max(0, snapshot.yolo_remaining_seconds) + 1) * 1000));
      }
    };
  });

  // The open-chat event includes the newly minted, still empty chat.
  function changed(event) {
    var next = event.detail.chat;
    if (!next || next === session) return;
    var previous = session;
    session = next;
    if (previous) {
      var read = bar.querySelector('#read-only-switch');
      if (read && read.getAttribute('aria-pressed') === 'true') read.click();
      if (root.KazmaVoice) root.KazmaVoice.teardown();
    }
    if (next !== requested && current() === next) {
      root.KazmaChat.refreshCapacity();
    }
  }
  document.addEventListener('kazma:memory-choice', changed);
  root.addEventListener('kazma:shell-leave', function () {
    release();
    clearTimeout(expiry);
    document.removeEventListener('kazma:memory-choice', changed);
  }, { once: true });
})(typeof window !== "undefined" ? window : globalThis);
