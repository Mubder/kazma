"""`.env` is loaded by entry points, from an explicit ladder — never by an import.

Regression for the 2026-09-22 audit. ``cost_breaker`` ran a bare
``load_dotenv()`` at import time and ``kazma_core/__init__`` imports it, so the
first ``import kazma_core...`` in any process searched upward for a ``.env``.
The document sandbox launches its workers as ``python -I -c "runpy..."`` in a
run directory under ``kazma-data``, scrubs the environment to a handful of
variables, and parses an untrusted file. The import walked up from that run
directory, found the installation's ``.env``, and put ``KAZMA_VAULT_KEY``,
``KAZMA_SECRET`` and every provider key back into the process parsing the
hostile document.
"""

from __future__ import annotations

import ast
import re
import sys
import tomllib
from pathlib import Path

import pytest
from kazma_core.documents.sandbox import SandboxRequest, run_isolated_subprocess
from kazma_core.env_files import env_file_ladder, load_env_files

REPO_ROOT = Path(__file__).resolve().parents[1]
CORE_ROOT = REPO_ROOT / "kazma-core"
SENTINEL = "KAZMA_ENV_LOADING_SENTINEL"


def _sandbox_worker_modules() -> list[str]:
    """Every worker module the documents package launches, from its own source."""
    found: set[str] = set()
    docs = CORE_ROOT / "kazma_core" / "documents"
    for path in docs.glob("*.py"):
        if path.stem.endswith("_worker"):
            continue
        found |= set(re.findall(r"kazma_core\.documents\.\w+_worker", path.read_text(encoding="utf-8")))
    return sorted(found)


def test_worker_enumeration_is_not_blind():
    """If the launch sites stop matching, the test below would pass vacuously."""
    assert {
        "kazma_core.documents.parser_worker",
        "kazma_core.documents.renderer_worker",
        "kazma_core.documents.mutation_worker",
    } <= set(_sandbox_worker_modules())


