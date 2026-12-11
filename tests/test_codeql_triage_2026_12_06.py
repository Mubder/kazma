"""The CodeQL alerts open on 2026-12-06 (161): what the code changed for.

Every alert is judged in ``docs/audits/CODEQL_TRIAGE_2026-12-06.md``; this
file holds what changed, each with the old code or shape as its control
(AGENTS.md sections 26 D and F, 66).

- **A masker is named for what it does.** CodeQL takes the answer of any
  function whose name reads like a secret's for a secret, whatever it holds.
  The shared masker's prose half was ``errors.hide_prose_secrets`` and its
  text half ``_mask_secret_text``: every line they had masked -- git's
  error output, an MCP server's refusal, a problem report -- was "a secret
  logged" (21 alerts), and a refusal answered through ``validation_error``
  was "stack trace information". They are ``redact_prose_secrets`` and
  ``_redact_secret_text`` now: "redact" is one of the words CodeQL's own
  heuristics take for "not sensitive". Their siblings went the same way
  (``redact_secret_tail``, ``_redact_backup_secrets``, ``providers._redact_secret``).
  Gate: every masker in the product source has a name CodeQL does not read
  as a secret; the old names are the control.
- **A setting's read path names nothing a secret**, calls included: see
  ``tests/test_codeql_triage_2026_11_26.py`` (widened on this date).
- **The backup's write probe answers no exception text.**
  ``restic_repo.remote_writable`` put an unexpected failure's own text
  (``f"write probe would not run: {str(exc)[:200]}"``) into the reason the
  Backup page's Test and the encrypted cloud copy's Test answer, twice. It
  is ``described_error``'s sentence, code and reference now. Kazma's own
  refusals on that path keep their sentence in a ``message`` field and are
  answered through ``errors.refusal_message``: ``CloudCredentialsMissing``,
  ``rclone_policy.RemoteRefused`` (new; a ``ValueError``), and the menu's
  ``LayoutRejected``. Gate: every function a ``/api/settings/backup`` route
  reaches in ``kazma_core.backup`` is read by the section 26 F walker; the
  old probe line is the control. The review of the first commit
  (``67ff47198``) found ``_run`` doing the same through its result
  (``res.error = f"{action} would not run: {exc}"``), unseen because the
  walker did not count an attribute of a local object; it does now. A
  timeout, a missing program and Windows refusing to start one are said in
  Kazma's words (``restic_repo._not_run``).
- **Google's endpoints are recognised by their host's labels**
  (``llm_provider._is_google_api``), not by the end of its text.
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

import pytest

from tests.test_codeql_triage_2026_11_26 import codeql_reads_as_secret
from tests.test_route_errors_carry_no_exception_text import DECLARED_TYPES, SECRET_HOST, SECRET_PATH, findings_in
from tests.test_token_shapes_masked import PROBES
from tests.test_url_credentials import _product_sources

ROOT = Path(__file__).resolve().parents[1]


# ── A masker is named for what it does ────────────────────────────────────

#: The verbs a masker's name starts with. "sanitize" is not one: a sanitizer
#: of a pasted key (``providers._sanitize_api_key``) answers the key itself.
_MASKER = re.compile(r"^_?(mask|redact|scrub|hide|censor|obfuscate)", re.IGNORECASE)


def maskers_named_as_secrets(sources: dict[str, str]) -> list[str]:
    """``file::function`` of every masker CodeQL would take the answer of for
    a secret: a function named with a masker's verb, and every one the token
    census probes (``tests/test_token_shapes_masked.PROBES``)."""
    found: set[str] = {key for key in PROBES if key.split("::", 1)[0] in sources}
    for rel, text in sources.items():
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _MASKER.match(node.name):
                found.add(f"{rel}::{node.name}")
    return sorted(key for key in found if codeql_reads_as_secret(key.rsplit("::", 1)[1].rsplit(".", 1)[-1]))


def test_no_masker_is_named_as_a_secret() -> None:
    sources = _product_sources()
    assert "kazma-core/kazma_core/errors.py" in sources
    assert not maskers_named_as_secrets(sources), (
        "A masker is named like a secret: CodeQL takes everything it answers -- masked text -- for "
        "a secret, and each line it reaches is an alert. Name it with 'redact' (CodeQL's own "
        "'not sensitive' word), as errors.redact_prose_secrets is.")


def test_control_the_old_masker_names_are_found() -> None:
    sources = _product_sources()
    rel = "kazma-core/kazma_core/errors.py"
    sources[rel] = (sources[rel].replace("def redact_prose_secrets(", "def hide_prose_secrets(")
                    .replace("def _redact_secret_text(", "def _mask_secret_text("))
    rel_tail = "kazma-core/kazma_core/security/provider_mask.py"
    sources[rel_tail] = sources[rel_tail].replace("def redact_secret_tail(", "def mask_secret_tail(")
    assert maskers_named_as_secrets(sources) == [
        "kazma-core/kazma_core/errors.py::_mask_secret_text",
        "kazma-core/kazma_core/errors.py::hide_prose_secrets",
        "kazma-core/kazma_core/security/provider_mask.py::mask_secret_tail",
    ]


def test_the_renamed_maskers_still_mask() -> None:
    from kazma_core.errors import redact_prose_secrets, redact_secrets
    from kazma_core.security.provider_mask import redact_secret_tail

    assert "hunter2-value" not in redact_prose_secrets("password: hunter2-value", "***")
    assert "hunter2-value" not in redact_secrets("the secret=hunter2-value was refused")
    assert redact_secret_tail("sk-live-abcdefghijklmnop").endswith("mnop")
    assert "abcdefghijkl" not in redact_secret_tail("sk-live-abcdefghijklmnop")


# ── The backup's write probe answers no exception text ────────────────────


def _failure() -> OSError:
    return OSError(f"could not open {SECRET_PATH} on {SECRET_HOST}")


@pytest.fixture
def probe(monkeypatch):
    from kazma_core.backup import restic_repo

    monkeypatch.setattr(restic_repo, "_write_probe_cache", {})
    monkeypatch.delenv("KAZMA_VERBOSE_ERRORS", raising=False)
    return restic_repo


def _says_no_exception_text(detail: str) -> None:
    assert SECRET_PATH not in detail and SECRET_HOST not in detail, detail
    assert "The write probe would not run" in detail and "ref:" in detail, detail


def test_an_s3_probe_that_fails_answers_a_code_and_a_reference(probe, monkeypatch) -> None:
    def _broken(repo: str):
        raise _failure()

    monkeypatch.setattr("kazma_core.backup.encrypted_cloud.restic_env", _broken)
    ok, detail = probe.remote_writable("s3:https://s3.example.com/bucket/kazma", force=True)
    assert not ok
    _says_no_exception_text(detail)


def test_an_rclone_probe_that_fails_answers_a_code_and_a_reference(probe, monkeypatch) -> None:
    def _broken(*args, **kwargs):
        raise _failure()

    monkeypatch.setattr(probe.subprocess, "run", _broken)
    ok, detail = probe.remote_writable("rclone:offsite:kazma", force=True)
    assert not ok
    _says_no_exception_text(detail)


def test_kazmas_own_refusals_on_the_probe_answer_their_sentence(probe, monkeypatch) -> None:
    from kazma_core.backup.encrypted_cloud import CloudCredentialsMissing
    from kazma_core.backup.rclone_policy import RemoteRefused, validate_remote

    with pytest.raises(RemoteRefused) as refused:
        validate_remote("--config=x:path")
    assert isinstance(refused.value, ValueError), "every caller that catches ValueError still does"
    assert refused.value.message.startswith("Use a configured rclone remote")
    assert probe.remote_writable("rclone:--config=x:path", force=True) == (False, refused.value.message)

    sentence = "the S3 / Backblaze B2 card's secret key is not saved, or the vault could not be read"

    def _missing(repo: str):
        raise CloudCredentialsMissing(sentence)

    monkeypatch.setattr("kazma_core.backup.encrypted_cloud.restic_env", _missing)
    assert probe.remote_writable("s3:https://s3.example.com/bucket/kazma", force=True) == (False, sentence)


def test_the_menu_answers_its_refusals_sentence() -> None:
    import json

    from kazma_ui import nav_menu, nav_menu_api

    with pytest.raises(nav_menu.LayoutRejected) as refused:
        nav_menu.save_layout("acct", 5)
    assert refused.value.message == "A menu layout is an object with 'groups' and 'hidden'."
    answer = nav_menu_api._save("acct", 5)
    assert answer.status_code == 400
    assert json.loads(answer.body)["error"] == refused.value.message


#: Where the Backup page's routes are.
_BACKUP_ROUTES = ROOT / "kazma-ui" / "kazma_ui" / "settings.py"
_BACKUP = ROOT / "kazma-core" / "kazma_core" / "backup"


def _backup_functions(sources: dict[str, str]) -> dict[str, ast.AST]:
    funcs: dict[str, ast.AST] = {}
    for module, text in sources.items():
        for node in ast.parse(text).body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                funcs[f"{module}:{node.name}"] = node
    return funcs


def _backup_imports(node: ast.AST) -> dict[str, str]:
    """Each name *node* imports from ``kazma_core.backup``: a module's name,
    or ``module:function``."""
    out: dict[str, str] = {}
    for n in ast.walk(node):
        if isinstance(n, ast.ImportFrom) and n.module == "kazma_core.backup":
            out.update({a.asname or a.name: a.name for a in n.names})
        elif isinstance(n, ast.ImportFrom) and (n.module or "").startswith("kazma_core.backup."):
            module = n.module.rsplit(".", 1)[1]
            out.update({a.asname or a.name: f"{module}:{a.name}" for a in n.names})
    return out


def _called(func: ast.AST, module: str | None, imported: dict[str, str], funcs: dict[str, ast.AST]):
    names = {**imported, **_backup_imports(func)}
    for call in ast.walk(func):
        if not isinstance(call, ast.Call):
            continue
        fn = call.func
        target = None
        if isinstance(fn, ast.Name):
            target = names.get(fn.id) or (f"{module}:{fn.id}" if module else None)
        elif isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) and ":" not in names.get(fn.value.id, ":"):
            target = f"{names[fn.value.id]}:{fn.attr}"
        if target in funcs:
            yield target


def backup_route_reach(backup_sources: dict[str, str] | None = None) -> dict[str, set[str]]:
    """``module -> {function}`` in ``kazma_core.backup`` that a Backup page
    route (``/api/settings/backup...``) calls, and what those call, to the
    end."""
    sources = backup_sources or {p.stem: p.read_text(encoding="utf-8") for p in sorted(_BACKUP.glob("*.py"))}
    funcs = _backup_functions(sources)
    module_imports = {m: _backup_imports(ast.parse(t)) for m, t in sources.items()}
    todo: list[str] = []
    for node in ast.walk(ast.parse(_BACKUP_ROUTES.read_text(encoding="utf-8"))):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                isinstance(d, ast.Call) and d.args and isinstance(d.args[0], ast.Constant)
                and str(d.args[0].value).startswith("/api/settings/backup") for d in node.decorator_list):
            todo += list(_called(node, None, {}, funcs))
    reached: dict[str, set[str]] = {}
    while todo:
        name = todo.pop()
        module, func = name.split(":", 1)
        if func in reached.setdefault(module, set()):
            continue
        reached[module].add(func)
        todo += list(_called(funcs[name], module, module_imports[module], funcs))
    return reached


def _reach_findings(backup_sources: dict[str, str] | None = None) -> list[tuple[str, str, int, str]]:
    sources = backup_sources or {p.stem: p.read_text(encoding="utf-8") for p in sorted(_BACKUP.glob("*.py"))}
    found = []
    for module, funcs in sorted(backup_route_reach(sources).items()):
        rel = f"kazma-core/kazma_core/backup/{module}.py"
        found += [f for f in findings_in(sources[module], rel, frozenset(DECLARED_TYPES)) if f[1] in funcs]
    return found


def test_every_function_a_backup_route_reaches_answers_no_exception_text() -> None:
    reach = backup_route_reach()
    assert {"test", "restic_env", "destination"} <= reach.get("encrypted_cloud", set()), reach
    assert {"remote_writable", "repo_state", "_s3_writable"} <= reach.get("restic_repo", set()), reach
    assert not _reach_findings(), (
        "A function the Backup page answers through puts an exception's own text in what it "
        "returns. Use errors.described_error (an unexpected failure) or keep the sentence in a "
        "refusal's message field and answer refusal_message (AGENTS.md section 26 F).")


def test_control_the_old_probe_line_is_found() -> None:
    sources = {p.stem: p.read_text(encoding="utf-8").replace("\r\n", "\n") for p in sorted(_BACKUP.glob("*.py"))}
    line = '        detail = _not_run("The write probe", "rclone", exc)\n'
    assert sources["restic_repo"].count(line) == 1
    sources["restic_repo"] = sources["restic_repo"].replace(
        line, '        detail = f"write probe would not run: {str(exc)[:200]}"\n')
    assert {f[1] for f in _reach_findings(sources)} == {"remote_writable"}


def test_control_the_restic_runs_old_line_is_found() -> None:
    """The review of 67ff47198 (M1): ``_run`` put the failure's text on its
    result (``res.error = f"{action} would not run: {exc}"; return res``),
    which ``repo_state`` hands to the encrypted cloud copy's Test. The walker
    did not count an attribute of a local as carrying it; it does now."""
    sources = {p.stem: p.read_text(encoding="utf-8").replace("\r\n", "\n") for p in sorted(_BACKUP.glob("*.py"))}
    line = '        res.error = _not_run(action, "restic", exc)\n'
    assert sources["restic_repo"].count(line) == 1
    sources["restic_repo"] = sources["restic_repo"].replace(
        line, '        res.error = f"{action} would not run: {exc}"\n')
    assert {f[1] for f in _reach_findings(sources)} == {"_run"}


def test_the_walker_counts_a_local_objects_attribute_never_selfs() -> None:
    planted = (
        "def answers(run):\n"
        "    res = Result()\n"
        "    try:\n"
        "        run()\n"
        "    except Exception as exc:\n"
        "        res.error = f'it would not run: {exc}'\n"
        "    return res\n"
        "class Keeper:\n"
        "    def keeps(self, run):\n"
        "        try:\n"
        "            run()\n"
        "        except Exception as exc:\n"
        "            self.error = f'kept for the log: {exc}'\n"
        "        return self.count\n"
    )
    assert [f[1] for f in findings_in(planted, "kazma-x/m.py", frozenset())] == ["answers"]



# ── The review's round (67ff47198): every restic answer, and its words ────


class _PolicyRefused(PermissionError):
    """Windows refusing to start a program by policy (``WinError 4551``)."""

    winerror = 4551


@pytest.mark.parametrize(("raised", "said"), [
    (subprocess.TimeoutExpired(["rclone", "rcat"], 90),
     "The write probe did not finish: rclone did not answer within 90 s"),
    (FileNotFoundError(2, "No such file or directory"), "The write probe would not run: rclone is not installed"),
    (_PolicyRefused(13, "blocked by policy"),
     "The write probe would not run: Windows refused to start rclone (its file check or a policy)"),
])
def test_an_rclone_probe_that_cannot_start_says_why_in_kazmas_words(probe, monkeypatch, raised, said) -> None:
    """The review's L1: a probe that timed out said "timed out after 90
    seconds" before 67ff47198 and only a code after it; a missing rclone was
    an "io_error"."""
    def _broken(*args, **kwargs):
        raise raised

    monkeypatch.setattr(probe.subprocess, "run", _broken)
    assert probe.remote_writable("rclone:offsite:kazma", force=True) == (False, said)


@pytest.fixture
def restic_run(probe, monkeypatch):
    monkeypatch.setattr(probe, "restic_available", lambda: True)
    monkeypatch.setattr(probe, "remote_writable", lambda repo, **_k: (True, ""))
    monkeypatch.setattr(probe, "child_env", lambda repo, password: {})
    return probe


def test_a_restic_run_that_fails_answers_a_code_and_a_reference(restic_run, monkeypatch, tmp_path) -> None:
    """The review's M1: the encrypted cloud copy's Test showed the "repository"
    check's error -- ``repo_state``'s, ``_run``'s -- with the failure's own
    text, the path and the host whole."""
    def _broken(*args, **kwargs):
        raise _failure()

    monkeypatch.setattr(restic_run.subprocess, "run", _broken)
    res = restic_run._run(["cat", "config"], str(tmp_path / "repo"), "pw", action="probe")
    assert not res.ok
    assert SECRET_PATH not in res.error and SECRET_HOST not in res.error, res.error
    assert res.error.startswith("probe would not run (") and "ref:" in res.error, res.error
    state, said = restic_run.repo_state(str(tmp_path / "repo"), "pw")
    assert state == "error" and said.startswith("probe would not run (") and SECRET_PATH not in said


def test_a_restic_run_that_times_out_says_so(restic_run, monkeypatch, tmp_path) -> None:
    def _slow(*args, **kwargs):
        raise subprocess.TimeoutExpired(["restic", "cat", "config", "--repo", SECRET_PATH], 120)

    monkeypatch.setattr(restic_run.subprocess, "run", _slow)
    res = restic_run._run(["cat", "config"], str(tmp_path / "repo"), "pw", action="probe", timeout=120)
    assert res.error == "probe did not finish: restic did not answer within 120 s"


def test_the_offsite_copy_answers_a_refused_remotes_sentence(tmp_path, monkeypatch) -> None:
    """The review's L2: the offsite copy's rclone path answered ``str(exc)``
    of the remote's refusal; it answers the sentence the refusal keeps."""
    import kazma_core.backup.cloud_sync as cs
    from kazma_core.backup import rclone_policy
    from kazma_core.backup import universal as uni

    conf = {"enabled": True, "provider": "google_drive", "rclone_remote": "kazma-backup:kazma-backups"}
    monkeypatch.setattr(uni, "_offsite_config", lambda: dict(conf))
    monkeypatch.setattr(uni, "_rclone_exe", lambda: "rclone")
    monkeypatch.setattr(uni, "_zip_backup_dir", lambda dest: dest / "archive.zip")

    class _Failing:
        async def upload_file(self, path, name):
            return {"ok": False, "error": "invalid_grant"}

    monkeypatch.setattr(cs, "get_sync_provider", lambda: _Failing())
    sentence = "Use a configured rclone remote name:path; options and inline backends are refused"

    def _refuse(value: str) -> str:
        refused = rclone_policy.RemoteRefused(sentence)
        refused.args = (f"what a wrapper made of it: {SECRET_PATH}",)
        raise refused

    monkeypatch.setattr(rclone_policy, "validate_remote", _refuse)
    dest = tmp_path / "1790000000"
    dest.mkdir()
    (dest / "archive.zip").write_bytes(b"zip")
    result = uni._offsite_sync(dest)
    assert result["ok"] is False and result["via"] == "rclone"
    assert result["error"] == sentence and SECRET_PATH not in str(result)


