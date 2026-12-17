"""Kazma's Arabic name is كاظمه, and it is feminine (the owner, 14 and 17 Dec 2026).

Shipped Arabic text spelled the name three ways (كاظمه in 156 files, كاظمة in
22, كازما in 16) and mixed its grammar: about 50 places put a masculine verb
beside the name ("كاظمه يقترح", "يقرأ كاظمه") and about 31 a feminine one. The
rule: كاظمه, and كاظمه تقترح.

The class: every tracked text file but the tests (they reproduce input) and
CHANGELOG.md (its old entries are history). In a Python file, its string
constants other than docstrings; in any other file, all of it. Two checks:

* the spellings كاظمة and كازما, with or without marks;
* a masculine present-tense verb directly beside the name: right after it
  (or after لا / لن / لم / قد), or right before it. "Directly" is a space and
  nothing else: "تحديث ينتظر، وكاظمه تواصل" is two clauses.

A real non-agreeing case (the name is an object, or a genitive whose head
noun is the subject) is declared below with its reason. A declaration that no
longer matches fails too. Planted sentences are the control.
"""

from __future__ import annotations

import ast
import functools
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "كاظمه"
#: Never scanned: tests reproduce input; the changelog's old entries are history.
_SKIP = (":!tests", ":!**/tests/**", ":!CHANGELOG.md")

_MARKS = re.compile("[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640\u200e\u200f\u061c\u2066-\u2069]")
_LETTERS = "\u0621-\u063a\u0641-\u064a"
_CHUNK = re.compile(rf"^([^{_LETTERS}]*)([{_LETTERS}]+)([^{_LETTERS}]*)$")
_OTHER_SPELLINGS = re.compile("كاظمة|كازما")
#: A third-person masculine present: ي, after و / ف and the future س or ل.
_MASCULINE = re.compile(rf"^[وف]?[سل]?ي[{_LETTERS}]{{2,}}$")
#: Words of that shape that are not verbs.
_NOT_VERBS = frozenset({"يوم", "يومي", "يومية", "يوميا", "يمين", "يسار", "يناير", "يونيو", "يوليو",
                        "سياج", "سياسة", "سياق", "سيارة", "ليلة", "ليست"})
_IN_IT = re.compile("^[وف]?في(ه|ها|هم|هما|هن|ك|كم|كما|نا|ما)?$")
_PARTICLES = frozenset({"لا", "لن", "لم", "قد"})
#: Before the name these make it a genitive: a verb after it has another subject.
_PREPOSITIONS = frozenset({"ب", "ل", "من", "في", "إلى", "على", "عن", "مع", "عند", "لدى", "حول", "عبر", "دون", "بين"})

#: (path, text around the spelling): why it stays.
SPELLINGS_DECLARED: dict[tuple[str, str], str] = {
    ("README.ar.md", "من **كاظمة**، الواحة الساحلية في الكويت"):
        "the Kuwaiti oasis the name comes from, in its own spelling (product_knowledge keeps it too)",
    ("README.md", "(كاظمة) was a coastal oasis in Kuwait"): "the same oasis",
    ("kazma-core/kazma_core/product_knowledge.py", "كاظمة"):
        "ARABIC_NAME_VARIANT: a spelling the reply boundary corrects to كاظمه",
    ("kazma-core/kazma_core/product_knowledge.py", "كازما"):
        "ARABIC_NAME_FORBIDDEN: a spelling the reply boundary corrects to كاظمه",
    ("kazma-core/kazma_core/config_defaults.py", "(Arabic: كاظمه / كاظمة — never كازما)"):
        "a retired default prompt, held verbatim so a stored copy of it is replaced",
    ("kazma-core/kazma_core/config_defaults.py", "refer to yourself as كاظمه (or كاظمة) — never كازما."):
        "the same retired default prompts",
    ("kazma-core/kazma_core/memory/benchmark_data/dataset.json", "نصح كاظمة بأخذ جاكيتات"):
        "a person's chat in the memory benchmark: changing it re-bases the measured set",
    ("scripts/memory_bench.py", "نصح كاظمة بأخذ"): "the same benchmark chat",
}

_ALERT_COPIES = frozenset({"kazma-core/kazma_core/observability/alert_catalog.py",
                           "scripts/service/alert_catalog.json", "deploy/observer/src/catalog.js"})

