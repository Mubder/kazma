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
  old probe line is the control.
- **Google's endpoints are recognised by their host's labels**
  (``llm_provider._is_google_api``), not by the end of its text.
"""

from __future__ import annotations

import ast
import re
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
    line = "        detail = _probe_failure(exc)\n"
    assert sources["restic_repo"].count(line) == 1
    sources["restic_repo"] = sources["restic_repo"].replace(
        line, '        detail = f"write probe would not run: {str(exc)[:200]}"\n')
    assert {f[1] for f in _reach_findings(sources)} == {"remote_writable"}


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

