/* The memory model picker (templates/components/memory_model.html):
 * Standard or Light (kazma_core.memory.embedding_profiles), on Settings ->
 * Memory -> Model size and in the /setup guide. It reads GET
 * /api/settings/embedder (each size with its measured cost, which one runs,
 * which one is saved, what a switch redoes, this PC's suggestion) and saves
 * the picked size with PUT {profile}: the ordinary embedding.* setting, after
 * a confirmation that says what the switch does. Nothing switches by itself.
 * A save tells the page (kazma-memory-model-changed); the page's own
 * embedder form tells this one (kazma-embedder-saved). */
(function () {
  'use strict';

  // The catalog's text in the page's language, else the English given;
  // {name} placeholders filled from vars.
  function say(key, en, vars) {
    if (typeof window.kazmaT === 'function') return window.kazmaT(key, en, vars);
    let s = en;
    if (vars) Object.keys(vars).forEach(function (v) { s = s.split('{' + v + '}').join(String(vars[v])); });
    return s;
  }

  function toast(text, tone) {
    if (typeof window.showToast === 'function') window.showToast(text, tone);
  }

  /** A size in gigabytes, with its unit, in the page's language
   *  (settings.embedder_gb): one decimal from 1 GB, two below (0.22). */
  function gb(n) {
    const value = Number(n) || 0;
    const fmt = window.KazmaFormat;
    const size = fmt ? fmt.number(value, { maximumFractionDigits: value >= 1 ? 1 : 2 }) : String(value);
    return say('settings.embedder_gb', '{size} GB', { size: size });
  }

  function count(n) {
    const fmt = window.KazmaFormat;
    return fmt ? fmt.number(Number(n) || 0) : String(Number(n) || 0);
  }

  /** A duration in the page's language (the browser's own unit words). */
  function duration(seconds) {
    const s = Math.max(1, Math.round(Number(seconds) || 0));
    const minutes = Math.round(s / 60);
    const options = minutes >= 1
      ? { style: 'unit', unit: 'minute', unitDisplay: 'long' }
      : { style: 'unit', unit: 'second', unitDisplay: 'long' };
    const value = minutes >= 1 ? minutes : s;
    const fmt = window.KazmaFormat;
    if (fmt) return fmt.number(value, options);
    return new Intl.NumberFormat(document.documentElement.lang || undefined, options).format(value);
  }

  window.memoryModelPicker = function memoryModelPicker() {
    return {
      profiles: [],
      suggestion: null,
      pgvectorTable: '',
      // True when nothing chose a model yet (no setting saved, no memory
      // embedded): the guide then picks the suggestion for the person.
      firstChoice: false,
      // True when the route could not read whether a model was chosen before.
      beforeUnread: false,
      choice: '',
      saving: false,
      loaded: false,
      failed: false,
      // 'setup' in the guide: the paragraph shows, and the button keeps.
      mode: 'settings',

      // Read once from the component's own element (Alpine runs init() there).
      init() {
        this.mode = (this.$el && this.$el.getAttribute('data-mode') === 'setup') ? 'setup' : 'settings';
        this.load();
      },

      async load() {
        try {
          const resp = await fetch('/api/settings/embedder');
          if (!resp.ok) { this.failed = true; return; }
          const data = await resp.json();
          this.profiles = Array.isArray(data.profiles) ? data.profiles : [];
          this.suggestion = data.suggestion || null;
          this.pgvectorTable = data.pgvector_table || '';
          // Setup's own answer (embedding_profiles.chosen_before): a saved
          // model or remote provider, a KAZMA_EMBED_* variable that changes
          // what runs, kazma.yaml's block, or memories kept.
          this.firstChoice = data.chosen_before === null;
          // The answer could not be read: no suggestion is picked, and the
          // guide says so (setup.memory_model_unread) instead of going quiet.
          this.beforeUnread = !!(data.chosen_before && data.chosen_before.why === 'unread');
          // The size saved (waiting for a restart) or in use stays picked; a
          // model of the operator's own picks neither. In the guide, before
          // anything was chosen, the suggestion is picked (not saved).
          this.choice = this.savedProfile() || this.currentProfile();
          if (this.mode === 'setup' && this.firstChoice && this.suggestion && this.suggestion.profile) {
            this.choice = this.suggestion.profile;
          }
          this.failed = false;
          this.loaded = true;
        } catch (_e) {
          this.failed = true;
        }
      },

      /** The profile this server runs ('standard' / 'light'), '' for a model of the operator's own. */
      currentProfile() {
        const cur = this.profiles.find(function (p) { return p.current; });
        return cur ? cur.name : '';
      },

      /** The profile saved and waiting for the restart, '' when none waits. */
      savedProfile() {
        const saved = this.profiles.find(function (p) { return p.saved; });
        return saved ? saved.name : '';
      },

      /** The size the next start runs: the one saved, else the one running. */
      nextProfile() {
        return this.savedProfile() || this.currentProfile();
      },

      /** Whether the button has something to do: a size other than the next one, or a first choice. */
      canKeep() {
        if (this.saving || !this.choice) return false;
        return this.choice !== this.nextProfile() || (this.mode === 'setup' && this.firstChoice);
      },

      /** A profile's name in the page's language; *p* is a profile or its name. */
      profileName(p) {
        const name = (p && typeof p === 'object') ? p.name : p;
        return name === 'light'
          ? say('settings.embedder_profile_light', 'Light (for smaller PCs)')
          : say('settings.embedder_profile_standard', 'Standard (best quality)');
      },

      /** "About 2.4 GB of memory, 4.6 GB to download": measured, not a card's figure. */
      profileCost(p) {
        return say('settings.embedder_profile_cost', 'About {ram} of memory, {disk} to download.',
          { ram: gb(p.ram_gb), disk: gb(p.disk_gb) });
      },

      profileWhat(p) {
        return p.name === 'light'
          ? say('settings.embedder_profile_light_what', 'For a PC with little memory. It finds somewhat fewer memories than Standard, most of all in Arabic, and shows more unrelated ones beside them.')
          : say('settings.embedder_profile_standard_what', 'The model Kazma has used so far: the best at finding memories, in English and in Arabic.');
      },

      /** This PC's suggestion, and why, in the page's language (embedding_profiles.SUGGESTIONS). */
      suggestionText() {
        const s = this.suggestion;
        if (!s) return '';
        const vars = { name: this.profileName(s.profile), ram: gb(s.ram_gb), need: gb(s.standard_ram_gb),
                       cores: count(s.cpu_count) };
        if (s.reason === 'low_ram') {
          return say('settings.embedder_suggest_low_ram', 'Suggested for this PC: {name}. It has {ram} of memory, and the standard model needs about {need} of it.', vars);
        }
        if (s.reason === 'no_gpu_few_cores') {
          return say('settings.embedder_suggest_no_gpu_few_cores', 'Suggested for this PC: {name}. It has no graphics card the model can use, and its processor core count is {cores}, so the standard model would be slow here.', vars);
        }
        if (s.reason === 'enough') {
          return say('settings.embedder_suggest_enough', 'Suggested for this PC: {name}. It has {ram} of memory, enough for the standard model.', vars);
        }
        return say('settings.embedder_suggest_unknown', "This PC's memory could not be read, so nothing is suggested: Standard is the default.", vars);
      },

      /** The paragraph every setup path says (embedding_profiles.EXPLANATION), with the figures and the suggestion. */
      explanation() {
        const std = this.profiles.find(function (p) { return p.name === 'standard'; }) || {};
        const light = this.profiles.find(function (p) { return p.name === 'light'; }) || {};
        return say('setup.memory_model_explanation', 'Memory model: Kazma remembers your conversations and finds what they are about with a model that runs on this computer. Standard ({standard_label}) finds the most, in English and in Arabic; it needs about {standard_ram} of RAM and a {standard_disk} download. Light ({light_label}) needs about {light_ram} of RAM and a {light_disk} download, but it finds somewhat fewer memories, most of all in Arabic, and shows more unrelated ones beside them. You can change it later in Settings → Memory → Model size; the memories kept by then are redone with the new model. {suggestion}', {
          standard_label: std.label || '', standard_ram: gb(std.ram_gb), standard_disk: gb(std.disk_gb),
          light_label: light.label || '', light_ram: gb(light.ram_gb), light_disk: gb(light.disk_gb),
          suggestion: this.suggestionText(),
        });
      },

      /** What switching to the picked size does, said before it: one line a consequence. */
      switchWarning() {
        const self = this;
        const p = this.profiles.find(function (x) { return x.name === self.choice; });
        if (!p) return [];
        const lines = [];
        if (p.rebuild_rows === 0) {
          lines.push(say('settings.embedder_switch_nothing_stored', 'No memory is stored with another model, so nothing needs re-embedding. The new model is used after a restart.'));
        } else if (p.rebuild_rows == null) {
          lines.push(say('settings.embedder_switch_rows_unknown', 'Switching re-embeds every stored memory with the new model; how many could not be counted. Until a memory is re-embedded, Kazma finds it by its words only.'));
        } else {
          lines.push(say('settings.embedder_switch_warning',
            'Switching re-embeds every stored memory with the new model ({rows}): about {time} on a fast desktop, longer on a slower PC. Until a memory is re-embedded, Kazma finds it by its words only.',
            { rows: window.kazmaCount('settings.embedder_rows_here', p.rebuild_rows, { n: count(p.rebuild_rows) }),
              time: duration(p.rebuild_s) }));
        }
        lines.push(say('settings.embedder_switch_restart',
          'The switch applies after a restart; then press Rebuild embeddings, or maintenance moves the memories over a few at a time. A rebuild before the restart is refused: it would re-embed with the old model.'));
        if (p.downloaded === false) {
          lines.push(say('settings.embedder_switch_download',
            'The new model is not on this PC yet: the first start after the switch downloads it ({disk}), and meaning search waits until it has.',
            { disk: gb(p.disk_gb) }));
        }
        // The Knowledge Library's documents are not memories: said whatever
        // the count of memories is.
        lines.push(say('settings.embedder_switch_knowledge',
          "The Knowledge Library starts its documents over in the new model's space: its meaning search is off until it has re-embedded them, which it does on its own."));
        if (this.pgvectorTable) {
          lines.push(say('settings.embedder_switch_pgvector',
            "Memory's vectors in Postgres (the pgvector table {table}) keep the old size, so remote vector search stops (dimension mismatch) until Settings → Memory names a new table and the memories are rebuilt.",
            { table: this.pgvectorTable }));
        }
        return lines;
      },

      /** Save the picked size: its model and size, the same embedding.* keys, after a confirmation. */
      async keep() {
        const name = this.choice;
        if (!this.canKeep()) return;
        // Keeping the model that runs switches nothing (a first choice in the
        // guide): no switch to warn about. Any other size says what it does first.
        if (name !== this.nextProfile()) {
          const ok = await window.kazmaConfirm({
            title: say('settings.embedder_switch_title', 'Switch to {name}?', { name: this.profileName(name) }),
            message: this.switchWarning().join(' '),
            confirmText: say('settings.embedder_switch_confirm', 'Switch'),
            danger: !(this.mode === 'setup' && this.firstChoice),
          });
          if (!ok) return;
        }
        this.saving = true;
        try {
          const resp = await fetch('/api/settings/embedder', {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'XMLHttpRequest' },
            body: JSON.stringify({ profile: name }),
          });
          let data = {};
          try { data = await resp.json(); } catch (_e) { data = {}; }
          if (!resp.ok || data.status === 'error' || data.ok === false) {
            toast(data.error || say('settings.agentjs.save_failed_2', 'Save failed'), 'error');
          } else {
            toast(this.mode === 'setup'
              ? say('setup.memory_model_kept', 'Kept: Kazma uses it from its next start.')
              : say('settings.embedder_switch_saved', 'Saved. Restart the server to use the new model, then press Rebuild embeddings to re-embed the memories.'),
            'success');
            window.dispatchEvent(new CustomEvent('kazma-memory-model-changed', { detail: { profile: name } }));
            await this.load();
          }
        } catch (e) {
          toast(say('settings.agentjs.save_failed', 'Save failed: ') + e.message, 'error');
        }
        this.saving = false;
      },
    };
  };
})();
