/* ═══════════════════════════════════════════════════════
   Kazma Voice — Browser voice recording + STT/TTS

   Features:
   - Hold-to-record microphone button (turn-based)
   - STT via backend providers (OpenAI, Groq, Cohere, NVIDIA)
   - TTS playback of assistant responses
   - Voice provider switching via /voice commands
   - Live streaming mode via WebSocket (/ws/voice) with VAD
   ═══════════════════════════════════════════════════════ */

(function() {
  'use strict';
  // Text built here: the catalog's text in the page's language, else the
  // English given; {name} placeholders filled from vars.
  function _k(key, en, vars) {
    if (typeof window.kazmaT === 'function') return window.kazmaT(key, en, vars);
    var s = en;
    if (vars) for (var v in vars) s = s.split('{' + v + '}').join(String(vars[v]));
    return s;
  }

  var mediaRecorder = null;
  var audioChunks = [];
  var isRecording = false;
  var stream = null;
  // Hold-to-record: a click (mousedown+mouseup in <700ms) used to send a
  // tiny WebM clip; Whisper invents a word ("you", "Thank you"). Cancel
  // in-flight getUserMedia if the button is released before recording
  // actually starts, and drop clips shorter than the hold floor.
  var _micGen = 0;
  var _micWanted = false;
  var _micSource = null;
  var _micStartedAt = 0;
  var _MIN_HOLD_MS = 700;
  var _MIN_BLOB_BYTES = 1500;

  // Config (persisted in localStorage)
  var STT_PROVIDER_KEY = 'kazma.sttProvider';
  var TTS_PROVIDER_KEY = 'kazma.ttsProvider';
  var TTS_ENABLED_KEY = 'kazma.ttsEnabled';

  async function syncVoiceSettingsWithBackend() {
    // The install's voice settings are the admin's: a member's page keeps the
    // providers this browser knows.
    if (typeof window.kazmaInstallSettings === 'function' && !window.kazmaInstallSettings()) return;
    try {
      var resp = await fetch('/api/settings/voice');
      if (resp.ok) {
        var settings = await resp.json();
        if (settings) {
          if (settings.stt_provider) {
            localStorage.setItem(STT_PROVIDER_KEY, settings.stt_provider);
          }
          if (settings.tts_provider) {
            localStorage.setItem(TTS_PROVIDER_KEY, settings.tts_provider);
          }
          // Do NOT copy settings.enabled onto kazma.ttsEnabled.
          // Voice.enabled is the STT/TTS subsystem (Telegram STT, Edge TTS,
          // …). The browser key is only `/voice on|off`. Copying enabled=true
          // re-armed auto-speak after every refresh, so `/voice off` never
          // stuck. Typed chat no longer auto-plays; this still must not
          // clobber a mute the operator set.
        }
      }
    } catch (e) {
      console.warn('[Voice] Failed to sync voice settings with backend:', e);
    }
  }

  function getSttProvider() {
    return localStorage.getItem(STT_PROVIDER_KEY) || 'openai';
  }

  function getTtsProvider() {
    return localStorage.getItem(TTS_PROVIDER_KEY) || 'edgetts';
  }

  function isTtsEnabled() {
    return localStorage.getItem(TTS_ENABLED_KEY) !== 'false'; // default true
  }

  // ── Recording ─────────────────────────────────────────

  async function startRecording(source) {
    if (isRecording || _micWanted) return;
    if (isStreaming) {
      showToast(_k('voice.ui.please_stop_live_voice_mode', 'Please stop Live Voice Mode first'), 'warning');
      return;
    }
    _micSource = source;
    _micWanted = true;
    var gen = ++_micGen;
    try {
      var mic = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!_micWanted || gen !== _micGen) {
        mic.getTracks().forEach(function(t) { t.stop(); });
        return;
      }
      stream = mic;
      audioChunks = [];

      // Prefer webm/opus, fall back to whatever the browser supports
      var mimeType = 'audio/webm;codecs=opus';
      if (!MediaRecorder.isTypeSupported(mimeType)) {
        mimeType = 'audio/webm';
        if (!MediaRecorder.isTypeSupported(mimeType)) {
          mimeType = ''; // let the browser decide
        }
      }

      var opts = mimeType ? { mimeType: mimeType } : {};
      mediaRecorder = new MediaRecorder(stream, opts);

      mediaRecorder.ondataavailable = function(e) {
        if (e.data.size > 0) audioChunks.push(e.data);
      };

      mediaRecorder.onstop = async function() {
        var held = this._heldMs || 0;
        var blob = new Blob(audioChunks, { type: mediaRecorder.mimeType || 'audio/webm' });
        cleanup();
        if (held < _MIN_HOLD_MS || blob.size < _MIN_BLOB_BYTES) {
          showToast(_k('voice.ui.hold_the_mic_to_record', 'Hold the mic to record'), 'info', 2000);
          return;
        }
        await sendForTranscription(blob);
      };

      if (!_micWanted || gen !== _micGen) {
        cleanup();
        return;
      }
      mediaRecorder.start(100); // collect in 100ms chunks
      _micStartedAt = Date.now();
      isRecording = true;
      updateUI(true);
    } catch (err) {
      _micWanted = false;
      console.error('[Voice] Microphone access denied:', err);
      showToast(_k('voice.ui.microphone_access_denied_please_allow', 'Microphone access denied. Please allow microphone access.'), 'error');
    }
  }

  function stopRecording(source) {
    // Only the input that started a hold can release it. Blur and teardown
    // pass no source and always cancel, including pending permission.
    if (source && source !== _micSource) return;
    _micSource = null;
    _micWanted = false;
    if (!isRecording || !mediaRecorder) {
      _micGen += 1; // cancel an in-flight getUserMedia start
      return;
    }
    mediaRecorder._heldMs = Date.now() - _micStartedAt;
    try { mediaRecorder.stop(); } catch (e) {}
    isRecording = false;
    updateUI(false);
  }

  function cleanup() {
    if (stream) {
      stream.getTracks().forEach(function(t) { t.stop(); });
      stream = null;
    }
    mediaRecorder = null;
  }

  function updateUI(recording) {
    var voiceBtn = document.getElementById('voice-btn');
    if (voiceBtn) voiceBtn.classList.toggle('is-recording', !!recording);
  }

  // ── STT ───────────────────────────────────────────────

  // The upload's file extension, from the recording's MIME type. STT
  // providers (Whisper) read the format from the extension, so it must name
  // the real container: Safari's MediaRecorder records audio/mp4, which was
  // sent as voice.webm and could not be decoded.
  function uploadExtFor(mime) {
    var t = String(mime || '').toLowerCase();
    if (t.indexOf('ogg') !== -1) return 'ogg';
    if (t.indexOf('mp4') !== -1) return 'mp4';
    if (t.indexOf('m4a') !== -1) return 'm4a';
    if (t.indexOf('mp3') !== -1 || t.indexOf('mpeg') !== -1) return 'mp3';
    if (t.indexOf('wav') !== -1) return 'wav';
    return 'webm';
  }

  async function sendForTranscription(blob) {
    var provider = getSttProvider();
    var formData = new FormData();
    var ext = uploadExtFor(blob.type);
    formData.append('file', blob, 'voice.' + ext);
    formData.append('provider', provider);
    formData.append('language', 'auto');

    try {
      showToast(_k('voice.ui.transcribing', 'Transcribing...'), 'info', 2000);
      var resp = await fetch('/api/voice/stt', { method: 'POST', body: formData });
      if (!resp.ok) {
        var err = await resp.json().catch(function() { return { detail: 'STT failed' }; });
        showToast(_k('voice.ui.transcription_failed', 'Transcription failed: ') + window.kazmaErrorText(err, resp.statusText), 'error');
        return;
      }
      var data = await resp.json();
      var said = data && data.text ? String(data.text).trim() : '';
      if (!said || data.ignored) {
        showToast(_k('voice.ui.no_speech_detected', 'No speech detected'), 'info', 2000);
        return;
      }
      // Insert transcribed text into the chat input
      var inputEl = document.getElementById('chat-input');
      if (inputEl) {
        var current = inputEl.value.trim();
        inputEl.value = current ? current + ' ' + said : said;
        inputEl.dispatchEvent(new Event('input'));
        inputEl.focus();
      }
      showToast(_k('voice.ui.transcribed', 'Transcribed: "{text}..."', { text: said.substring(0, 60) }), 'success', 3000);
    } catch (err) {
      console.error('[Voice] STT request failed:', err);
      showToast(_k('voice.ui.transcription_request_failed', 'Transcription request failed'), 'error');
    }
  }

  // ── TTS Playback ──────────────────────────────────────

  // Latch survives a page reload (the mid-turn "flicker" refresh resets a
  // plain in-memory flag, which made the yellow "TTS unavailable" toast fire
  // on EVERY response for servers without edge-tts). sessionStorage lasts the
  // tab session; `/voice on` clears it for an explicit retry.
  var _ttsUnavailable = false;
  try { _ttsUnavailable = sessionStorage.getItem('kazma_tts_unavailable') === '1'; } catch (e) {}

  // The currently playing reply, so it can be STOPPED.
  //
  // This used to be a bare `new Audio(url)` with no reference kept, so once
  // a clip started nothing could interrupt it: not the stop button (there
  // wasn't one), not disabling TTS in settings, not killing the server —
  // the blob is already in the page. On 2026-09-17 that meant several
  // minutes of unstoppable speech and the only remedy was closing the tab.
  var _currentAudio = null;
  var _currentUrl = null;
  var _currentOwner = null;      // opaque id of whatever asked for this clip
  var _speakListeners = [];
  // Generation token. Synthesis takes SECONDS for a long reply, so a second
  // click lands while the first request is still in flight. Without this,
  // both responses arrived, each assigned `_currentAudio`, and the first
  // clip kept playing with nothing pointing at it — audible, duplicated and
  // impossible to stop. Every request captures the generation it started in
  // and discards itself if that is no longer current.
  var _speakGen = 0;
  var _pendingController = null; // aborts the in-flight fetch
  var _pendingOwner = null;

  function _notifySpeakChange() {
    // Report the BUSY owner, not just the speaking one: a click during
    // synthesis must already show a stop affordance, or the person clicks
    // again and gets a second clip.
    var owner = busyOwner();
    for (var i = 0; i < _speakListeners.length; i++) {
      try { _speakListeners[i](owner); } catch (e) { /* a bad listener must not break audio */ }
    }
  }

  /** Subscribe to start/stop. Called with the speaking owner id, or null. */
  function onSpeakStateChange(cb) {
    if (typeof cb === 'function') _speakListeners.push(cb);
  }

  function stopTTS() {
    // Invalidate anything in flight FIRST, so a response that arrives after
    // this call cannot install itself as the current clip.
    _speakGen++;
    if (_pendingController) {
      try { _pendingController.abort(); } catch (e) { /* already settled */ }
      _pendingController = null;
    }
    _pendingOwner = null;
    if (_currentAudio) {
      try { _currentAudio.pause(); _currentAudio.currentTime = 0; } catch (e) { /* already gone */ }
      _currentAudio = null;
    }
    if (_currentUrl) {
      try { URL.revokeObjectURL(_currentUrl); } catch (e) { /* already revoked */ }
      _currentUrl = null;
    }
    _currentOwner = null;
    _notifySpeakChange();
  }

  function isSpeaking(owner) {
    var live = !!(_currentAudio && !_currentAudio.paused);
    if (owner === undefined) return live;
    return live && _currentOwner === owner;
  }

  /** Speaking OR still synthesizing. What a stop button should react to:
      a person who clicked and heard nothing yet still wants to cancel. */
  function isBusy(owner) {
    var busy = isSpeaking() || !!_pendingController;
    if (owner === undefined) return busy;
    if (isSpeaking()) return _currentOwner === owner;
    return !!_pendingController && _pendingOwner === owner;
  }

  function busyOwner() {
    if (isSpeaking()) return _currentOwner;
    return _pendingController ? _pendingOwner : null;
  }

  function speakingOwner() {
    return isSpeaking() ? _currentOwner : null;
  }

  // Leaving the page must not leave audio running. pagehide covers a full
  // load or a closed tab; a sidebar move is NOT one (modules/nav.js swaps the
  // page and runs this file again in a new closure), and is teardown()'s.
  window.addEventListener('pagehide', function() { stopTTS(); });

  // Leaving Chat by the sidebar (chat.js destroyChatMouth calls this). The
  // next visit runs this file again, so the old closure's microphone,
  // /ws/voice socket and audio were out of reach: Live voice kept streaming,
  // and its transcripts kept starting turns, on every other page (audit
  // 2026-10-26 AUD-011). A recording in progress is discarded, never sent.
  function teardown() {
    try { if (isStreaming || ws) stopStreaming(); } catch (e) { /* page gone */ }
    try {
      if (isRecording && mediaRecorder) {
        mediaRecorder.onstop = function() { cleanup(); };
      }
      stopRecording();
      cleanup();
    } catch (e) { /* page gone */ }
    try { stopTTS(); } catch (e) { /* page gone */ }
  }

  /**
   * A reply read by another provider because the maker of the saved one
   * stopped it (the server's X-Kazma-Voice-Instead: "asked instead"): said
   * once in this browser, in the page's language.
   */
  function _sayVoiceInsteadOnce(header) {
    var parts = String(header || '').split(' ');
    if (parts[0] !== 'openai' || !parts[1]) return;
    var said = 'kazma_voice_instead_said:' + parts[0];
    try {
      if (localStorage.getItem(said)) return;
      localStorage.setItem(said, '1');
    } catch (e) { /* storage blocked: say it each time */ }
    try {
      showToast(_k('voice.ui.openai_voice_stopped',
        'OpenAI stopped its text-to-speech models on 6 January 2027 and offers no replacement Kazma can use, so replies are read with {provider}. Choose a speech provider in Settings → Voice.',
        { provider: parts[1] }), 'info', 10000);
    } catch (e0) { /* toast system absent */ }
  }

  /**
   * Speak `text`. `owner` is an opaque id (a message id) so a caller can ask
   * "is MY message the one playing?" — that is what lets each message show
   * its own stop state instead of a single global toggle.
   */
  async function playTTS(text, provider, owner) {
    // `_ttsUnavailable` is a server 503 latch (no TTS configured).
    // `/voice off` mutes unsolicited playback only. An explicit 🔊 click
    // (owner set) always tries — that is the opt-in, and a leftover
    // kazma.ttsEnabled=false from the old Settings sync must not brick it.
    if (_ttsUnavailable) return;
    if (!owner && !isTtsEnabled()) return;
    provider = provider || getTtsProvider();
    // One voice at a time — a new reply supersedes the previous clip. This
    // also bumps the generation, cancelling any request still in flight.
    stopTTS();
    var gen = _speakGen;
    var controller = null;
    try { controller = new AbortController(); } catch (e) { controller = null; }
    _pendingController = controller;
    _pendingOwner = owner === undefined ? null : owner;
    _notifySpeakChange();   // let the UI show it is working on it

    try {
      var formData = new FormData();
      formData.append('text', text);
      formData.append('provider', provider);
      // 'auto' → the server picks a voice matching the text's script, so an
      // English reply is not read in an Arabic voice. A voice pinned in
      // Settings still overrides this.
      formData.append('voice', 'auto');
      formData.append('output_format', 'mp3');

      var resp = await fetch('/api/voice/tts', {
        method: 'POST',
        body: formData,
        signal: controller ? controller.signal : undefined,
      });
      if (gen !== _speakGen) return;   // superseded while synthesizing
      if (!resp.ok) {
        // 503 = TTS not configured/usable on the server (misconfig hint).
        // Latch it off for the session instead of re-probing on every
        // reply; `/voice on` clears the latch for an explicit retry.
        if (resp.status === 503) {
          _ttsUnavailable = true;
          try { sessionStorage.setItem('kazma_tts_unavailable', '1'); } catch (e1) {}
          try {
            showToast(_k('voice.ui.voice_output_unavailable_tts_not', 'Voice output unavailable (TTS not configured) — silenced until /voice on.'), 'info', 4500);
          } catch (e0) { /* toast system absent */ }
        }
        console.warn('[Voice] TTS failed:', resp.status);
        return;
      }
      _sayVoiceInsteadOnce(resp.headers && resp.headers.get ? resp.headers.get('X-Kazma-Voice-Instead') : '');
      var audioBlob = await resp.blob();
      if (gen !== _speakGen) return;   // stopped while the body downloaded
      var url = URL.createObjectURL(audioBlob);
      var audio = new Audio(url);
      _currentAudio = audio;
      _currentUrl = url;
      _currentOwner = owner === undefined ? null : owner;
      audio.onended = function() {
        if (_currentAudio === audio) { _currentAudio = null; _currentOwner = null; }
        if (_currentUrl === url) { _currentUrl = null; }
        try { URL.revokeObjectURL(url); } catch (e) {}
        _notifySpeakChange();
      };
      _notifySpeakChange();
      await audio.play();
      _notifySpeakChange();
    } catch (err) {
      if (err && err.name === 'AbortError') return;  // we cancelled it
      console.warn('[Voice] TTS playback failed:', err);
      if (gen === _speakGen) stopTTS();
    } finally {
      if (gen === _speakGen && _pendingController === controller) {
        _pendingController = null;
        _pendingOwner = null;
        _notifySpeakChange();
      }
    }
  }

  // ── Voice command handling ────────────────────────────

  function handleVoiceCommand(text) {
    var lower = text.trim().toLowerCase();
    if (lower === '/voice on' || lower === '/voice enable') {
        localStorage.setItem(TTS_ENABLED_KEY, 'true');
        _ttsUnavailable = false;  // explicit opt-in — re-probe the server
        try { sessionStorage.removeItem('kazma_tts_unavailable'); } catch (e1) {}
        showToast(_k('voice.ui.voice_replies_enabled', 'Voice replies enabled'), 'success');
      return true;
    }
    if (lower === '/voice off' || lower === '/voice disable') {
      localStorage.setItem(TTS_ENABLED_KEY, 'false');
      showToast(_k('voice.ui.voice_replies_disabled', 'Voice replies disabled'), 'info');
      return true;
    }
    if (lower.startsWith('/voice stt ')) {
      var p = text.trim().substring(11).trim();
      localStorage.setItem(STT_PROVIDER_KEY, p);
      showToast(_k('voice.ui.stt_provider_set_to', 'STT provider set to: ') + p, 'success');
      return true;
    }
    if (lower.startsWith('/voice tts ')) {
      var p2 = text.trim().substring(11).trim();
      localStorage.setItem(TTS_PROVIDER_KEY, p2);
      showToast(_k('voice.ui.tts_provider_set_to', 'TTS provider set to: ') + p2, 'success');
      return true;
    }
    if (lower === '/voice live' || lower === '/voice stream') {
      showToast(_k('voice.ui.starting_live_streaming_mode', 'Starting live streaming mode...'), 'info', 2000);
      startStreaming();
      return true;
    }
    if (lower === '/voice stop' || lower === '/voice exit') {
      stopStreaming();
      showToast(_k('voice.ui.live_mode_stopped', 'Live mode stopped'), 'info');
      return true;
    }
    if (lower === '/voice' || lower === '/voice status') {
      var live = window.KazmaVoice.isStreaming && window.KazmaVoice.isStreaming();
      var status = _k('voice.ui.status_line', 'STT: {stt} | TTS: {tts} | Spoken replies: {replies}', {
        stt: getSttProvider(),
        tts: getTtsProvider(),
        replies: isTtsEnabled() ? _k('voice.ui.replies_on', 'on') : _k('voice.ui.replies_off', 'off'),
      });
      if (live) status += ' | ' + _k('voice.ui.status_live', 'live mode on');
      showToast(status, 'info', 5000);
      return true;
    }
    return false;
  }

  function initVoiceButton() {
    // Sync settings from backend
    syncVoiceSettingsWithBackend();

    // The composer checks both the browser and the person's voice grant.
    // Escape stops speech, the way it cancels everything else on the page.
    document.addEventListener('keydown', function(e) {
      if (e.key === 'Escape' && isSpeaking()) stopTTS();
    });
  }

  // ── Init on DOM ready ─────────────────────────────────

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initVoiceButton);
  } else {
    initVoiceButton();
  }

  // ──────────────────────────────────────────────────────
  // Streaming mode — WebSocket live conversation
  //
  // Turn Delivery V2: the journal is the source of truth for the ASSISTANT
  // turn and the chat UI is its projection. This socket authors the USER
  // row on `transcribed` (like Send does for typed text) and otherwise
  // carries status + audio only — it never paints assistant tokens.
  // ──────────────────────────────────────────────────────

  var ws = null;
  var audioContext = null;
  var mediaStreamSource = null;
  var audioProcessor = null;
  var muteGain = null;
  var micStream = null;
  var isStreaming = false;
  var ttsQueue = [];      // pending sentence clips (each a complete MP3)
  var ttsPlaying = false; // a clip is currently playing
  var ttsPlayer = null;
  var lkRoom = null;
  var bargeFrames = 0;

  async function startStreaming() {
    if (ws || isStreaming) return;
    // A new chat whose memory choice is not saved yet holds its first turn
    // (chat.js says why): a live conversation would start it.
    if (window.KazmaChat && typeof window.KazmaChat.holdsFirstTurn === 'function'
        && window.KazmaChat.holdsFirstTurn()) return;
    try {
      // Open WebSocket
      var proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      // WebSocket — browser sends cookies automatically, so the
      // kazma-session cookie (set at login) will be used by the server
      // to authenticate the connection.
      var socket = new WebSocket(proto + '//' + window.location.host + '/ws/voice');
      ws = socket;

      ws.onopen = function() {
        if (ws !== socket) return;
        var sessionId = window.KazmaChat ? window.KazmaChat.getOrCreateSessionId() : '';
        var startMsg = {
          type: 'start',
          session_id: sessionId,
          stt_provider: getSttProvider(),
          tts_provider: getTtsProvider(),
          sample_rate: 16000
        };
        ws.send(JSON.stringify(startMsg));
        _captureAudioForStreaming(socket);
        _maybeJoinLiveKit(sessionId, socket);
        isStreaming = true;
        showToast(_k('voice.ui.live_voice_mode_active_speak', 'Live voice mode active — speak; you can interrupt'), 'success', 3000);
        updateStreamingUI(true);
      };

      ws.onmessage = function(ev) {
        if (ws !== socket) return;
        try {
          var msg = JSON.parse(ev.data);
          _handleStreamMessage(msg);
        } catch (err) {
          console.error('[Voice] WS message parse error', err);
        }
      };

      ws.onerror = function() {
        if (ws !== socket) return;
        console.error('[Voice] WebSocket error');
        showToast(_k('voice.ui.voice_connection_error', 'Voice connection error'), 'error');
      };

      ws.onclose = function() {
        if (ws !== socket) return;
        ws = null;
        _cleanupStreaming();
        isStreaming = false;
        updateStreamingUI(false);
      };

    } catch (err) {
      console.error('[Voice] Failed to start streaming:', err);
      showToast(_k('voice.ui.cannot_access_microphone_for_streaming', 'Cannot access microphone for streaming'), 'error');
    }
  }

  function stopStreaming() {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'stop' }));
    }
    _cleanupStreaming();
    if (ws) {
      try { ws.close(); } catch (e) {}
      ws = null;
    }
    isStreaming = false;
    updateStreamingUI(false);
  }

  function _downsampleTo16k(float32, inRate) {
    // Chrome/Windows often ignores {sampleRate: 16000} and gives 44100/48000.
    // Sending that PCM labeled as 16 kHz made Whisper fail or hallucinate.
    var outRate = 16000;
    if (!inRate || Math.abs(inRate - outRate) < 50) return float32;
    var ratio = inRate / outRate;
    var outLen = Math.floor(float32.length / ratio);
    if (outLen < 1) return new Float32Array(0);
    var out = new Float32Array(outLen);
    for (var i = 0; i < outLen; i++) {
      var src = i * ratio;
      var i0 = Math.floor(src);
      var i1 = Math.min(i0 + 1, float32.length - 1);
      var f = src - i0;
      out[i] = float32[i0] * (1 - f) + float32[i1] * f;
    }
    return out;
  }

  async function _captureAudioForStreaming(socket) {
    try {
      var granted = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          sampleRate: 16000,
          echoCancellation: true,
          noiseSuppression: true,
          // AGC pumps room tone into the VAD as "speech".
          autoGainControl: false
        }
      });

      // Permission can arrive after Stop or a switch to another chat.
      if (socket !== ws) {
        granted.getTracks().forEach(function (track) { track.stop(); });
        return;
      }
      micStream = granted;
      audioContext = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 16000 });
      if (audioContext.state === 'suspended') {
        try { await audioContext.resume(); } catch (eR) { /* autoplay policy */ }
      }
      if (socket !== ws) return;
      mediaStreamSource = audioContext.createMediaStreamSource(micStream);

      // Use ScriptProcessorNode for simplicity (AudioWorklet is more modern
      // but requires a separate module file). 4096 sample buffer.
      audioProcessor = audioContext.createScriptProcessor(4096, 1, 1);
      audioProcessor.onaudioprocess = function(e) {
        if (socket !== ws || ws.readyState !== WebSocket.OPEN) return;
        var native = e.inputBuffer.getChannelData(0);
        var input = _downsampleTo16k(native, audioContext.sampleRate);

        if (ttsPlayer && !ttsPlayer.paused) {
          var sum = 0;
          for (var bi = 0; bi < input.length; bi++) sum += input[bi] * input[bi];
          var rms = Math.sqrt(sum / Math.max(1, input.length));
          if (rms > 0.045) bargeFrames += 1;
          else bargeFrames = 0;
          if (bargeFrames >= 3) {
            bargeFrames = 0;
            _bargeIn();
          }
        } else {
          bargeFrames = 0;
        }

        // Convert float32 [-1,1] to 16-bit PCM
        var pcm = new Int16Array(input.length);
        for (var i = 0; i < input.length; i++) {
          var s = Math.max(-1, Math.min(1, input[i]));
          pcm[i] = s < 0 ? s * 0x8000 : s * 0x7FFF;
        }

        // Base64 encode and send
        var bytes = new Uint8Array(pcm.buffer);
        var b64 = _bytesToBase64(bytes);
        ws.send(JSON.stringify({ type: 'audio', data: b64 }));
      };

      mediaStreamSource.connect(audioProcessor);
      // Must be in the graph to fire, but must NOT play the mic (that
      // was feeding the VAD its own output as "speech").
      muteGain = audioContext.createGain();
      muteGain.gain.value = 0;
      audioProcessor.connect(muteGain);
      muteGain.connect(audioContext.destination);

    } catch (err) {
      if (socket !== ws) return;
      console.error('[Voice] Audio capture error:', err);
      showToast(_k('voice.ui.microphone_capture_failed', 'Microphone capture failed'), 'error');
      stopStreaming();
    }
  }

  function _handleStreamMessage(msg) {
    var type = msg.type;
    if (type === 'ready') { /* connection accepted */ }
    else if (type === 'listening') showToast(_k('voice.ui.listening', 'Listening...'), 'info', 1000);
    else if (type === 'transcribing') showToast(_k('voice.ui.transcribing', 'Transcribing...'), 'info', 1000);
    else if (type === 'transcribed') {
      // This socket authors the USER row (like Send); the journal authors
      // the assistant. Without the user row, the next turn's tokens latch
      // onto the previous assistant bubble.
      var said = String(msg.text || '').trim();
      if (said && window.KazmaChat && typeof window.KazmaChat.beginVoiceTurn === 'function') {
        window.KazmaChat.beginVoiceTurn(said);
      }
    }
    else if (type === 'tool_call') {
      showToast(_k('voice.ui.tool', 'Tool: ') + msg.name, 'info', 2000);
    }
    else if (type === 'tool_result') {
      /* tool completed */
    }
    else if (type === 'hitl_paused') {
      showToast(_k('voice.ui.approval_needed_answer_the_card', 'Approval needed — answer the card in chat to continue'), 'info', 5000);
    }
    else if (type === 'tts_chunk') {
      // One COMPLETE sentence clip (valid MP3) — play as it arrives.
      _enqueueTtsClip(_base64ToBytes(msg.data));
    }
    else if (type === 'tts_done') {
      /* queue drains itself clip by clip */
    }
    else if (type === 'interrupted') {
      _clearTts();
    }
    else if (type === 'done') {
      /* turn finished server-side; the journal projection closes the bubble */
    }
    else if (type === 'error') {
      showToast(_k('voice.ui.voice_error', 'Voice error: ') + (msg.content || ''), 'error');
    }
    else if (type === 'config_updated') {
      showToast(_k('voice.ui.voice_config_updated', 'Voice config updated'), 'info', 1500);
    }
  }

  function _enqueueTtsClip(bytes) {
    if (!bytes || !bytes.length) return;
    ttsQueue.push(bytes);
    _drainTtsQueue();
  }

  function _drainTtsQueue() {
    if (ttsPlaying || !ttsQueue.length) return;
    var bytes = ttsQueue.shift();
    var blob = new Blob([bytes], { type: 'audio/mpeg' });
    var url = URL.createObjectURL(blob);
    var audio = new Audio(url);
    ttsPlayer = audio;
    ttsPlaying = true;
    audio.onended = function() {
      URL.revokeObjectURL(url);
      ttsPlaying = false;
      if (ttsPlayer === audio) ttsPlayer = null;
      _drainTtsQueue();
    };
    audio.play().catch(function() {
      ttsPlaying = false;
      if (ttsPlayer === audio) ttsPlayer = null;
    });
    _publishTtsToLiveKit(blob);
  }

  function _clearTts() {
    ttsQueue = [];
    ttsPlaying = false;
    if (ttsPlayer) { try { ttsPlayer.pause(); } catch (e) {} ttsPlayer = null; }
  }

  async function _publishTtsToLiveKit(blob) {
    if (!lkRoom || !blob) return;
    try {
      var LK = window.LivekitClient || window.livekit;
      if (!LK) return;
      var ctx = new (window.AudioContext || window.webkitAudioContext)();
      var buf = await blob.arrayBuffer();
      var audioBuf = await ctx.decodeAudioData(buf.slice(0));
      var dest = ctx.createMediaStreamDestination();
      var src = ctx.createBufferSource();
      src.buffer = audioBuf;
      src.connect(dest);
      src.start();
      var mediaTrack = dest.stream.getAudioTracks()[0];
      if (!mediaTrack) { ctx.close(); return; }
      var track = new LK.LocalAudioTrack(mediaTrack);
      await lkRoom.localParticipant.publishTrack(track);
      src.onended = function() {
        try { lkRoom.localParticipant.unpublishTrack(track); } catch (e) {}
        try { ctx.close(); } catch (e) {}
      };
    } catch (err) {
      console.warn('[Voice] TTS room publish skip:', err);
    }
  }

  function _bargeIn() {
    _clearTts();
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: 'interrupt' }));
    }
  }

  // The LiveKit browser client ships with Kazma, pinned (scripts/vendor_livekit.py,
  // static/vendor/livekit/vendored.json). It was loaded from a CDN, unpinned,
  // which also kept the pages from sending a script-src policy (2026-11-11).
  var LIVEKIT_CLIENT_SRC = '/static/vendor/livekit/livekit-client.umd.js?v=2.23.0';

  function _loadLiveKit() {
    return new Promise(function(resolve, reject) {
      if (window.LivekitClient) { resolve(window.LivekitClient); return; }
      var s = document.createElement('script');
      s.src = LIVEKIT_CLIENT_SRC;
      s.onload = function() { resolve(window.LivekitClient || window.livekit); };
      s.onerror = function() { reject(new Error('livekit-client failed to load')); };
      document.head.appendChild(s);
    });
  }

  async function _maybeJoinLiveKit(sessionId, socket) {
    try {
      var st = await fetch('/api/voice/livekit/status');
      if (!st.ok) return;
      var info = await st.json();
      if (socket !== ws || !info || !info.enabled) return;
      var tokResp = await fetch('/api/voice/livekit/token', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sessionId || 'web', identity: 'web-user' })
      });
      if (!tokResp.ok) return;
      var data = await tokResp.json();
      var LK = await _loadLiveKit();
      if (socket !== ws || !LK || !LK.Room) return;
      var room = new LK.Room();
      lkRoom = room;
      await room.connect(data.url, data.token);
      if (socket !== ws) return room.disconnect();
      await room.localParticipant.setMicrophoneEnabled(true);
      if (socket !== ws) return room.disconnect();
      showToast(_k('voice.ui.duplex_livekit_webrtc_brain_is', 'Duplex: LiveKit WebRTC (brain is still Kazma)'), 'success', 2500);
    } catch (err) {
      console.warn('[Voice] LiveKit optional skip:', err);
    }
  }

  function _cleanupStreaming() {
    if (audioProcessor) { try { audioProcessor.disconnect(); } catch (e) {} audioProcessor = null; }
    if (muteGain) { try { muteGain.disconnect(); } catch (e) {} muteGain = null; }
    if (mediaStreamSource) { try { mediaStreamSource.disconnect(); } catch (e) {} mediaStreamSource = null; }
    if (audioContext) { try { audioContext.close(); } catch (e) {} audioContext = null; }
    if (micStream) { micStream.getTracks().forEach(function(t) { t.stop(); }); micStream = null; }
    if (ttsPlayer) { try { ttsPlayer.pause(); } catch (e) {} ttsPlayer = null; }
    if (lkRoom) {
      try { lkRoom.disconnect(); } catch (e) {}
      lkRoom = null;
    }
    ttsQueue = [];
    ttsPlaying = false;
    bargeFrames = 0;
  }

  function updateStreamingUI(streaming) {
    var voiceBtn = document.getElementById('voice-btn');
    var liveBtn = document.getElementById('voice-live-btn');
    if (voiceBtn) voiceBtn.classList.toggle('is-live-disabled', !!streaming);
    if (liveBtn) {
      liveBtn.classList.toggle('is-live', !!streaming);
      // The resting title is the template's own (chat.live_voice_hint).
      liveBtn.title = streaming
        ? _k('voice.ui.live_stop_title', 'Stop live voice')
        : _k('chat.live_voice_hint', 'Live duplex voice (interrupt anytime)');
    }
  }

  // Base64 encoder for bytes
  function _bytesToBase64(bytes) {
    var binary = '';
    for (var i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
    return btoa(binary);
  }

  function _base64ToBytes(b64) {
    var binary = atob(b64);
    var bytes = new Uint8Array(binary.length);
    for (var i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return bytes;
  }

  function toggleLiveVoice() {
    if (ws || isStreaming) {
      stopStreaming();
      showToast(_k('voice.ui.live_voice_mode_stopped', 'Live voice mode stopped'), 'info');
    } else {
      startStreaming();
    }
  }

  // ── Public API ────────────────────────────────────────

  window.KazmaVoice = {
    startRecording: startRecording,
    stopRecording: stopRecording,
    playTTS: playTTS,
    stopTTS: stopTTS,
    isSpeaking: isSpeaking,
    speakingOwner: speakingOwner,
    isBusy: isBusy,
    busyOwner: busyOwner,
    onSpeakStateChange: onSpeakStateChange,
    handleVoiceCommand: handleVoiceCommand,
    getSttProvider: getSttProvider,
    getTtsProvider: getTtsProvider,
    isTtsEnabled: isTtsEnabled,
    startStreaming: startStreaming,
    stopStreaming: stopStreaming,
    toggleLiveVoice: toggleLiveVoice,
    isStreaming: function() { return isStreaming; },
    uploadExtFor: uploadExtFor,
    teardown: teardown
  };

})();
