# Contributing to Kazma

Thank you for your interest in contributing to Kazma! This guide covers everything you need to get started.

## Table of Contents

- [Quick Start](#quick-start)
- [Development Setup](#development-setup)
- [Project Structure](#project-structure)
- [Code Style](#code-style)
- [Testing](#testing)
- [Skill Development](#skill-development)
- [Security Policy](#security-policy)
- [How to write a CHANGELOG entry](#how-to-write-a-changelog-entry)
- [Pull Request Process](#pull-request-process)

---

## Quick Start

```bash
# 1. Fork the repository on GitHub, then clone your fork
git clone https://github.com/<your-username>/kazma.git
cd kazma

# 2. Create a feature branch
git checkout -b feature/my-new-feature

# 3. Install dependencies (Python 3.11+ required)
#    Lighter: uv sync --inexact --extra rag --extra dev --extra tui --extra postgres
uv sync --all-extras

# 4. Activate the git hooks (once per clone — they do not fire until you do)
uv run pre-commit install

# 5. Optional full local suite
uv run python scripts/fast_test.py

# 6. Make your changes, commit, push, and open a PR
```

## Development Setup

### Prerequisites

| Tool    | Version | Install                                      |
|---------|---------|----------------------------------------------|
| Python  | 3.11+   | [python.org](https://python.org)             |
| uv      | 0.13.6+ | [astral.sh/uv](https://docs.astral.sh/uv/) |
| Git     | 2.30+   | System package manager                       |

### Installing Dependencies

Kazma uses **uv** as the package manager (not pip or Poetry). There is no
`[cli]` extra — `kazma-cli` is part of the wheel. Bootstrap scripts
(`setup.cmd`, which runs `setup.ps1`, on Windows / `setup.sh`) install Express,
Full or Custom (`kazma setup install`).

```bash
# A lighter set, by hand
uv sync --inexact --extra rag --extra dev --extra tui --extra postgres

# Everything (torch, Playwright, WeasyPrint, Temporal, …)
uv sync --all-extras

# Upgrade all dependencies
uv lock --upgrade
uv sync --all-extras
```

### Pre-commit Hooks

`pre-commit` ships in the `dev` extra, but the hooks are **inert until you
install them into your clone** — a fresh clone commits with no checks:

```bash
uv run pre-commit install
```

### Three-tier verification

During edits, run `python scripts/wt_pytest.py <test_file>` in any checkout.

1. **Every commit (under 10 seconds)** checks staged Python with Ruff,
   parses staged JavaScript and checks changes to the agent guide.
2. **Before handoff or branch push (target 60–90 seconds)** run
   `python scripts/prepush.py` for affected tests and Ruff, plus every
   matching [path escalation](docs/agents/testing-2-full-suite.md#path-filter-escalation-table).
   Fast checks in separate worktrees run concurrently. Push-disabled builders stop here.
3. **Before merge** the integrator pushes a branch and opens a PR to `main`.
   Required GitHub CI checks must pass. Agents may never push directly to `main`.

### Environment Variables

Copy `kazma.yaml` to `kazma.local.yaml` for local overrides (git-ignored). Environment variables take precedence over YAML config.

```bash
# Optional: set your preferred model
export KAZMA_MODEL="gpt-4o"

# Optional: enable connectors
export TELEGRAM_BOT_TOKEN="your-token"
export DISCORD_BOT_TOKEN="your-token"
```

## Project Structure

```
kazma/
├── kazma-core/            Core agent loop, tools, policy engine
│   └── kazma_core/
│       ├── agent/         ReAct loop via LangGraph (KazmaAgent, graph builder)
│       ├── ide/           Transport-agnostic coding backend (env_context, service, workspace_scope)
│       ├── swarm/         Swarm engine, reliability, autoscaler
│       ├── hub/           Skill manifest, registry, validator
│       ├── security/      Linter, certification, audit trail
│       └── ...
├── kazma-skills/          YAML manifests wrapping MCP tools
├── kazma-gateway/         Telegram, Discord, Slack adapters + agent handler
├── kazma-ui/              FastAPI + HTMX dashboard (Arabic RTL)
├── kazma-cli/             CLI entry points
├── kazma-tui/             Textual TUI dashboard
├── examples/              Example custom skills (ALMuhalAB)
├── tests/                 pytest + integration tests
├── docs/                  Documentation
├── kazma.yaml             Main configuration
└── pyproject.toml         Project metadata and tool config
```

### Key Design Decisions

- **Storage**: sqlite-vec on one node; **pgvector** when `KAZMA_DATABASE_URL` is set (`KAZMA_PGVECTOR=0` keeps local). Do not grow Chroma as production memory.
- **Entry point**: `kazma-core/kazma_core/agent/__init__.py` (exports `KazmaAgent`, `AgentConfig`, `load_config`) plus `kazma-core/kazma_core/agent_runner.py` (`run_agent()`) — ReAct loop via LangGraph state machine
- **IDE subsystem** (v0.5.0): `kazma-core/kazma_core/ide/` (`env_context.py`, `service.py`, `workspace_scope.py`) is a transport-agnostic coding backend powering the Web IDE page (`/ide`) and the TUI editor, with cross-platform `/ide` commands.
- **Pluggable embeddings** (v0.5.0): `kazma-core/kazma_core/swarm/memory/embedder.py` lets memory/RAG use local `sentence-transformers` or any OpenAI-compatible `/embeddings` endpoint (NVIDIA NIM/NeMo Retriever, etc.), configured under `memory.embedding` in `kazma.yaml`.
- **Config**: YAML-based (`kazma.yaml`) at project root
- **Observability**: OpenTelemetry + Langfuse tracing
- **Interface**: Arabic RTL dashboard via FastAPI + HTMX
- **Package manager**: uv (not pip/poetry)

## Code Style

### Formatting and Linting

Kazma uses **Ruff** for both linting and formatting:

```bash
# Run the blocking package checks
python scripts/prepush.py --only ruff
```

Ruff checks syntax, undefined names, unused locals, duplicate keys and set items, mutable ContextVar defaults, dangling tasks and bidirectional controls.

### Configuration

From `pyproject.toml`:

```toml
[tool.ruff]
target-version = "py311"
line-length = 120
```

### Type Hints

Type hints are **required** for all public APIs:

```python
def get_arabic_prompt(self, tool_name: str) -> str:
    """Get the Arabic prompt chain for a tool."""
    ...
```

### Docstrings

All public APIs must have docstrings. We use Google-style docstrings:

```python
def validate(self, skill_path: Path) -> ValidationResult:
    """Run all checks on a skill directory.

    Aggregates results from manifest, entry point, permissions,
    MCP servers, and security scans into a single ValidationResult.

    Args:
        skill_path: Path to the skill directory.

    Returns:
        ValidationResult with passed/errors/warnings/score.
    """
    ...
```

### Naming Conventions

| Element         | Convention          | Example                    |
|-----------------|---------------------|----------------------------|
| Modules         | snake_case          | `manifest_schema.py`       |
| Classes         | PascalCase          | `SkillValidator`           |
| Functions       | snake_case          | `validate_entry_point`     |
| Constants       | SCREAMING_SNAKE_CASE| `_ALLOWED_PERMISSIONS`     |
| Private attrs   | _leading_underscore | `self._path`               |

## Testing

### Running Tests

```bash
# One test file
python scripts/wt_pytest.py tests/test_hub_manifest.py

# Optional full local suite
uv run python scripts/fast_test.py

# GitHub Actions measures coverage daily on Codecov.
```

### Test Structure

```
tests/
├── conftest.py                 Shared fixtures
├── test_hub_manifest.py        Manifest schema validation
├── test_hub_validator.py       Skill validator tests
├── test_permissions.py         Permission manager tests
├── test_rbac.py                RBAC tests
├── …                           Flat modules for unit, integration, security and CLI tests
├── unit/                       Unit tests
├── integration/                Integration tests
└── e2e/                        End-to-end graph/turn tests (run in CI)
loadtests/                      Load tests (repo root, separate from tests/)
```

### Testing Requirements

- **Framework**: pytest with pytest-asyncio for async tests
- Write async tests as `async def test_...`. Pytest uses automatic asyncio mode.
- GitHub Actions runs the full suite on pull requests.

### Writing Tests

Follow the existing patterns:

```python
"""Tests for MyNewFeature."""

from __future__ import annotations

import pytest
from kazma_core.my_module import MyFeature


class TestMyFeature:
    async def test_basic_functionality(self, tmp_path):
        """Test that basic functionality works."""
        feature = MyFeature(tmp_path)
        result = await feature.do_something()
        assert result.success is True

    async def test_edge_case(self, tmp_path):
        """Test edge case handling."""
        feature = MyFeature(tmp_path)
        with pytest.raises(ValueError):
            await feature.do_something(bad_input=True)
```

### Test Categories

| Category     | Location          | Purpose                          |
|-------------|-------------------|----------------------------------|
| Unit        | `tests/`          | Single-function tests            |
| Integration | `tests/integration/` | Multi-module interactions     |
| Security    | `tests/`          | Permission, auth, sandbox tests  |
| CLI         | `tests/`          | CLI command parsing and behavior |

### CLI Testing

The `kazma` CLI (`kazma-cli/kazma_cli/`) is tested alongside the rest of the
suite. When adding or changing a CLI command (core, gateway, swarm, hub,
project, or docs), add a test that exercises the command path. Tests typically
invoke the CLI handler directly or via `subprocess` and assert on exit code and
output. Keep the `completions.py` `SUBCMDS` list in sync with the available
commands so shell tab-completion stays accurate.

## Skill Development

Skills are the extension mechanism for Kazma. Each skill is a directory with a `skill_manifest.yaml` and Python code.

### Creating a Skill

```
my-skill/
├── skill_manifest.yaml    # Required: skill metadata
├── main.py                # Entry point (if specified in manifest)
└── ...
```

### Minimal Manifest

```yaml
name: my-skill
version: 1.0.0
description: "A brief description of what this skill does"
author: "Your Name"
license: MIT
```

### Full Manifest Example

```yaml
name: my-skill
version: 1.0.0
description: "A fully-specified example skill"
author: "Your Name"
license: Apache-2.0

capabilities:
  - data-processing
  - api-integration

dependencies:
  core: ">=0.1.0"
  optional:
    - numpy
    - pandas

mcp_servers:
  - name: my-api-server
    type: stdio
    command: ["python", "-m", "my_api_server"]

permissions:
  required:
    - file_read
    - network_outbound
  optional:
    - database_read

entry_point: main
config_schema:
  type: object
  properties:
    api_key:
      type: string
      description: "API key for external service"

min_core_version: "0.6.1"
tags:
  - data
  - example

homepage: "https://example.com/my-skill"
repository: "https://github.com/example/my-skill"
```

For the full manifest specification, see [docs/docs/skill-development/skill-manifest.md](docs/docs/skill-development/skill-manifest.md).

### Validating Your Skill

Use the Kazma Hub validator to check your skill before submitting:

```python
from pathlib import Path
from kazma_core.hub.validator import SkillValidator

validator = SkillValidator()
result = await validator.validate(Path("my-skill/"))

if result.passed:
    print(f"Skill passed with score: {result.score}/100")
else:
    for error in result.errors:
        print(f"ERROR: {error}")
    for warning in result.warnings:
        print(f"WARNING: {warning}")
```

### Security Checks

The validator automatically scans for:
- `eval()` and `exec()` calls
- `os.system()` usage
- `__import__` dynamic imports
- Hardcoded secrets (API keys, passwords, tokens)

Each issue deducts from the security score (0-100).

## Security Policy

### Reporting Vulnerabilities

If you discover a security vulnerability, please report it responsibly.
**Canonical policy:** repository root [`SECURITY.md`](SECURITY.md) (in Arabic,
[`SECURITY.ar.md`](SECURITY.ar.md)).

1. **Do NOT** open a public GitHub issue
2. Use GitHub's private form first
   ([Report a vulnerability](https://github.com/KazmaAI/kazma/security/advisories/new));
   write to **admin@kazma.ai** if you cannot use GitHub
3. Include: description, steps to reproduce, potential impact, affected version
4. Public disclosure is agreed with the reporter, at most 90 days after the
   report; an advisory is published only once the fix is released

There is **no paid bug bounty** at this time. Contact details are also published
in [`.well-known/security.txt`](.well-known/security.txt) (served at
`/.well-known/security.txt` on a running instance).

### Audit Trail

Kazma maintains an audit log of all skill installations, permission changes, and security events. The audit trail is stored in SQLite and can be queried for compliance.

### Kazma-Certified Skills

Skills that pass all validation checks receive a **Kazma-Certified** badge. The certification process:

1. Manifest validation (all required fields present)
2. Entry point verification (declared file exists)
3. Permission check (only known permissions used)
4. MCP server validation (valid types: `stdio`, `sse`, `streamable-http`)
5. Security scan (no dangerous patterns)

Certified skills are recorded in `kazma-skills/kazma_skills/certified_servers.yaml`.

### Division Isolation

Enterprise deployments use division-based sandboxing. Each division (e.g., `gas_oil`, `tourism`, `general_trading`) has its own allowed MCP servers and denied servers. See `kazma-permissions.yaml` for the configuration format.

## How to write a CHANGELOG entry

Add one file per change in `changelog.d/`, with a unique lowercase slug such
as `changelog.d/chat-reconnect.md`. Leave [CHANGELOG.md](CHANGELOG.md), the
README metrics, `METRICS.md` and the collection receipt to the refresh PR.
The website uses each new level-two heading as news.

```markdown
## Chat reconnects after a network interruption (2026-12-13)

**Chat** · Replies resume when the connection returns.

The conversation keeps the text that arrived before the interruption.
```

1. Give the change a unique heading in the form `## What changed (YYYY-MM-DD)`.
2. On a separate line, write `**Area** · One sentence explaining the change.`
   Choose Memory, Chat, Chat apps, Spaces, Documents, Research, Swarm, Security,
   Install, Web UI or Developer.
3. Add the details below. Keep exact quotes, measurements and exceptions.
   For long entries, use a `<details>` block with a short `<summary>` and a
   blank line before the Markdown inside.

The maintainer runs `python scripts/refresh_repository.py` in a clean branch
from main when the daily check reports pending entries or stale numbers.
The command groups committed entries by month, newest first, and orders ties
by filename. Review the generated files and fragment deletions together in
one PR. CI checks that the changelog matches the compiled entries exactly.
The release script can also insert its version entry below the title.

## Pull Request Process

### Before You Start

1. Check existing issues and PRs to avoid duplicate work
2. For large changes, open an issue first to discuss the approach
3. Fork the repository and create a feature branch from `main`

### Tests are part of every change

A change that adds or fixes behaviour comes with a test in the automated
suite that fails without the change, and a fix covers the whole class of the
bug, not one instance (`AGENTS.md` lists the gates that hold each rule). A
pull request without its test is not merged.

### Development Workflow

```bash
# 1. Create a feature branch
git checkout -b feature/my-new-feature

# 2. Make changes with tests (TDD encouraged)
# Write tests first, then implement

# 3. Stage changes for the commit hooks
git add -p

# 4. Commit with a clear message
git commit -m "feat: add my-new-feature with tests"

# 5. Apply the path escalations and run Tier 2 before a branch push
python scripts/prepush.py
git push origin feature/my-new-feature
```

### PR Requirements

- [ ] Required CI checks pass
- [ ] New code has tests
- [ ] Type hints on all public APIs
- [ ] Docstrings on all public APIs
- [ ] No hardcoded secrets or credentials
- [ ] Security Scan passes (`bandit -lll -ii` on the packages, tests and scripts)
- [ ] Manifest validates if creating/modifying a skill

### PR Title Convention

Use [Conventional Commits](https://www.conventionalcommits.org/):

| Prefix     | When to use                        |
|-----------|------------------------------------|
| `feat:`   | New feature                        |
| `fix:`    | Bug fix                            |
| `docs:`   | Documentation only                 |
| `test:`   | Adding/fixing tests                |
| `refactor:`| Code restructuring (no behavior change) |
| `chore:`  | Tooling, CI, dependencies          |
| `security:`| Security fix or hardening          |

### Review Process

1. Wait for [required checks](docs/docs/ops/branch-protection.md) to pass.
2. Resolve review feedback.
3. A maintainer merges the PR into `main`.

### After Merge

- Delete your feature branch
- Update local `main`: `git pull origin main`
- If you created a skill, verify its manifest: `kazma hub validate ./my-skill`

---

## Questions?

Open a [GitHub Discussion](https://github.com/KazmaAI/kazma/discussions) for questions, ideas, or help. For bugs, use [GitHub Issues](https://github.com/KazmaAI/kazma/issues).

Thank you for contributing to Kazma! 🚀
