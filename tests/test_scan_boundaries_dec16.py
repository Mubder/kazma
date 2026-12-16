"""Boundary checks for the December code scanning findings."""

from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.mark.parametrize(("phrase", "outside"), [
    ("do not write", "files outside the project"),
    ("لا تغير أي شيء", "خارج المشروع"),
])
def test_scope_requires_a_separate_word(phrase, outside):
    from kazma_core.agent.turn_input import _has_global_audit_instruction as audit

    gap = " " * 100_000
    assert not audit(phrase + gap + outside)
    assert audit(phrase + gap + "x")
    assert audit(phrase + gap + outside + ". " + phrase)


def test_remote_integrity_checks_never_stat_a_share(monkeypatch):
    from kazma_core.security import integrity_labels, low_integrity

    share = r"\\server\share\file"
    monkeypatch.setattr(integrity_labels, "_supported", lambda: True)
    original = integrity_labels.os.path.realpath
    exists = integrity_labels.os.path.exists

    def guarded(fn):
        def check(path, *args, **kwargs):
            assert str(path) != share
            return fn(path, *args, **kwargs)
        return check

    monkeypatch.setattr(integrity_labels.os.path, "realpath", guarded(original))
    monkeypatch.setattr(integrity_labels.os.path, "exists", guarded(exists))
    assert not integrity_labels.is_low(share)
    assert low_integrity._touches_low(None, [share], {})
    assert not low_integrity._touches_low(None, ["plain"], {})


def test_receipt_labels_use_only_catalog_words():
    from kazma_core.observability.ops_alerts import _receipt_label

    assert _receipt_label("database.away") == "database.away"
    assert "planted" not in _receipt_label("llm.provider_unreachable.planted")
    assert "planted" not in _receipt_label("planted")
    assert _receipt_label("planted") != _receipt_label("other")
    from kazma_core.observability.alert_catalog import entry_for

    first = _receipt_label("llm.provider_unreachable.planted")
    assert first != _receipt_label("llm.provider_unreachable.other")
    assert entry_for(first).key == "llm.provider_unreachable.{provider}"


def test_project_name_is_not_a_git_argument(tmp_path, monkeypatch):
    from kazma_core.security import low_integrity
    from kazma_core.workspace import projects_folder, root_policy

    folder = tmp_path / "-example"
    folder.mkdir()
    calls = []
    monkeypatch.setattr(root_policy, "validate_root", lambda path: path)
    monkeypatch.setattr(low_integrity, "low_command", lambda argv, **kw: argv)
    monkeypatch.setattr(projects_folder.subprocess, "run", lambda argv, **kw: calls.append((argv, kw["cwd"])))
    projects_folder.init_repository(folder)
    assert calls == [(["git", "init", "--quiet", "--template=", "."], str(folder))]

    monkeypatch.setattr(root_policy, "validate_root", lambda path: tmp_path)
    with pytest.raises(PermissionError):
        projects_folder.init_repository(folder)
    assert len(calls) == 1


def test_ide_checks_component_boundaries(tmp_path, monkeypatch):
    from kazma_core.ide import service
    from kazma_core.workspace import path_policy

    root = tmp_path.resolve() / "project"
    root.mkdir()
    monkeypatch.setattr(service, "_resolve_workspace_root", lambda: root)
    monkeypatch.setattr(path_policy, "check_path_access", lambda *args: pytest.fail("unexpected grant check"))
    ide = service.IdeService()
    assert ide.resolve("readme.md") == root / "readme.md"
    monkeypatch.setattr(path_policy, "check_path_access", lambda *args: SimpleNamespace(allowed=False))
    with pytest.raises(ValueError, match="outside"):
        ide.resolve(str(root.parent / "project-other" / "readme.md"))


def test_local_path_checks_the_destination_before_any_store_lookup(monkeypatch, tmp_path):
    from kazma_core import store_registry
    from kazma_core.workspace import remote_paths

    candidate = tmp_path / "notes.txt"
    assert remote_paths.resolve_local_path(candidate) == candidate.resolve()
    assert not store_registry.is_kazma_store(candidate)
    original = remote_paths.os.path.realpath

    def redirected(path, *args, **kwargs):
        if str(path) == str(candidate):
            return r"\\server\share\notes.txt"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(remote_paths.os.path, "realpath", redirected)
    with pytest.raises(PermissionError):
        remote_paths.resolve_local_path(candidate)
    assert store_registry.is_kazma_store(candidate)


def test_integrity_setup_does_not_echo_late_refusal_text(tmp_path, monkeypatch, capsys):
    from kazma_cli import integrity_setup
    from kazma_core.security import low_integrity, low_integrity_setup

    target = low_integrity_setup.Target(tmp_path / "private", "secret_file", "", None, "to protect")
    monkeypatch.setattr(low_integrity, "supported", lambda: True)
    monkeypatch.setattr(low_integrity_setup, "plan", lambda: [target])
    monkeypatch.setattr(low_integrity_setup, "apply", lambda targets, run: [(target, False, "planted-private-detail")])
    options = SimpleNamespace(check=False, off=False, on=True, undo=False, dry_run=False, yes=True)
    assert integrity_setup.run(options) == 1
    shown = capsys.readouterr().out
    assert "planted-private-detail" not in shown
    assert "label not applied" in shown
    assert shown.count("[1]") == 2


def test_ide_returns_its_usual_refusal_on_a_nonlocal_destination(tmp_path, monkeypatch):
    from kazma_core.ide import service
    from kazma_core.workspace import remote_paths

    def redirected(path):
        raise PermissionError("planted-private-path")

    monkeypatch.setattr(service, "_resolve_workspace_root", lambda: tmp_path)
    monkeypatch.setattr(remote_paths, "resolve_local_path", redirected)
    for path in ("notes.txt", str(tmp_path / "notes.txt")):
        with pytest.raises(ValueError, match="not a local workspace path"):
            service.IdeService().resolve(path)


def test_incomplete_link_index_refuses_without_logging_a_filename(tmp_path, monkeypatch, caplog):
    from kazma_core import store_registry
    from kazma_core.security import hard_links

    monkeypatch.setattr(hard_links, "link_count", lambda path: 2)
    monkeypatch.setattr(hard_links, "other_names", lambda path, roots: ([], False))
    candidate = tmp_path / "planted-sensitive-file"
    assert store_registry._by_another_name(candidate, lambda name: False, lambda: [])
    assert "could not all be found" in caplog.text
    assert candidate.name not in caplog.text


def test_provider_rebind_keeps_dynamic_name_out_of_logged_title(monkeypatch):
    from kazma_core.observability import model_fallback

    events = []
    monkeypatch.setattr(model_fallback, "_suppressed", lambda: False)
    monkeypatch.setattr(model_fallback, "_active", {})
    monkeypatch.setattr(model_fallback, "_announce", lambda *args, **kwargs: events.append(kwargs))
    model_fallback.report_rebind_failed(provider="planted", error="TimeoutError")
    assert "planted" not in events[0]["title"]
    assert "planted" in events[0]["detail"]
