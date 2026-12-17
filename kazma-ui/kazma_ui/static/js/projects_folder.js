/* The projects folder card (templates/components/projects_folder.html):
 * where Kazma creates and clones projects, the projects in it, Change, and
 * the one-click move while the workspace is inside Kazma's own install
 * (kazma_core.workspace.projects_folder). The server says a refusal as a
 * code; the words come from the catalog (workspace.home.problem.<code>) in
 * the page's language. A change tells the page (kazma-workspace-changed). */
(function () {
  'use strict';

  const PROBLEMS = ['empty', 'relative', 'remote', 'drive_root', 'not_folder',
                    'inside_install', 'holds_install', 'holds_data', 'inside_data', 'own_space',
                    'no_space_folder', 'space_folder_refused'];

  function say(key, vars) {
    return (typeof window.t === 'function') ? window.t(key, vars) : key;
  }

  function toast(text, tone) {
    if (window.KazmaStream && typeof window.KazmaStream.toast === 'function') {
      window.KazmaStream.toast(text, tone, tone === 'error' ? 4000 : 2500);
    }
  }

  async function postJson(url, body) {
    const resp = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    let data = {};
    try { data = await resp.json(); } catch (_e) { data = {}; }
    return { ok: resp.ok, status: resp.status, data };
  }

  function changed() {
    window.dispatchEvent(new CustomEvent('kazma-workspace-changed'));
  }

  window.projectsFolderCard = function projectsFolderCard() {
    return {
      info: { folder: '', default: '', repos: [], elsewhere: [], problem: null, inside_install: null },
      failed: false,
      // True once the folder was read: the empty list shows only then.
      loaded: false,
      development: false,
      busy: false,
      editing: false,
      draft: '',
      refusal: '',

      problemText(code) {
        if (!code) return '';
        return PROBLEMS.includes(code) ? say('workspace.home.problem.' + code) : String(code);
      },

      // Read once from the card's own element (Alpine runs init() there
      // first): later calls of load() come from a button, whose $el is not it.
      init() {
        this.development = !!(this.$el && this.$el.getAttribute('data-development') === '1');
      },

      async load() {
        // A space without Development (Spaces S1-20) refuses these routes:
        // the card's data-development says so, and nothing is asked.
        if (!this.development) {
          this.info = Object.assign({}, this.info, { own_space: true });
          return;
        }
        try {
          const resp = await fetch('/api/workspaces/projects-folder');
          if (!resp.ok) { this.failed = true; return; }
          this.info = await resp.json();
          this.failed = false;
          this.loaded = true;
        } catch (_e) {
          this.failed = true;
        }
      },

      startEdit() {
        this.draft = this.info.folder || this.info.default || '';
        this.refusal = '';
        this.editing = true;
      },

      cancelEdit() {
        this.editing = false;
        this.refusal = '';
      },

      useDefault() {
        this.draft = this.info.default || '';
        return this.save();
      },

      async save() {
        const path = (this.draft || '').trim();
        if (!path || this.busy) return;
        this.busy = true;
        this.refusal = '';
        try {
          const { ok, data } = await postJson('/api/workspaces/projects-folder', { path });
          if (ok) {
            this.info = data;
            this.editing = false;
            toast(say('workspace.home.saved', { path: data.folder }), 'success');
            changed();
          } else if (data && data.problem) {
            this.refusal = data.problem;
          } else {
            toast(say('workspace.toast_error', { msg: window.kazmaErrorText(data, '') }), 'error');
          }
        } catch (e) {
          toast(say('workspace.toast_error', { msg: e.message }), 'error');
        } finally {
          this.busy = false;
        }
      },

      async move() {
        if (this.busy) return;
        this.busy = true;
        try {
          const { ok, data } = await postJson('/api/workspaces/projects-folder/move', { path: this.info.folder || '' });
          if (ok) {
            toast(say('workspace.home.moved', { path: data.folder }), 'success');
            if (data.unregistered && data.unregistered.length) {
              const list = data.unregistered.map((w) => w.name + ' (' + w.path + ')').join(', ');
              toast(say('workspace.home.unregistered', { list }), 'info');
            }
            await this.load();
            changed();
          } else if (data && data.problem) {
            toast(this.problemText(data.problem), 'error');
          } else {
            toast(say('workspace.toast_error', { msg: window.kazmaErrorText(data, '') }), 'error');
          }
        } catch (e) {
          toast(say('workspace.toast_error', { msg: e.message }), 'error');
        } finally {
          this.busy = false;
        }
      },

      async open(item) {
        if (this.busy) return;
        this.busy = true;
        try {
          let id = item.workspace_id;
          if (!id) {
            const made = await postJson('/api/workspaces/create', { name: item.name, path: item.path });
            if (!made.ok) {
              toast(say('workspace.toast_error', { msg: window.kazmaErrorText(made.data, '') }), 'error');
              return;
            }
            id = made.data.workspace.id;
          }
          const switched = await postJson('/api/workspaces/switch', { workspace_id: id });
          if (!switched.ok) {
            toast(say('workspace.toast_error', { msg: window.kazmaErrorText(switched.data, '') }), 'error');
            return;
          }
          toast(say('workspace.toast_switched'), 'success');
          await this.load();
          changed();
        } catch (e) {
          toast(say('workspace.toast_error', { msg: e.message }), 'error');
        } finally {
          this.busy = false;
        }
      },
    };
  };
})();