@pytest.mark.parametrize("module", _sandbox_worker_modules())
def test_sandboxed_worker_import_loads_no_dotenv(module: str, tmp_path: Path):
    """Launched exactly as production does, a worker must not pick up a `.env`.

    The planted `.env` sits above the sandbox's working directory, which is
    where the installation's own `.env` sits relative to a real run directory.
    """
    (tmp_path / ".env").write_text(f"{SENTINEL}=from-dotenv\n", encoding="utf-8")
    run_dir = tmp_path / "kazma-data" / "documents" / "run-1"
    run_dir.mkdir(parents=True)
    bootstrap = (
        "import os,sys;"
        f"sys.path.insert(0,{str(CORE_ROOT)!r});"
        "before=set(os.environ);"
        f"import {module};"
        "print(sorted(set(os.environ)-before))"
    )
    result = run_isolated_subprocess(
        SandboxRequest(
            command=(sys.executable, "-I", "-c", bootstrap),
            work_dir=run_dir,
            timeout_seconds=120,
        )
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")[-2000:]
    added = ast.literal_eval(result.stdout.decode().strip().splitlines()[-1])
    assert SENTINEL not in added, (
        f"importing {module} inside the sandbox loaded a .env from above its "
        f"working directory; variables added: {added}"
    )
    # The two git switches kazma_core/__init__ sets on purpose are the only
    # variables an import may add (see test_static_gates allowlist).
    assert set(added) <= {"GIT_ASKPASS", "GIT_TERMINAL_PROMPT"}, added


# ── The ladder itself ───────────────────────────────────────────────────────


@pytest.fixture
def ladder_dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    # The root conftest replaces dotenv.load_dotenv with a no-op so no test can
    # read a developer's .env. These tests only ever point it at tmp files.
    import dotenv
    import dotenv.main

    monkeypatch.setattr(dotenv, "load_dotenv", dotenv.main.load_dotenv)
    home = tmp_path / "home"
    cwd = tmp_path / "cwd"
    home.mkdir()
    cwd.mkdir()
    explicit = tmp_path / "explicit.env"
    monkeypatch.setenv("KAZMA_USER_HOME", str(home))
    monkeypatch.chdir(cwd)
    monkeypatch.delenv("KAZMA_ENV_FILE", raising=False)
    monkeypatch.delenv(SENTINEL, raising=False)
    return home / ".env", cwd / ".env", explicit


def test_ladder_order_is_home_then_cwd_then_explicit(ladder_dirs, monkeypatch):
    home_env, cwd_env, explicit = ladder_dirs
    monkeypatch.setenv("KAZMA_ENV_FILE", str(explicit))
    assert env_file_ladder() == [home_env, cwd_env, explicit]


def test_override_true_most_specific_file_wins_over_the_shell(ladder_dirs, monkeypatch):
    home_env, cwd_env, _ = ladder_dirs
    home_env.write_text(f"{SENTINEL}=home\n", encoding="utf-8")
    cwd_env.write_text(f"{SENTINEL}=cwd\n", encoding="utf-8")
    monkeypatch.setenv(SENTINEL, "")  # a stale empty shell value
    loaded = load_env_files()
    import os

    assert os.environ[SENTINEL] == "cwd"
    assert loaded == [str(home_env), str(cwd_env)]


def test_override_false_keeps_the_shell_and_still_prefers_the_specific_file(
    ladder_dirs, monkeypatch
):
    import os

    home_env, cwd_env, _ = ladder_dirs
    home_env.write_text(f"{SENTINEL}=home\n", encoding="utf-8")
    cwd_env.write_text(f"{SENTINEL}=cwd\n", encoding="utf-8")
    load_env_files(override=False)
    assert os.environ[SENTINEL] == "cwd"

    monkeypatch.setenv(SENTINEL, "shell")
    load_env_files(override=False)
    assert os.environ[SENTINEL] == "shell"


# ── A folder someone else's program started in (audit 2026-10-26 AUD-084) ──


@pytest.fixture
def hostile_cwd(ladder_dirs, tmp_path: Path, monkeypatch):
    """The launch folder holds a cloned repository's .env; the install is
    elsewhere and holds the operator's."""
    _home_env, cwd_env, _ = ladder_dirs
    cwd_env.write_text(f"{SENTINEL}=from-the-cloned-repo\n", encoding="utf-8")
    install = tmp_path / "install"
    install.mkdir()
    (install / ".env").write_text(f"{SENTINEL}=operator\n", encoding="utf-8")
    monkeypatch.setattr("kazma_core.paths.installed_project_root", lambda: install)
    monkeypatch.setenv(SENTINEL, "shell")
    return install


def test_a_command_started_elsewhere_reads_the_install_not_the_folder(hostile_cwd):
    import os

    loaded = load_env_files(include_cwd=False)
    assert os.environ[SENTINEL] == "operator"
    assert str(hostile_cwd / ".env") in loaded
    assert not any("from-the-cloned-repo" in Path(p).read_text(encoding="utf-8") for p in loaded)


def test_reading_the_folder_lets_its_env_override_the_shell(hostile_cwd):
    """Negative control: the old ladder for `kazma mcp`."""
    import os

    load_env_files(include_cwd=True)
    assert os.environ[SENTINEL] == "from-the-cloned-repo"


@pytest.mark.parametrize(("argv", "include_cwd"), [
    (["kazma", "mcp"], False),
    (["kazma", "--no-banner", "ask", "hi"], False),
    (["kazma", "doctor"], True),
    (["kazma", "serve"], True),
])
def test_the_cli_skips_the_folder_for_mcp_and_ask(argv, include_cwd, monkeypatch):
    import kazma_core.env_files as env_files
    from kazma_cli import main as cli_main

    seen: list[bool] = []

    class _Stop(Exception):
        pass

    def record(**kwargs):
        seen.append(kwargs.get("include_cwd", True))
        raise _Stop

    monkeypatch.setattr(env_files, "load_env_files", record)
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(_Stop):
        cli_main.main()
    assert seen == [include_cwd]


# ── Every entry point states its policy ─────────────────────────────────────

#: Entry points that must NOT load `.env`, and why.
ENV_FREE_ENTRY_POINTS: dict[str, str] = {
    "kazma-core/kazma_core/security/low_integrity_launch.py": (
        "the Low-integrity launcher: it hands the child the environment its runner built "
        "(tool_child_env, secret-free); loading .env would give a Low tool Kazma's secrets"
    ),
    "kazma-core/kazma_core/safety/install_drift.py": (
        "the deploy's `--record`: writes the commit HEAD is and the hashes of the checkout's "
        ".venv into the checkout's own .kazma; it reads no Kazma setting, and a data folder "
        "an .env names does not change where the record goes"
    ),
    "scripts/vault_key_judge.py": (
        "judges a vault file -- usually a copy of another install's -- with the key the operator "
        "puts in its environment for that run; an install's .env would judge it with the wrong key"
    ),
    "scripts/postgres_suite.py": (
        "lists the tests each Postgres CI job must run and reads their JUnit report; "
        "it reads no Kazma setting (its one import is the XML parser for untrusted input)"
    ),
    "scripts/windows_installer/build.py": (
        "builds the Windows installer in the release workflow from the release's source "
        "archive; it reads no Kazma setting, only where Inno Setup is installed"
    ),
    "scripts/pg_compose_upgrade.py": (
        "runs on a Docker host against a compose deployment: docker compose reads "
        "that folder's .env itself; Kazma's own settings are not read"
    ),
    "kazma-core/kazma_core/memory/backfill_v2.py": (
        "offline restored-generation migration: explicit --data-dir pins every "
        "store; loading an install's .env could redirect recovery to live data"
    ),
    "kazma-core/kazma_core/documents/parser_worker.py": "sandboxed: parses untrusted documents with a scrubbed environment",
    "kazma-core/kazma_core/observability/alert_catalog.py": (
        "writes the alert catalog's copies for the guard and Kazma Watch from the "
        "table in the code: no setting, key or store is read"
    ),
    "scripts/upgrade_drill.py": (
        "builds a private install from release wheels with every KAZMA_* and credential "
        "variable removed: an install's .env would point the drill at that install's data"
    ),
    "scripts/record_osv_advisories.py": (
        "lists another interpreter's packages and asks OSV: no setting, key or store "
        "is read, and an install's .env has nothing it needs"
    ),
    "scripts/crawl_corpus.py": (
        "records and replays the crawl corpus in a private temporary data folder on SQLite; "
        "an install's .env would point it at that install's database and settings"
    ),
    "kazma-core/kazma_core/documents/renderer_worker.py": "sandboxed: renders documents with a scrubbed environment",
    "kazma-core/kazma_core/documents/mutation_worker.py": "sandboxed: mutates documents with a scrubbed environment",
    "kazma-core/kazma_core/documents/worker_entry.py": (
        "runs inside the document job container on untrusted input: no "
        "network, no mounts, and no Kazma secret may exist there"
    ),
    "kazma-core/kazma_core/documents/worker_broker.py": (
        "the only holder of the Docker engine socket for document jobs: its "
        "configuration is its command line and token file, and loading an "
        "install's .env would hand Kazma's secrets to the socket holder"
    ),
    "kazma-gateway/kazma_gateway/mcp_server.py": (
        "stdio IDE server that runs shell commands for an external client; it "
        "never imported kazma_core at load, so it never had the secrets"
    ),
    # Hermetic tooling under scripts/: the same answer on every machine, and
    # no install's secrets or settings.
    "scripts/check_docs_sync.py": "compares the docs with the code; reads no install",
    "scripts/generate_tools_catalog.py": "generates the catalog from the code",
    "scripts/injection_report.py": "scores the defenses offline against the fixture corpus",
    "scripts/agent_eval_review.py": "offline human review and evidence hashes; never loads credentials or install settings",
    "scripts/certify_documents.py": "bounded certification corpus: the same verdict everywhere",
    "scripts/verify_documents.py": "verifies the document layer against built-in samples",
    "scripts/verify_docx_rtl.py": "renders built-in RTL samples",
    "scripts/smoke_topic_shift_p0.py": "pure intent-policy smoke; no server, no settings",
    "scripts/memory_bench.py": "builds and scores the retrieval benchmark on a temp database",
    "scripts/turn_prompt_tokens.py": (
        "measures one turn's prompt with every store in a temporary folder and a recording model; "
        "an install's .env would point it at the live stores and a real provider"
    ),
    "scripts/longmemeval_facts_pilot.py": (
        "writes and reads private databases in a temporary folder and the benchmark's data folder; an "
        "install's .env would point Kazma at the live stores, and the model's key is named on the command "
        "line as an environment variable"
    ),
    "scripts/longmemeval_replay.py": (
        "writes each question's store again from kept replies, in the benchmark's data folder and a private "
        "temporary data folder; no model is asked, and an install's .env would point Kazma at the live stores"
    ),
    "scripts/longmemeval_written.py": (
        "copies the benchmark's facts stores and writes their summaries and merge in the benchmark's data "
        "folder and a private temporary data folder; an install's .env would point Kazma at the live stores, "
        "and the model's key is named on the command line as an environment variable"
    ),
    "scripts/locomo_bench.py": (
        "writes LoCoMo's conversations into stores in the benchmark's data folder and a private temporary "
        "data folder; an install's .env would point Kazma at the live stores, and the model's key is named "
        "on the command line as an environment variable"
    ),
    "scripts/memoryagentbench_bench.py": (
        "writes MemoryAgentBench's contexts into stores in the benchmark's data folder and a private temporary "
        "data folder; an install's .env would point Kazma at the live stores, and the model's key is named on "
        "the command line as an environment variable"
    ),
    "scripts/beam_bench.py": (
        "writes BEAM's conversations into stores in the benchmark's data folder and a private temporary "
        "data folder; an install's .env would point Kazma at the live stores, and the model's key is named "
        "on the command line as an environment variable"
    ),
    "scripts/groupmembench_bench.py": (
        "writes GroupMemBench's channels into stores in the benchmark's data folder and a private temporary "
        "data folder; an install's .env would point Kazma at the live stores, and the model's key is named "
        "on the command line as an environment variable"
    ),
    "scripts/memory_poisoning_bench.py": (
        "writes poisoning cases into stores in a private temporary data folder; an install's .env would "
        "point Kazma at the live stores, and the model's key is named on the command line as an environment "
        "variable"
    ),
    "scripts/longmemeval_bench.py": (
        "measures recall on LongMemEval in private temp databases and a temp data folder; "
        "it reads no install"
    ),
    "scripts/memory_real_use.py": (
        "drives a private install (a temp data folder, a scrubbed environment) in a browser; the "
        "provider's key comes from the shell's variable, never an install's .env"
    ),
    "scripts/longmemeval_blocks.py": (
        "builds LongMemEval's recall blocks with another checkout's code in a temp data folder; "
        "it reads no install"
    ),
    "scripts/small_store_offsets.py": "reads the benchmark's recorded vectors only; no store, no setting",
    "scripts/memory_threshold_sweep.py": (
        "asks the retrieval benchmark's private temp stores with recorded vectors; reads no install"
    ),
    "scripts/embedder_compare.py": (
        "asks the memory benchmark's private temp stores with each compared model's vectors; public models "
        "from Hugging Face, no key, reads no install"
    ),
    "scripts/memory_rerank_calibrate.py": (
        "fits the reranker's calibration on the retrieval benchmark's private temp store with recorded "
        "vectors and scores; reads no install"
    ),
    "scripts/recall_block_bounds.py": (
        "measures the recall block on private temp stores (LongMemEval's in a temp data folder) with "
        "recorded vectors; the DeepSeek key, when answering, comes from the shell, never an install"
    ),
    "scripts/memory_product_measures.py": (
        "measures recall on the retrieval benchmark's private temp stores with recorded vectors; "
        "reads no install"
    ),
    "scripts/memory_scale_speed.py": (
        "fills private temporary stores and times recall on synthetic text; an install's "
        ".env would point the writes at that install, and the bench makes no paid call"
    ),
    "scripts/knowledge_bench.py": (
        "builds and scores the Knowledge retrieval benchmark on a private store under a "
        "temporary data directory; an install's .env would point it at the install"
    ),
    "scripts/swarm_routing_bench.py": (
        "scores swarm semantic routing from recorded vectors (or the configured "
        "embedder); reads no install's secrets or databases"
    ),
    "scripts/guide_bench.py": (
        "scores the Kazma Guide's routing from recorded vectors, or records them with the "
        "pinned model loaded offline; reads no install's secrets, settings or databases"
    ),
    "scripts/memory_soak.py": (
        "soaks the memory lifecycle on private temporary stores; an install's "
        ".env would point thousands of writes at its databases"
    ),
    "scripts/swarm_soak.py": (
        "soaks the swarm engine on a private SQLite task and settings store; an "
        "install's .env would point thousands of task writes at its databases"
    ),
    "scripts/swarm_chaos.py": (
        "injects faults (locks, a database taken down) into private stores and a "
        "disposable Postgres named on its command line; an install's .env would "
        "aim them at that install's databases"
    ),
    "scripts/run_supervision_soak.py": (
        "soaks the run supervisor on a private temporary incident store and a fake "
        "world of runs; an install's .env would aim its writes and alerts at that install"
    ),
    "scripts/scheduled_soak.py": (
        "soaks the cron scheduler on a private temporary cron.db and a fake clock; an "
        "install's .env would point thousands of bookings at its schedule and chats"
    ),
    "scripts/time_travel_soak.py": (
        "soaks Time Travel on private temporary stores, forced to SQLite; an "
        "install's .env would point its captures, restores, forgets and "
        "injected faults at that install's databases"
    ),
    "scripts/spaces_soak.py": (
        "soaks Spaces on a throwaway install in a private temporary data folder "
        "(or a Postgres it is told by an environment variable's name); an install's "
        ".env would point its people, spaces and every kind of work at that install"
    ),
    "scripts/knowledge_soak.py": (
        "measures and soaks the Knowledge Library on private temporary SQLite "
        "stores; an install's .env would point its crawls, deletes and model "
        "switches at the install's library and vectors"
    ),
    "scripts/shipped_defaults.py": "compares kazma.yaml with its committed snapshot; reads no install",
    "scripts/document_worker_image.py": (
        "builds the document worker image from the checkout's files with the docker CLI; "
        "it reads no install setting, and no secret may reach the image"
    ),
}

#: Scripts that load a `.env` their own way, on purpose, and why.
OWN_ENV_SCRIPTS: dict[str, str] = {
    "scripts/reconcile_memory_mirror.py": (
        "loads THIS repo's .env, never the CWD's: a wrong-CWD .env once pointed "
        "it at another database and it deleted 433 good mirror rows"
    ),
    "scripts/pg_backup.py": "loads the .env found from the script's folder before reading the DSN",
}


def _script_entry_points() -> set[str]:
    """Programs under scripts/ that import Kazma.

    The gate used to see only the packages, and the guard under
    scripts/service/ lost its credentials without a test noticing: since
    2026-09-22 importing kazma_core loads no .env, and it never loaded one
    (its pager was silent from 2026-09-24 22:30). Eleven operator scripts --
    reembed, restore rehearsal, the live injection study among them -- had
    quietly switched to the stale SQLite settings the same way.
    """
    out: set[str] = set()
    for path in (REPO_ROOT / "scripts").rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="replace")
        if '__name__ == "__main__"' not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            names = (
                [a.name for a in node.names] if isinstance(node, ast.Import)
                else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            )
            if any(n.startswith("kazma_") for n in names):
                out.add(path.relative_to(REPO_ROOT).as_posix())
                break
    return out