#: The words beside the name, as reported (marks dropped) -> (paths, why it does not agree).
AGREEMENT_DECLARED: dict[str, tuple[frozenset[str], str]] = {
    "مستندات كاظمه يفشل": (_ALERT_COPIES, "«وسيط مستندات كاظمه يفشل»: the broker (وسيط) fails"),
    "مستندات كاظمه يعمل": (_ALERT_COPIES, "«عاد وسيط مستندات كاظمه يعمل»: the broker runs again"),
    "كاظمه ويعاد": (_ALERT_COPIES, "«توقفت كاظمه ويُعاد تشغيلها»: a passive verb, its restart (تشغيلها) is the subject"),
    "تستخدمه كاظمه لا يستجيب": (frozenset({"kazma-ui/kazma_ui/i18n/catalog/documents.py"}),
                                "«وسيط المستندات الذي تستخدمه كاظمه لا يستجيب»: the broker does not answer"),
    "محرك كاظمه يعود": (frozenset({"kazma-ui/kazma_ui/i18n/catalog/settings.py"}),
                        "«محرك كاظمه يعود»: the engine (محرك) comes back"),
    "أن يسأل كاظمه": (frozenset({"kazma-ui/kazma_ui/i18n/catalog/automations.py"}),
                      "«يستطيع وكيل آخر ... أن يسأل كاظمه»: Kazma is asked, the other agent asks"),
    "الذي يشغل كاظمه": (frozenset({"kazma-ui/kazma_ui/i18n/catalog/dashboard.py",
                                   "kazma-ui/kazma_ui/i18n/catalog/documents.py",
                                   "kazma-ui/kazma_ui/i18n/catalog/settings.py"}),
                        "the computer or the guard that runs Kazma: Kazma is the object"),
    "من يدير كاظمه": (frozenset({"kazma-ui/kazma_ui/i18n/catalog/chat_app_approvals.py"}),
                      "whoever runs Kazma: Kazma is the object"),
    "من يستخدم كاظمه": (frozenset({"kazma-ui/kazma_ui/i18n/catalog/memory_page.py",
                                   "docs/docs/guide/windows-smart-app-control-ar.md"}),
                        "whoever uses Kazma: Kazma is the object"),
    "ما يراقب كاظمه": (frozenset({"kazma-ui/kazma_ui/i18n/catalog/settings.py"}),
                       "«كل ما يراقب كاظمه غير هذا يعمل ...»: whatever watches Kazma: Kazma is the object"),
}


@dataclass(frozen=True)
class Unit:
    """One text a person may read: a file, or a Python string."""

    path: str
    line: int
    text: str


def _plain(text: str) -> str:
    return _MARKS.sub("", text)


