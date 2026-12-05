"""The retired ``models.prices`` is named only where it is moved or refused
(2026-12-05: a model's price is one of its details).

The owner's prices had their own setting, ``models.prices``, and Model
details never read it: two places held one model's facts, and they
disagreed. The setting is retired into ``models.details``. A module that
reads or writes the old key again would bring the split back, so the key
(the string, or ``RETIRED_PRICES_KEY``) may appear only in:

- ``model_details.py``: its definition and the pure fold;
- ``config_store.py``: boot's fold of a stored row;
- ``settings_restore.py``: the restore's fold of an older backup;
- ``settings_validation.py``: the refusal of a write.

A docstring may tell the story (it is not the key as a value). Pages and
scripts may not name it at all. The negative control plants each kind.
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RETIRED = "models.prices"
NAME = "RETIRED_PRICES_KEY"
ALLOWED = {
    "kazma-core/kazma_core/model_details.py",
    "kazma-core/kazma_core/config_store.py",
    "kazma-core/kazma_core/settings_restore.py",
    "kazma-core/kazma_core/settings_validation.py",
}
_PAGE_LITERAL = re.compile(r"""(['"`])models\.prices\1""")


def _listed() -> list[str]:
    out = subprocess.run(["git", "ls-files", "--", "kazma-*", "scripts"], cwd=ROOT, capture_output=True,
                         text=True, encoding="utf-8", check=True).stdout
    return [p for p in out.splitlines() if p.endswith((".py", ".js", ".html"))]


def python_names_the_key(text: str) -> bool:
    """The key as a value, or its constant by name, in Python source."""
    tree = ast.parse(text)
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value == RETIRED:
            return True
        if isinstance(node, ast.Name) and node.id == NAME:
            return True
        if isinstance(node, ast.Attribute) and node.attr == NAME:
            return True
        if isinstance(node, ast.alias) and NAME in (node.name, node.asname):
            return True
    return False


def page_names_the_key(text: str) -> bool:
    """The key as a string in a page script or template."""
    return bool(_PAGE_LITERAL.search(text))


def offenders(files: dict[str, str]) -> list[str]:
    found = []
    for path, text in files.items():
        if path in ALLOWED:
            continue
        hit = python_names_the_key(text) if path.endswith(".py") else page_names_the_key(text)
        if hit:
            found.append(path)
    return sorted(found)


def test_only_the_fold_the_restore_and_the_check_name_the_retired_key() -> None:
    files = {p: (ROOT / p).read_text(encoding="utf-8", errors="replace") for p in _listed() if (ROOT / p).is_file()}
    assert len(files) > 500, "the gate reads the product's files"
    assert offenders(files) == [], (
        "models.prices is retired into models.details (Model details): read and write a model's price "
        "through kazma_core.model_details, never the old key")
    # Every allowed file still names it (a stale allowance is a typo).
    for path in ALLOWED:
        assert python_names_the_key(files[path]), f"{path} no longer names the retired key"


def test_control_the_gate_finds_each_kind() -> None:
    planted = {
        "kazma-core/kazma_core/x.py": 'PRICES = "models.prices"\n',
        "kazma-core/kazma_core/y.py": "from kazma_core.model_details import RETIRED_PRICES_KEY\n",
        "kazma-core/kazma_core/z.py": "import kazma_core.model_details as d\nk = d.RETIRED_PRICES_KEY\n",
        "kazma-ui/kazma_ui/static/js/x.js": "save({ key: 'models.prices' });\n",
        "kazma-ui/kazma_ui/templates/x.html": '<div data-key="models.prices"></div>\n',
    }
    assert offenders(planted) == sorted(planted)
    # A docstring telling the story, and an allowed file, are not offenders.
    told = {
        "kazma-core/kazma_core/w.py": '"""Until 2026-12-05 prices had ``models.prices``."""\n',
        "kazma-core/kazma_core/model_details.py": 'RETIRED_PRICES_KEY = "models.prices"\n',
    }
    assert offenders(told) == []