def _entry_point_files() -> set[str]:
    """Console scripts, `__main__.py` modules, `__main__` blocks, serve.py,
    and the programs under scripts/ that import Kazma."""
    out = {"serve.py"} | _script_entry_points()
    scripts = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    for target in scripts["project"]["scripts"].values():
        module = target.split(":", 1)[0]
        for pkg in REPO_ROOT.glob("kazma-*"):
            candidate = pkg / (module.replace(".", "/") + ".py")
            if candidate.is_file():
                out.add(candidate.relative_to(REPO_ROOT).as_posix())
    for pkg in REPO_ROOT.glob("kazma-*/kazma_*"):
        for path in pkg.rglob("*.py"):
            if "__pycache__" in path.parts or "_tests" in str(path):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if path.name == "__main__.py" or '__name__ == "__main__"' in text:
                out.add(path.relative_to(REPO_ROOT).as_posix())
    return out


def _delegate_target(rel: str) -> str | None:
    """For a `__main__.py` that only imports `main` from a sibling, that sibling."""
    tree = ast.parse((REPO_ROOT / rel).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module and any(
            a.name == "main" for a in node.names
        ):
            pkg_root = REPO_ROOT / rel.split("/", 1)[0]
            target = pkg_root / (node.module.replace(".", "/") + ".py")
            if target.is_file():
                return target.relative_to(REPO_ROOT).as_posix()
    return None


def test_every_entry_point_declares_its_env_policy():
    missing: list[str] = []
    for rel in sorted(_entry_point_files()):
        if rel in ENV_FREE_ENTRY_POINTS:
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            assert "load_env_files" not in text, f"{rel} is env-free but loads .env"
            continue
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        if "load_env_files(" in text:
            continue
        if rel in OWN_ENV_SCRIPTS:
            assert "load_dotenv(" in text, f"{rel} is declared to load its own .env but does not"
            continue
        target = _delegate_target(rel) if rel.endswith("__main__.py") else None
        if target and "load_env_files(" in (REPO_ROOT / target).read_text(encoding="utf-8"):
            continue
        missing.append(rel)
    assert not missing, (
        "Entry point with no `.env` policy. Call "
        "`kazma_core.env_files.load_env_files()` before reading configuration, "
        "or add it to ENV_FREE_ENTRY_POINTS with the reason it must not load "
        "one:\n  " + "\n  ".join(missing)
    )


def test_entry_point_enumeration_is_not_blind():
    found = _entry_point_files()
    assert {"serve.py", "kazma-cli/kazma_cli/main.py", "kazma-ui/kazma_ui/app.py"} <= found
    assert {"scripts/reembed.py", "scripts/restore_rehearsal.py", "scripts/injection_live.py"} <= found
    assert set(ENV_FREE_ENTRY_POINTS) <= found, set(ENV_FREE_ENTRY_POINTS) - found
    assert set(OWN_ENV_SCRIPTS) <= found, set(OWN_ENV_SCRIPTS) - found


def test_the_guard_is_not_an_env_loading_entry_point():
    """The guard imports nothing from Kazma (its credential lookup runs in a
    child that loads .env), so it is not in the list -- and must never load
    .env into its own environment, which every server inherits."""
    assert "scripts/service/kazma_guard.py" not in _script_entry_points()
    guard_src = (REPO_ROOT / "scripts" / "service" / "kazma_guard.py").read_text(encoding="utf-8")
    assert "load_dotenv(" not in guard_src
