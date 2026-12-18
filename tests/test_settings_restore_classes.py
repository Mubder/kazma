"""Every settings key Kazma's code writes is classified for backup and restore.

``kazma_core.settings_restore`` decides by ``KEY_RULES`` what a settings
backup carries and what a restore may write: Kazma's own state (approval
grants, a chat's long-task record, boot stamps) and credentials (sessions,
the password) are never written back. A key no rule names counts as a
setting -- so a new piece of runtime state written under a new key would ride
in every backup and be restored over the live value. This gate finds every
write to the settings store in product code and fails on a key that no rule
names explicitly.

A write's key is read from the source: a literal, the literal start of an
f-string, a constant (module, class or imported), a local assignment, a
``.format`` template, ``tenant_key(...)``, or a helper in the same module
that returns one of those. A write whose key the scan cannot read is listed
in ``DYNAMIC_WRITES`` with the keys it writes, or why it needs none.
Negative controls: a planted write of an unnamed key, and a planted write
the scan cannot read, are both reported.
"""

from __future__ import annotations

import ast
import functools
import subprocess
from pathlib import Path

import pytest
import yaml
from kazma_core.settings_restore import KEY_RULES, _rule_for
from kazma_core.settings_validation import _rules as validated_rules

REPO = Path(__file__).resolve().parents[1]

_WRITE_METHODS = frozenset({"set", "set_if_absent", "atomic_update", "delete", "batch_set"})
#: How product code names the settings store when it writes to it.
_STORE_RECEIVERS = frozenset({
    "store", "cs", "config_store", "self._cs", "self._config_store", "self.config_store",
    "get_config_store()", "_get_config_store()", "_cs()", "_gcs()", "_store()", "_get_sm()._cs",
})
#: The store's own machinery: it writes whatever key it is handed.
_SKIP_FILES = frozenset({
    "kazma-core/kazma_core/config_store.py",
    "kazma-core/kazma_core/settings_restore.py",
})

