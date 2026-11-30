/**
 * The Workspace GitHub card says where the token comes from (2026-11-30).
 * Run: node tests/js/test_workspace_github_source.js
 *
 * Disconnect deleted a saved token and the page said disconnected. Ten
 * seconds later the poll answered has_token true, because the token was
 * GITHUB_TOKEN in Kazma's .env, which Disconnect cannot remove. The card
 * showed Connected and a Disconnect button that can never work, and it hid
 * Save a token (those buttons waited for !ghAuthenticated).
 *
 * An environment token now has no Disconnect. The note says to remove it
 * in the .env file and reload. Save a token stays, and says a saved token
 * is used instead. OAuth stays when the OAuth App is configured. A
 * disconnect that leaves a token says what was removed and what remains.
 *
 * workspaceApp() runs from templates/workspace.html in a sandbox. Negative
 * control: the old Disconnect button (x-show="ghAuthenticated") is shown
 * for an environment token, and the old toast is only "disconnected".
 */
"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

const TEMPLATE = path.join(__dirname, "..", "..", "kazma-ui", "kazma_ui", "templates", "workspace.html");
const html = fs.readFileSync(TEMPLATE, "utf8").replace(/\r\n/g, "\n");

let fail = 0;
function ok(name, cond, detail) {
  if (!cond) {
    fail++;
    console.error("FAIL", name, detail === undefined ? "" : JSON.stringify(detail));
  } else {
    console.log("ok  ", name);
  }
}

function pageScript() {
  const start = html.indexOf("<script>\nfunction workspaceApp()");
  if (start < 0) throw new Error("workspaceApp() script not found in workspace.html");
  const end = html.indexOf("</script>", start);
  return html.slice(start + "<script>".length, end);
}

/** The Disconnect button the page shipped: any authenticated token, including the .env one. */
const OLD_DISCONNECT = '<button x-show="ghAuthenticated" class="btn btn-xs btn-secondary ic-row-xs" @click="disconnectGitHub()" x-cloak>';

/** What that button's x-show decided. An environment token is authenticated, so it showed. */
function oldDisconnectShown(app) {
  return !!app.ghAuthenticated;
}

/** The toast the page shipped for every successful Disconnect. */
function oldToast(t) {
  return t("workspace.toast_gh_disconnected");
}

function boot(routes) {
  const toasts = [];
  const sb = { console, setTimeout, clearTimeout, setInterval, clearInterval, URL, URLSearchParams };
  sb.window = sb;
  sb.t = (key) => "[" + key + "]";
  sb.tOr = (key) => sb.t(key);
  sb.fetch = async (url) => {
    const key = String(url);
    const hit = Object.keys(routes).find((part) => key.includes(part));
    return { ok: true, status: 200, json: async () => (hit ? routes[hit] : {}) };
  };
  sb.KazmaStream = { toast(msg) { toasts.push(msg); } };
  sb.kazmaConfirm = async () => true;
  sb.localStorage = { getItem() { return null; }, setItem() {}, removeItem() {} };
  sb.document = { getElementById: () => null, querySelector: () => null, querySelectorAll: () => [] };
  vm.runInNewContext(pageScript(), sb, { filename: "workspace.html" });
  return { app: sb.workspaceApp(), toasts, t: sb.t };
}

function oauth(source, extra) {
  return Object.assign({
    configured: false,
    connected: source === "oauth",
    has_token: source !== "",
    source: source,
  }, extra || {});
}

(async () => {
  ok("the environment note is on the card", html.includes("{{ t('workspace.gh_env_remove') }}"));
  ok("a saved token replaces the .env one", html.includes("{{ t('workspace.gh_env_pat_instead') }}"));
  ok("Save a token stays on the card", html.includes("{{ t('workspace.gh_save_token') }}"));
  ok("the token dialog names the follow scopes", html.includes("{{ t('workspace.pat_follow_scopes') }}"));
  ok("Disconnect is ghCanDisconnect", html.includes('x-show="ghCanDisconnect"'));
  ok("OAuth on an environment token follows ghShowEnvOAuth", html.includes('x-show="ghShowEnvOAuth"'));
  ok("the source line is the catalog label", html.includes('x-text="ghSourceLabel"'));
  ok("negative control: the old Disconnect button is not the page", !html.includes(OLD_DISCONNECT));

  {
    const { app } = boot({
      "/api/github/oauth/status": oauth("environment"),
      "/api/github/status": { is_github: true, has_token: true, token_valid: true, owner: "o", repo: "r" },
    });
    await app.loadOAuthStatus();
    ok("an environment token is connected", app.ghAuthenticated === true && app.ghEnvToken === true, app.ghSource);
    ok("negative control: the old button would show Disconnect", oldDisconnectShown(app) === true);
    ok("an environment token has no Disconnect", app.ghCanDisconnect === false);
    ok("Save a token's row is the environment row", app.ghEnvToken === true);
    ok("OAuth stays hidden when the app is not configured", app.ghShowEnvOAuth === false);
    ok("the card names the .env file", app.ghSourceLabel === "[workspace.gh_source_env]", app.ghSourceLabel);
  }

  {
    const { app } = boot({
      "/api/github/oauth/status": oauth("environment", { configured: true }),
      "/api/github/status": { is_github: true, has_token: true, token_valid: true },
    });
    await app.loadOAuthStatus();
    ok("OAuth stays visible when the app is configured", app.ghShowEnvOAuth === true && app.ghCanDisconnect === false);
  }

  for (const source of ["pat", "oauth"]) {
    const { app } = boot({
      "/api/github/oauth/status": oauth(source),
      "/api/github/status": { is_github: true, has_token: true, token_valid: true },
    });
    await app.loadOAuthStatus();
    ok(source + " can disconnect", app.ghCanDisconnect === true && app.ghEnvToken === false, app.ghSource);
    ok(source + " names its source", app.ghSourceLabel === "[workspace.gh_source_" + source + "]", app.ghSourceLabel);
  }

  {
    const { app, toasts, t } = boot({
      "/api/github/oauth/revoke": { status: "ok", connected: false, has_token: true, remaining_source: "environment" },
      "/api/github/oauth/status": oauth("environment"),
      "/api/github/status": { is_github: true, has_token: true, token_valid: true },
    });
    await app.disconnectGitHub();
    ok("a remaining environment token is not 'disconnected'",
      toasts[0] === "[workspace.toast_gh_remains_env]" && toasts[0] !== oldToast(t), toasts);
    ok("the card still has the environment token", app.ghEnvToken === true && app.ghCanDisconnect === false);
  }

  {
    const { app, toasts, t } = boot({
      "/api/github/oauth/revoke": { status: "ok", connected: false, has_token: true, remaining_source: "app" },
      "/api/github/oauth/status": oauth("app"),
      "/api/github/status": { is_github: true, has_token: true, token_valid: true },
    });
    await app.disconnectGitHub();
    ok("a remaining App token is named", toasts[0] === "[workspace.toast_gh_remains_app]" && toasts[0] !== oldToast(t), toasts);
  }

  {
    const { app, toasts } = boot({
      "/api/github/oauth/revoke": { status: "ok", connected: false, has_token: false, remaining_source: "" },
      "/api/github/oauth/status": oauth(""),
      "/api/github/status": {},
    });
    await app.disconnectGitHub();
    ok("a disconnect that leaves nothing says disconnected", toasts[0] === "[workspace.toast_gh_disconnected]", toasts);
    ok("nothing remains to disconnect", app.ghHasToken === false && app.ghCanDisconnect === false);
  }

  if (fail) {
    console.error(fail + " failure(s)");
    process.exit(1);
  }
  console.log("all ok");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