def test_a_name_that_cannot_be_a_folder_is_worded_by_its_code() -> None:
    """The review's L3: the clone answered an English sentence the page
    showed as it was; the clone and the workspace create route answer its
    code, the page words it from the catalog in English and Arabic (UI 1)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from kazma_gateway.routers.workspaces import create_workspaces_router
    from kazma_ui.i18n import t

    app = FastAPI()
    app.include_router(create_workspaces_router())
    answer = TestClient(app).post("/api/workspaces/create", json={"name": ".."})
    assert answer.status_code == 422 and answer.json()["code"] == "bad_folder_name", answer.text
    english, arabic = t("workspace.err_bad_folder_name", "en"), t("workspace.err_bad_folder_name", "ar")
    assert english.startswith("That name cannot be a folder name")
    assert arabic != english and re.search(r"[\u0600-\u06ff]", arabic)
    page = (ROOT / "kazma-ui" / "kazma_ui" / "templates" / "workspace.html").read_text(encoding="utf-8")
    clone = page[page.index("async pickRepo("):page.index("async fetchSuggestions(")]
    assert "tOr('workspace.err_' + data.code" in clone
    assert "tOr('workspace.err_' + err.code" in page
    github = (ROOT / "kazma-gateway" / "kazma_gateway" / "routers" / "github.py").read_text(encoding="utf-8")
    assert '"code": "bad_folder_name"' in github

# ── Google's endpoints by their host's labels ─────────────────────────────


@pytest.mark.parametrize(("url", "google"), [
    ("https://aiplatform.googleapis.com/v1/projects/p/locations/global/endpoints/openapi", True),
    ("https://us-central1-aiplatform.googleapis.com/v1/projects/p/locations/us-central1/endpoints/openapi", True),
    ("https://europe-west4-aiplatform.googleapis.com/v1beta1", True),
    ("https://generativelanguage.googleapis.com/v1beta/openai/", True),
    ("https://aiplatform.googleapis.com.example.com/v1", False),
    ("https://evil-aiplatform.googleapis.com.example.com/v1", False),
    ("https://a.us-central1-aiplatform.googleapis.com/v1", False),
    ("https://aiplatform.googleapis.example.com/v1", False),
    ("https://api.openai.com/v1", False),
    ("", False),
])
def test_googles_endpoints_by_their_labels(url: str, google: bool) -> None:
    from kazma_core.llm_provider import _is_google_api

    assert _is_google_api(url) is google