#: ``path::function`` of a write whose key the scan cannot read -> the key
#: patterns it writes (each must be named by a rule), or why there are none.
DYNAMIC_WRITES: dict[str, tuple[str, ...] | str] = {
    "kazma-gateway/kazma_gateway/adapters/slack.py::_poll_cursor": ("system.slack.poll.",),
    # A member who leaves a shared space: their mail aliases out of the
    # space's account list, and the space's copies of the connection keys
    # they connected deleted (space_setting_key of _MOVED_SETTINGS keys).
    "kazma-core/kazma_core/spaces/connected_accounts.py::_forget_settings": ("email.accounts_by_space",),
    # The one writer of the Spaces switch (S1-33), by its constant.
    "kazma-core/kazma_core/spaces/preconditions.py::switch_on": ("identity.enforced",),
    # `kazma setup policy`: the two execution policies, through
    # validate_setting, in one batch (no generic save writes security.*).
    "kazma-cli/kazma_cli/policy_setup.py::run": ("security.workspace_roots",
                                                 "security.execution.container_required"),
    # A long task and a YOLO window are each a chat's and, once Spaces is
    # enforced, a person's in it (S2-06, the review's fixes): the key is
    # built by _record_key / the window's key from safety.grant_holder.
    "kazma-core/kazma_core/agent/task_preset.py::set_chat_preset": ("long_task.",),
    "kazma-core/kazma_core/safety/yolo.py::disable_yolo": ("yolo.",),
    "kazma-core/kazma_core/safety/yolo.py::enable_yolo": ("yolo.",),
    "kazma-core/kazma_core/safety/yolo.py::yolo_status": ("yolo.",),
    # The papers index of the space the work is in (papers_index_key):
    # research.papers_index, under tenant.<id>. for every space but the owner's.
    "kazma-core/kazma_core/tools/research_final_paper.py::keep_final_paper": ("research.papers_index",),
    # The X account's last counts, per space (x_config_key): the account
    # counts key, under tenant.<id>. for every space but the owner's.
    "kazma-skills/kazma_skills/native/x_publisher/tools.py::_save_account_snapshot": ("system.x.account_counts",),
    # ``mutate(name, ...)`` writes acquisition.<name> and its revision; the
    # names are read from its callers by test_every_durable_state_name_is_declared.
    "kazma-core/kazma_core/web_acquire/durable_state.py::mutate": (
        "acquisition.origins", "acquisition.origins_revision",
        "acquisition.robots", "acquisition.robots_revision",
        "acquisition.artifacts", "acquisition.artifacts_revision",
        "acquisition.outputs", "acquisition.outputs_revision",
        "acquisition.monitor", "acquisition.monitor_revision"),
    "kazma-core/kazma_core/web_acquire/accounting.py::_mutate": ("acquisition.allowances", "acquisition.allowances_revision"),
    # Erasing a space (S1-27) deletes the keys it holds, each already named
    # by a rule (tenant.<id>., a chat's state), and takes the space's entry
    # out of the documents kept by space.
    # A chat that ended takes its own state with it (S2-12): deletes only, of
    # keys each named by a rule (_CHAT_STATE_PREFIXES, held to the rules by
    # the writers of each).
    "kazma-core/kazma_core/spaces/space_data.py::forget_chat_state": (
        "hitl_grant.", "task_grant.", "yolo.", "path_grant.", "path_grant_index.", "long_task.", "plan_mode.",
        "active_thread.", "session.", "hitl.last_stale_notice."),
    "kazma-core/kazma_core/spaces/space_data.py::_erase_settings": (
        "self_improvement.space_evolution", "email.accounts_by_space"),
    # A space moved in (S4-06) writes back the settings S1-27's walk reads:
    # its own (tenant.<id>.: its connected accounts, its papers), its chats'
    # state, the approval rows that record it, and its entry in the documents
    # kept by space -- each checked as the space's before anything is written.
    "kazma-core/kazma_core/spaces/space_move.py::_write_settings": (
        "tenant.<space>.connectors.x.", "tenant.<space>.connectors.github.",
        "tenant.<space>.research.papers_index",
        "active_thread.", "session.", "long_task.", "yolo.", "plan_mode.", "hitl_grant.",
        "task_grant.", "path_grant.", "path_grant_index.", "hitl.last_stale_notice.", "swarm.approval.",
        "email.accounts_by_space", "self_improvement.space_evolution"),
    # One row and revision per job (Knowledge KB-E04), admission under the
    # registry revision; the old single value is moved in, then removed.
    "kazma-core/kazma_core/web_acquire/crawl_jobs.py::_mutate": ("acquisition.crawl.", "acquisition.crawls_revision"),
    "kazma-core/kazma_core/web_acquire/crawl_jobs.py::_migrate_legacy": (
        "acquisition.crawl.", "acquisition.crawls", "acquisition.crawls_revision"),
    "kazma-core/kazma_core/x_api/ai_budget.py::reserve_daily": ("connectors.x.ai_usage", "connectors.x.read_usage"),
    "kazma-core/kazma_core/x_api/entitlement.py::_store": ("connectors.x.entitlements",),
    "kazma-core/kazma_core/x_api/governance.py::save_policy": ("connectors.x.governance",),
    "kazma-core/kazma_core/x_api/capabilities.py::_store": ("connectors.x.capabilities",),
    "kazma-core/kazma_core/x_api/account_binding.py::record_account": ("connectors.x.",),
    # The whole X API's sign-ins (2026-11-17): the tokens are credentials,
    # the client a setting (settings_restore's connectors.x.oauth2.* rules).
    "kazma-core/kazma_core/x_api/auth_tokens.py::save_oauth2_tokens": (
        "connectors.x.oauth2.access_token", "connectors.x.oauth2.refresh_token",
        "connectors.x.oauth2.expires_at", "connectors.x.oauth2.account"),
    "kazma-core/kazma_core/x_api/auth_tokens.py::forget_oauth2": (
        "connectors.x.oauth2.access_token", "connectors.x.oauth2.refresh_token",
        "connectors.x.oauth2.expires_at", "connectors.x.oauth2.account"),
    "kazma-core/kazma_core/x_api/qualification.py::install_report": ("connectors.x.reply.qualification",),
    # The owner override's one writer, under the X tenant (x_config_key).
    "kazma-core/kazma_core/x_api/owner_override.py::set_override": ("connectors.x.reply.owner_override",),
    "kazma-core/kazma_core/agent/tool_builtins/system.py::config_save": (
        "the agent's config_save writes the key it is handed; "
        "safety.protected_config refuses every key that is not a setting"
    ),
    "kazma-core/kazma_core/lifecycle_notifier.py::_stamp": ("system.lifecycle.",),
    # One batch: the server list and the names removed from a page that
    # kazma.yaml still lists (both tenant-scoped like every MCP key).
    "kazma-core/kazma_core/mcp_servers_store.py::_cs_set": ("mcp.servers", "mcp.removed_servers"),
    "kazma-core/kazma_core/memory/backends.py::save_backends_cfg": ("memory.backends.",),
    "kazma-core/kazma_core/memory/config.py::set_memory_flag": ("memory.",),
    "kazma-core/kazma_core/observability/cadence.py::stamp_run": ("observability.daily_digest.last_sent",),
    "kazma-core/kazma_core/safety/hitl_grants.py::clear_grants": ("hitl_grant.",),
    "kazma-core/kazma_core/safety/yolo.py::purge_expired_yolo": ("yolo.",),
    "kazma-core/kazma_core/security/web_sessions.py::purge_expired_sessions": ("web_session.",),
    # Ends a person's other sessions after a password change (Settings ->
    # Account): deletes web_session.<hash> rows.
    "kazma-core/kazma_core/security/web_sessions.py::revoke_user_sessions": ("web_session.",),
    # Ends one session of one person (Spaces S4-02: My account and People):
    # deletes one web_session.<hash> row.
    "kazma-core/kazma_core/security/web_sessions.py::end_one_session": ("web_session.",),
    # Ends the auto-login's sessions when everyone must sign in (Spaces
    # S4-02's re-check): deletes web_session.<hash> rows.
    "kazma-core/kazma_core/security/web_sessions.py::end_peer_trust_sessions": ("web_session.",),
    # A moved chat's chat-app pointers (Spaces S2-12): deletes the
    # active_thread.<sender> rows that name the moved thread.
    "kazma-ui/kazma_ui/chat_move.py::_drop_pointers": ("active_thread.",),
    # A migration import writes the bundle's rows, keys as stored, only those
    # migration carries (FA-255: never RUNTIME, never a web session).
    "kazma-core/kazma_core/migration/importer.py::_restore_settings": (
        "every key settings_restore classes as a setting, credential or learned data; "
        "RUNTIME keys and web_session. rows are refused (importer._carried_in_migration)"
    ),
    "kazma-core/kazma_core/swarm/reliability.py::_release_probe_lease": ("swarm.breaker.",),
    "kazma-core/kazma_core/swarm/reliability.py::_try_acquire_probe_lease": ("swarm.breaker.",),
    "kazma-core/kazma_core/swarm/reliability.py::forget_shared": ("swarm.breaker.",),
    "kazma-core/kazma_core/system/installer.py::_record_status": ("system.",),
    "kazma-tui/kazma_tui/settings_panel.py::_persist_setting": (
        "the TUI's Settings panel saves the settings it shows, through the server's "
        "single-setting route, or locally through the same settings_validation check"
    ),
    "kazma-ui/kazma_ui/app.py::_bootstrap_services": ("llm.",),
    "kazma-ui/kazma_ui/providers.py::_purge": ("connectors.",),
    "kazma-ui/kazma_ui/routes_direct/settings.py::_save": ("memory.v2.", "knowledge."),
    "kazma-ui/kazma_ui/settings.py::api_save_document_settings": ("documents.",),
    "kazma-ui/kazma_ui/settings.py::api_set_backup_folder": ("backups.folder.",),
    # The encrypted cloud copy's switch (Settings -> Backup), and the last
    # copies' outcomes it shows (runtime: never restored).
    "kazma-ui/kazma_ui/settings.py::_save_encrypted_cloud": (
        "backups.encrypted_cloud.enabled", "backups.restic.password_offsite_ack",
        "system.backups.encrypted_cloud.switched_on_at"),
    "kazma-core/kazma_core/backup/encrypted_cloud.py::record_copy": (
        "system.backups.encrypted_cloud.last_copy", "system.backups.encrypted_cloud.wal_copy"),
    "kazma-ui/kazma_ui/settings.py::api_save_voice_settings": ("voice.",),
    "kazma-ui/kazma_ui/settings.py::api_update_settings": (
        "the page's batch save writes the keys the page sends (settings), each "
        "through settings_validation"
    ),
    "kazma-ui/kazma_ui/settings.py::api_update_single": (
        "the page's single save writes the key the page sends (a setting), "
        "through settings_validation"
    ),
    # The GitHub sign-in's keys, in the space the work is bound to
    # (github_client.github_key: the tenant prefix the rules ignore).
    "kazma-gateway/kazma_gateway/routers/github_client.py::store_oauth_token": (
        "connectors.github.oauth_token", "connectors.github.oauth_scope", "connectors.github.oauth_token_type"),
    # Disconnect: the sign-in's keys of the space, and in the owner's space
    # the GitHub App's.
    "kazma-gateway/kazma_gateway/routers/github_client.py::forget_github_keys": ("connectors.github.",),
    "kazma-ui/kazma_ui/x_api.py::x_disconnect": ("connectors.x.",),
    "kazma-ui/kazma_ui/x_api.py::x_save_credentials": ("connectors.x.",),
    "kazma-ui/kazma_ui/x_api.py::x_api_access_save": (
        "connectors.x.bearer_token", "connectors.x.oauth2.client_id", "connectors.x.oauth2.client_secret"),
}


