/**
 * Each Workspace card says one thing about its folder.
 *
 * The Git card showed a green "Clean" beside "Not a Git repository". The
 * GitHub card showed "Connected with a saved token" over "GitHub Integration
 * Offline": the account was connected, and the folder had no repository. A
 * folder that is no repository has no Clean badge, the GitHub card names the
 * folder's state as the folder's, and a status that could not be read is said
 * as that, never as "not a repository".
 *
 * Runs workspaceApp() of templates/workspace.html, and evaluates the cards'
 * own conditions on it.
 * Run: node tests/js/test_workspace_one_state.js
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const ui = path.join(__dirname, "..", "..", "kazma-ui", "kazma_ui");
const html = fs.readFileSync(path.join(ui, "templates", "workspace.html"), "utf8").replace(/\r\n/g, "\n");
const gitCard = html.slice(html.indexOf("<!-- Git Status -->"), html.indexOf("<!-- GitHub Integration -->"));
const githubCard = html.slice(html.indexOf("<!-- GitHub Integration -->"), html.indexOf("<!-- File Browser -->"));

let fail = 0;
function ok(name, cond, detail) {
  if (cond) { console.log("OK " + name); return; }
  fail += 1;
  console.log("FAIL " + name + "  " + JSON.stringify(detail === undefined ? "" : detail));
}

/** The page's component after its reads answered *routes* ("down": no answer). */
async function page(routes) {
  const script = html.slice(html.indexOf("<script>\nfunction workspaceApp()") + "<script>".length);
  const sb = { console, setTimeout, clearTimeout, setInterval, clearInterval, URL, URLSearchParams };
  sb.window = sb;
  sb.t = (key) => key;
  sb.tOr = (key) => key;
  sb.fetch = async (url) => {
    const body = routes[String(url)];
    if (body === "down") throw new Error("offline");
    return { ok: body !== 500, status: body === 500 ? 500 : 200, json: async () => body || {} };
  };
  sb.KazmaStream = { toast() {} };
  sb.document = { getElementById: () => null, querySelector: () => null, querySelectorAll: () => [] };
  sb.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
  vm.runInNewContext(script.slice(0, script.indexOf("</script>")), sb, { filename: "workspace.html" });
  const app = sb.workspaceApp();
  await app.loadGitStatus();
  await app.loadOAuthStatus();
  await app.loadGitHubStatus();
  app.loading = false;
  return app;
}

/** The words of *card* a reader sees: each catalog key whose own element, and
 *  every element around it, is shown. */
function shown(card, app) {
  const holds = (expr) => {
    // eslint-disable-next-line no-new-func
    try { return !!new Function("s", "t", "with (s) { return (" + expr + "); }")(app, (k) => k); } catch (e) { return false; }
  };
  const out = [];
  const stack = [];
  const tags = /<!--[^]*?-->|<(\/?)([a-z0-9-]+)((?:"[^"]*"|'[^']*'|[^>"'])*)>|\{\{ t\('([^']+)'\) \}\}/gi;
  const VOID = new Set(["input", "br", "img", "path", "line", "polyline", "circle", "rect"]);
  for (const m of card.matchAll(tags)) {
    const visible = () => stack.every((s) => s.on);
    if (m[4]) { if (visible()) out.push(m[4]); continue; }
    if (!m[2]) continue;
    const tag = m[2].toLowerCase();
    if (m[1]) { while (stack.length && stack.pop().tag !== tag); continue; }
    if (VOID.has(tag) || /\/\s*$/.test(m[3])) continue;
    const when = m[3].match(/x-(?:show|if)="([^"]*)"/);
    const loop = /x-for=/.test(m[3]);
    const on = !loop && (!when || holds(when[1]));
    stack.push({ tag, on });
    const text = m[3].match(/x-text="([^"]*)"/);
    if (text && visible()) {
      // eslint-disable-next-line no-new-func
      try { out.push(String(new Function("s", "t", "with (s) { return (" + text[1] + "); }")(app, (k) => k))); } catch (e) { /* a row's own */ }
    }
  }
  return out.join(" | ");
}

const SAVED = { configured: false, connected: false, has_token: true, source: "pat" };
const NOTHING = { configured: false, connected: false, has_token: false, source: "" };
const REPO = { is_github: true, owner: "o", repo: "r", has_token: true, token_valid: true };
const CLEAN = { is_git: true, branch: "main", dirty: false, staged: [], modified: [], untracked: [] };

(async () => {
  {
    const app = await page({ "/api/git/status": { is_git: false }, "/api/github/oauth/status": SAVED,
      "/api/github/status": { is_github: false, code: "not_git_repo", error: "Workspace is not a Git repository." } });
    const git = shown(gitCard, app);
    ok("a folder that is no repository says so", git.includes("workspace.not_repo"), git);
    ok("and is not called clean", !/workspace\.(clean|dirty)/.test(git), git);
    const github = shown(githubCard, app);
    ok("the account is connected", github.includes("workspace.gh_connected"), github);
    ok("and the folder is named as no GitHub repository", github.includes("workspace.gh_no_repo"), github);
    ok("never as a connection that is off", !/offline/i.test(github), github);
    ok("a connected account is not asked to connect", !github.includes("workspace.configure_pat"), github);
  }
  {
    const app = await page({ "/api/git/status": CLEAN, "/api/github/oauth/status": SAVED, "/api/github/status": REPO });
    const git = shown(gitCard, app);
    ok("a clean repository is called clean", git.includes("workspace.clean") && !git.includes("workspace.not_repo"), git);
    const github = shown(githubCard, app);
    ok("a GitHub repository is connected", github.includes("workspace.gh_connected")
      && !github.includes("workspace.gh_no_repo"), github);
  }
  {
    const app = await page({ "/api/git/status": 500, "/api/github/oauth/status": NOTHING, "/api/github/status": "down" });
    const git = shown(gitCard, app);
    ok("a Git status that failed is said", git.includes("workspace.git_status_failed"), git);
    ok("and not as 'not a repository'", !git.includes("workspace.not_repo") && !git.includes("workspace.clean"), git);
    const github = shown(githubCard, app);
    ok("a GitHub status that failed is said", github.includes("workspace.gh_status_unread")
      && !github.includes("workspace.gh_no_repo |"), github);
    ok("with nothing connected it offers to connect", github.includes("workspace.configure_pat")
      && !github.includes("workspace.gh_connected"), github);
  }
  process.exit(fail ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