def _python_strings(path: str, source: str) -> list[Unit]:
    """Every string constant but docstrings; an f-string's parts joined round
    a placeholder that no word stands beside."""
    tree = ast.parse(source)
    docs = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    inner = {id(p) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for p in n.values}
    units = []
    for node in ast.walk(tree):
        if id(node) in docs or id(node) in inner:
            continue
        if isinstance(node, ast.JoinedStr):
            text = "\x00".join(p.value if isinstance(p, ast.Constant) else "" for p in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
        else:
            continue
        if "ك" in text:
            units.append(Unit(path, node.lineno, text))
    return units


def units_of(path: str, text: str) -> list[Unit]:
    if path.endswith(".py"):
        return _python_strings(path, text)
    return [Unit(path, 1, text)]


@functools.cache
def _shipped_units() -> tuple[Unit, ...]:
    """The units of every tracked text that names Kazma in Arabic, however spelled."""
    listed = subprocess.run(["git", "grep", "-l", "-I", "-e", "ك", "--", ".", *_SKIP], cwd=ROOT,
                            capture_output=True, encoding="utf-8", check=True).stdout.split("\n")
    units = []
    for path in filter(None, listed):
        try:
            text = (ROOT / path).read_text(encoding="utf-8-sig")
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        plain = _plain(text)
        if "كاظم" in plain or "كازم" in plain:
            units.extend(units_of(path, text))
    return tuple(units)


def other_spellings(unit: Unit, declared=SPELLINGS_DECLARED) -> list[tuple[int, str]]:
    """(line, spelling) for each كاظمة / كازما not inside a declared text."""
    plain = _plain(unit.text)
    covered = set()
    for (path, around), _why in declared.items():
        if path == unit.path:
            for m in re.finditer(re.escape(around), plain):
                covered.update(range(m.start(), m.end()))
    return [(unit.line + plain.count("\n", 0, m.start()), m.group())
            for m in _OTHER_SPELLINGS.finditer(plain) if m.start() not in covered]


def _is_masculine_verb(word: str) -> bool:
    return bool(_MASCULINE.match(word)) and word not in _NOT_VERBS and not _IN_IT.match(word)


def masculine_beside_name(text: str) -> list[str]:
    """The words beside each name that take a masculine verb, as "before NAME after"."""
    plain = _plain(text)
    if NAME not in plain:
        return []
    chunks = []  # (leading junk, word, trailing junk)
    for raw in plain.split():
        m = _CHUNK.match(raw)
        chunks.append((m.group(1), m.group(2), m.group(3)) if m else (raw, "", raw))

    def joined(i: int, j: int) -> bool:
        """Chunks i and j (= i + 1) are two words with only a space between."""
        return bool(chunks[i][1] and chunks[j][1] and not chunks[i][2] and not chunks[j][0])

    found = []
    for i, (_lead, word, _trail) in enumerate(chunks):
        stem = re.sub("^[وف]", "", word)
        if stem != NAME:
            continue
        # After: the name is the subject unless a preposition makes it a genitive.
        before = chunks[i - 1][1] if i and joined(i - 1, i) else ""
        if before not in _PREPOSITIONS:
            j = i + 1
            while j < len(chunks) and joined(j - 1, j) and chunks[j][1] in _PARTICLES:
                j += 1
            if j < len(chunks) and joined(j - 1, j) and _is_masculine_verb(chunks[j][1]):
                found.append(" ".join([*([before] if before else []), word,
                                       *(c[1] for c in chunks[i + 1:j + 1])]))
        # Before: a verb right before a bare name ("وكاظمه" starts a clause of its own).
        if word == NAME and before and _is_masculine_verb(before):
            ahead = chunks[i - 2][1] if i > 1 and joined(i - 2, i - 1) else ""
            found.append(" ".join([*([ahead] if ahead else []), before, word]))
    return found


def _declared(phrase: str, path: str) -> str | None:
    for words, (paths, _why) in AGREEMENT_DECLARED.items():
        if path in paths and words in phrase:
            return words
    return None


def test_the_name_has_one_spelling() -> None:
    found = [f"{u.path}:{line}: {spelling}" for u in _shipped_units() for line, spelling in other_spellings(u)]
    assert not found, f"Kazma's Arabic name is {NAME} (or declare the text in SPELLINGS_DECLARED): {found}"


def test_the_name_is_feminine() -> None:
    found, used = [], set()
    for unit in _shipped_units():
        for phrase in masculine_beside_name(unit.text):
            words = _declared(phrase, unit.path)
            if words:
                used.add(words)
            else:
                found.append(f"{unit.path}:{unit.line}: {phrase}")
    assert not found, (f"{NAME} is feminine: كاظمه تقترح، تقرأ كاظمه (or declare a name that is not the "
                       f"subject in AGREEMENT_DECLARED): {found}")
    stale = sorted(set(AGREEMENT_DECLARED) - used)
    assert not stale, f"declared but no longer found; remove: {stale}"


def test_every_declared_spelling_is_still_there() -> None:
    units = _shipped_units()
    stale = [key for key in SPELLINGS_DECLARED
             if not any(u.path == key[0] and key[1] in _plain(u.text) for u in units)]
    assert not stale, f"declared but no longer found; remove: {stale}"


def test_control_spellings() -> None:
    plant = Unit("x.md", 1, "تعمل كاظمة على جهازك.\nوقال: كَازما")
    assert [s for _line_no, s in other_spellings(plant)] == ["كاظمة", "كازما"]
    assert other_spellings(Unit("x.md", 1, "تعمل كاظمه على جهازك.")) == []
    declared = {("x.md", "واحة كاظمة"): "a place"}
    assert other_spellings(Unit("x.md", 1, "واحة كاظمة، وتعمل كاظمة"), declared) == [(1, "كاظمة")]


def test_control_masculine_beside_the_name() -> None:
    for text in ("كاظمه يقترح.", "كاظمه لا يحفظ شيئًا", "تحديث ينتظر، وكاظمه يواصل العمل",
                 "يقرأ كاظمه المنشور", "سيتذكر كاظمه هذا", "ويستخدم كاظمه المفتاح", "ليعرف كاظمه ما قلت",
                 "ما يقرؤها كاظمه", "«كاظمه يبدأ التشغيل»", "كاظمه لن يَرُد"):
        assert masculine_beside_name(text), text
    for text in ("كاظمه تقترح. وأنت تقرّر.", "تحديث ينتظر، وكاظمه تواصل العمل", "يا كاظمه حط ببالك",
                 "التي تنشر فيها كاظمه", "سياج كاظمه", "تأتي مع كاظمه ويقدّمها هذا الخادم",
                 "تقرأ كاظمه ما يصل", "إعادة تشغيل كاظمه. سيظهر الرد", "مثبّت كاظمه: يعرض", "كاظمه يوم الأحد",
                 "الخاص بـ كاظمه لا يستجيب", "كاظمه\x00يعمل"):
        assert not masculine_beside_name(text), text


def test_control_python_strings() -> None:
    source = ('"""يقرأ كاظمه الدليل."""\n'
              'MSG = ("كاظمه "\n       "يعمل الآن")\n'
              'F = f"كاظمه {state} يعمل"\n'
              '# يقرأ كاظمه في تعليق\n')
    units = units_of("m.py", source)
    assert [u.line for u in units if masculine_beside_name(u.text)] == [2]
    assert _declared("مستندات كاظمه يفشل", "scripts/service/alert_catalog.json")
    assert not _declared("مستندات كاظمه يفشل", "kazma-ui/kazma_ui/i18n/catalog/chat.py")