@functools.cache
def _product_sources() -> dict[str, str]:
    files = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard",
         "kazma-*/*.py", "kazma-*/**/*.py"],
        cwd=REPO, capture_output=True, text=True, check=True,
    ).stdout.split()
    return {
        f: (REPO / f).read_text(encoding="utf-8")
        for f in sorted(set(files))
        if "/tests/" not in f and "_tests" not in f and (REPO / f).is_file()
    }


# â”€â”€ reading a key from the source â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

_UNREAD = None


def _module_constants(tree: ast.Module) -> dict[str, ast.expr]:
    out: dict[str, ast.expr] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    out[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
            out[node.target.id] = node.value
    return out


def _class_constants(tree: ast.Module) -> dict[str, ast.expr]:
    out: dict[str, ast.expr] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            for item in node.body:
                if isinstance(item, ast.Assign):
                    for target in item.targets:
                        if isinstance(target, ast.Name):
                            out[target.id] = item.value
    return out


def _imports(tree: ast.Module) -> dict[str, tuple[str, str]]:
    """name -> (module file, name there) for ``from kazma_x.y import name``."""
    out: dict[str, tuple[str, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("kazma_"):
            pkg = node.module.split(".")[0]
            path = f"{pkg.replace('_', '-')}/{node.module.replace('.', '/')}.py"
            for alias in node.names:
                out[alias.asname or alias.name] = (path, alias.name)
    return out


class _Reader:
    """Reads the key a write names, as a pattern: a whole key, or the literal
    start of one ending where the source stops being literal."""

    def __init__(self, sources: dict[str, str]) -> None:
        self.sources = sources
        self.trees: dict[str, ast.Module] = {}

    def tree(self, path: str) -> ast.Module | None:
        if path not in self.trees:
            text = self.sources.get(path)
            if text is None:
                return None
            try:
                self.trees[path] = ast.parse(text)
            except SyntaxError:
                return None
        return self.trees[path]

    def functions(self, path: str) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
        tree = self.tree(path)
        out: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        for node in ast.walk(tree) if tree else ():
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.setdefault(node.name, node)
        return out

    def read(self, node: ast.expr, path: str, func: ast.AST | None, depth: int = 0) -> list[str] | None:
        """The patterns *node* can be, or None when the source does not say."""
        if depth > 8:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        if isinstance(node, ast.JoinedStr):
            head = ""
            for part in node.values:
                if isinstance(part, ast.Constant):
                    head += str(part.value)
                    continue
                # f"{_PREFIX}{thread_id}": a constant reads on; anything else ends the literal start.
                fixed = self.literal(part.value, path) if isinstance(part, ast.FormattedValue) else None
                if fixed is None:
                    return [head] if head else None
                head += fixed
            return [head]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left = self.read(node.left, path, func, depth + 1)
            if left is None:
                return None
            right = self.read(node.right, path, func, depth + 1)
            if right is None:
                return left  # the rest is not literal: the left is the start
            return [a + b for a in left for b in right]
        if isinstance(node, ast.Name):
            return self.name(node.id, path, func, depth)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in ("cls", "self"):
            tree = self.tree(path)
            value = _class_constants(tree).get(node.attr) if tree else None
            return self.read(value, path, None, depth + 1) if value is not None else None
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Attribute) and fn.attr == "format":
                base = self.read(fn.value, path, func, depth + 1)
                return [b.split("{", 1)[0] for b in base] if base else None
            name = fn.id if isinstance(fn, ast.Name) else None
            if name == "tenant_key" and node.args:
                return self.read(node.args[0], path, func, depth + 1)
            target = self.functions(path).get(name) if name else None
            if target is not None:
                found: list[str] = []
                for ret in ast.walk(target):
                    if isinstance(ret, ast.Return) and ret.value is not None:
                        got = self.read(ret.value, path, target, depth + 1)
                        if got is None:
                            return None
                        found.extend(got)
                return found or None
        return None

    def literal(self, node: ast.expr, path: str, depth: int = 0) -> str | None:
        """*node* as a fixed string: a literal, or a constant bound to one
        (module-level or imported); anything else None."""
        if depth > 6:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = self.literal(node.left, path, depth + 1), self.literal(node.right, path, depth + 1)
            return left + right if left is not None and right is not None else None
        if isinstance(node, ast.Name):
            tree = self.tree(path)
            if tree is None:
                return None
            const = _module_constants(tree).get(node.id)
            if const is not None:
                return self.literal(const, path, depth + 1)
            imported = _imports(tree).get(node.id)
            if imported is not None and imported[0] in self.sources:
                return self.literal(ast.Name(id=imported[1]), imported[0], depth + 1)
        return None

    def name(self, ident: str, path: str, func: ast.AST | None, depth: int) -> list[str] | None:
        if func is not None:
            values = [
                n.value for n in ast.walk(func)
                if isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == ident for t in n.targets)
            ]
            if values:
                found: list[str] = []
                for value in values:
                    got = self.read(value, path, func, depth + 1)
                    if got is None:
                        return None
                    found.extend(got)
                return found
        tree = self.tree(path)
        if tree is None:
            return None
        const = _module_constants(tree).get(ident)
        if const is not None:
            return self.read(const, path, None, depth + 1)
        imported = _imports(tree).get(ident)
        if imported is not None and imported[0] in self.sources:
            return self.name(imported[1], imported[0], None, depth + 1)
        return None

    def batch_keys(self, call: ast.Call, path: str, func: ast.AST | None) -> list[str] | None:
        """The keys of ``batch_set([(key, value, category), ...])``."""
        arg = call.args[0]
        tuples: list[ast.expr] = []
        if isinstance(arg, (ast.List, ast.Tuple)):
            tuples = list(arg.elts)
        elif isinstance(arg, ast.Name) and func is not None:
            for n in ast.walk(func):
                if isinstance(n, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == arg.id for t in n.targets
                ) and isinstance(n.value, (ast.List, ast.Tuple)):
                    tuples.extend(n.value.elts)
                elif (
                    isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr == "append" and isinstance(n.func.value, ast.Name)
                    and n.func.value.id == arg.id and n.args
                ):
                    tuples.append(n.args[0])
        if not tuples:
            return None
        found: list[str] = []
        for item in tuples:
            if not (isinstance(item, ast.Tuple) and item.elts):
                return None
            got = self.read(item.elts[0], path, func)
            if got is None:
                return None
            found.extend(got)
        return found


def settings_writes(sources: dict[str, str]) -> tuple[dict[str, set[str]], set[str]]:
    """(``path::function`` -> key patterns it writes, sites the scan cannot read)."""
    reader = _Reader(sources)
    found: dict[str, set[str]] = {}
    unread: set[str] = set()

    def visit(node: ast.AST, path: str, func: ast.AST | None, qual: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, path, child, child.name)
                continue
            if (
                isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
                and child.func.attr in _WRITE_METHODS and child.args
                and ast.unparse(child.func.value) in _STORE_RECEIVERS
            ):
                site = f"{path}::{qual}"
                if child.func.attr == "batch_set":
                    keys = reader.batch_keys(child, path, func)
                else:
                    keys = reader.read(child.args[0], path, func)
                if keys is None or not all(keys):
                    unread.add(site)
                else:
                    found.setdefault(site, set()).update(keys)
            visit(child, path, func, qual)

    for path, text in sources.items():
        if path in _SKIP_FILES:
            continue
        tree = reader.tree(path)
        if tree is not None:
            visit(tree, path, None, "<module>")
    return found, unread


@functools.cache
def _scan() -> tuple[dict[str, set[str]], set[str]]:
    """The product scan, once per test run."""
    return settings_writes(dict(_product_sources()))


def _unnamed(patterns: set[str]) -> set[str]:
    return {p for p in patterns if _rule_for(p) is None}


# â”€â”€ the gate â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


def test_every_key_the_code_writes_is_named_by_a_rule() -> None:
    found, unread = _scan()
    assert len(found) >= 60, f"the scan found too few writes to be working: {len(found)}"
    unnamed = {site: sorted(_unnamed(keys)) for site, keys in found.items() if _unnamed(keys)}
    assert not unnamed, (
        "Settings keys written by product code that no KEY_RULES entry names "
        "(kazma_core/settings_restore.py). Say whether each is a setting, Kazma's "
        "own state, a credential or learned data -- a key left out rides in every "
        "backup and is restored over the live value:\n"
        + "\n".join(f"  {site}: {keys}" for site, keys in sorted(unnamed.items()))
    )
    undeclared = sorted(unread - DYNAMIC_WRITES.keys())
    assert not undeclared, (
        "Settings writes whose key the scan cannot read; add each to DYNAMIC_WRITES "
        "with the keys it writes (or why it needs none):\n  " + "\n  ".join(undeclared)
    )


_DURABLE_STATE = "kazma_core.web_acquire.durable_state"
_DURABLE_STATE_SITE = "kazma-core/kazma_core/web_acquire/durable_state.py::mutate"


def _durable_state_names(sources: dict[str, str]) -> tuple[set[str], list[str]]:
    """The names each module passes to ``durable_state.mutate`` -- called
    directly, ``mutate('monitor', ...)``, or handed to a runner,
    ``call(mutate, 'artifacts', ...)`` -- and the calls whose name is not a
    literal."""
    names: set[str] = set()
    unread: list[str] = []
    for path, text in sources.items():
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        local = {
            alias.asname or alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module == _DURABLE_STATE
            for alias in node.names if alias.name == "mutate"
        }
        if not local:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name) and node.func.id in local:
                name = node.args[0] if node.args else None
            else:
                at = next((i for i, a in enumerate(node.args)
                           if isinstance(a, ast.Name) and a.id in local), None)
                if at is None:
                    continue
                name = node.args[at + 1] if len(node.args) > at + 1 else None
            if isinstance(name, ast.Constant) and isinstance(name.value, str):
                names.add(name.value)
            else:
                unread.append(f"{path}:{node.lineno}")
    return names, unread


def test_every_durable_state_name_is_declared() -> None:
    # The declaration above is kept by hand, and it missed the alert ledger:
    # acquisition.monitor rode in every backup, unclassified (2026-10-13).
    names, unread = _durable_state_names(_product_sources())
    assert {"origins", "robots", "artifacts", "outputs", "monitor"} <= names  # the scan is not blind
    assert not unread, f"durable_state.mutate calls whose name is not a literal: {unread}"
    declared = set(DYNAMIC_WRITES[_DURABLE_STATE_SITE])
    missing = sorted(
        key for name in names for key in (f"acquisition.{name}", f"acquisition.{name}_revision")
        if key not in declared
    )
    assert not missing, f"declare these under {_DURABLE_STATE_SITE} and give each a KEY_RULES entry: {missing}"
    # Negative control: a planted caller with a new name is found.
    planted = {"x.py": "from kazma_core.web_acquire.durable_state import mutate\nmutate('ghost', f)\n"}
    assert _durable_state_names(planted) == ({"ghost"}, [])


def test_every_declared_dynamic_write_is_real_and_named() -> None:
    found, unread = _scan()
    stale = sorted(site for site in DYNAMIC_WRITES if site not in unread)
    assert not stale, (
        f"declared, but the scan reads these now or they are gone (remove them): {stale}"
    )
    for site, keys in DYNAMIC_WRITES.items():
        if isinstance(keys, tuple):
            assert keys and not _unnamed(set(keys)), (site, sorted(_unnamed(set(keys))))
        else:
            assert len(keys) > 20, f"{site}: say why there is no key to name"


def _strings_in_product() -> set[str]:
    out: set[str] = set()
    for text in _product_sources().values():
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and len(node.value) < 120:
                out.add(node.value)
    return out


def _shipped_keys() -> set[str]:
    from kazma_core.config_store import shipped_settings

    data = yaml.safe_load((REPO / "kazma.yaml").read_text(encoding="utf-8")) or {}
    return {key for key, _value, _cat in shipped_settings(data)}


def test_every_rule_names_a_key_kazma_has() -> None:
    """A rule naming a key nothing writes or reads is a typo: the real key
    would then fall to the default."""
    strings = _strings_in_product() | _shipped_keys() | set(validated_rules())
    found, _unread = _scan()
    written = set().union(*found.values())
    declared = {k for keys in DYNAMIC_WRITES.values() if isinstance(keys, tuple) for k in keys}
    known = strings | written | declared
    missing = sorted(
        rule.pattern for rule in KEY_RULES
        if not any(s == rule.pattern or s.startswith(rule.pattern) or rule.pattern.startswith(s) and s.endswith(".")
                   for s in known if s)
    )
    assert not missing, f"rules naming no key Kazma has (typo?): {missing}"


def test_the_gate_sees_an_unnamed_key_and_an_unreadable_one() -> None:
    """Negative controls (Â§28)."""
    planted = {
        "kazma-x/kazma_x/m.py": (
            "_KEY = 'brand_new.cursor'\n"
            "def remember(cs, thread):\n"
            "    cs.set(f'another_new.{thread}', 1)\n"
            "    cs.set(_KEY, 2)\n"
            "def forget(cs, key):\n"
            "    cs.delete(key)\n"
            "def fine(cs):\n"
            "    cs.set('agent.language', 'ar')\n"
        )
    }
    found, unread = settings_writes(planted)
    assert found["kazma-x/kazma_x/m.py::remember"] == {"another_new.", "brand_new.cursor"}
    assert _unnamed(found["kazma-x/kazma_x/m.py::remember"]) == {"another_new.", "brand_new.cursor"}
    assert not _unnamed(found["kazma-x/kazma_x/m.py::fine"])
    assert unread == {"kazma-x/kazma_x/m.py::forget"}


@pytest.mark.parametrize("key,kind", [
    ("web_session.abc", "credential"),
    ("account.password_hash", "credential"),
    ("security.secret", "credential"),
    ("notifications.push.subscriptions", "credential"),
    ("task_grant.t1", "runtime"),
    ("long_task.continue.t1", "runtime"),
    ("acquisition.allowances", "runtime"),
    ("acquisition.allowances_revision", "runtime"),
    ("acquisition.crawls", "runtime"),
    ("acquisition.crawls_revision", "runtime"),
    ("memory.v2.rehydrate", "runtime"),
    ("tenant.acme.yolo.t1", "runtime"),
    ("self_improvement.agent_evolution", "learned"),
    ("memory.v2.summaries_min_turns", "setting"),
    ("notifications.lifecycle.events", "setting"),
    ("providers.list", "setting"),
    ("system_prompt", "setting"),
])
def test_known_keys_classify_as_they_should(key: str, kind: str) -> None:
    from kazma_core.settings_restore import classify

    assert classify(key) == kind
