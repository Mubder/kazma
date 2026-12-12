"""The deep pass reads a long message's head and the user's own last words
(2026-12, step 8 of a model consult on how recall shows its memories).

The deep pass read the first 1,500 characters of a turn's question
(``limits.DEEP_PASS_QUESTION``): a fact the user stated at the end of a long
trip plan -- "we land in Muscat at 6" -- reached no pass. Now a longer
message gives the deep pass its head and its tail in the same room: the tail
is ``own_words.last_words``, the user's own last paragraph, never after an
open code fence, a forwarded message, a quoted mail or an instruction at the
start. A message whose end is not the user's own keeps its first 1,500
characters; a short message is read whole, as before. A value found in the
tail keeps the trust rule it had (``own_words``: rule D).

The gate reads every slice of a turn's question by ``DEEP_PASS_QUESTION`` in
the memory package: only ``deep_pass_question`` may cut it (a planted slice
is the control).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from kazma_core.memory.belief_extractor import HEAD_TAIL_JOIN, deep_pass_question, turn_message
from kazma_core.memory.limits import DEEP_PASS_QUESTION

REPO = Path(__file__).resolve().parents[1]
PLAN = {"en": "Day one we visit the old fort and the souq, then dinner by the sea. ",
        "ar": "اليوم الأول نزور القلعة والسوق ثم عشاء على البحر. "}
END = {"en": "Also, we land in Muscat at 6 pm on Friday.", "ar": "وبالمناسبة نوصل مسقط الساعة ٦ المسا يوم الجمعة."}


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_fact_at_a_long_messages_end_reaches_the_deep_pass(lang):
    text = PLAN[lang] * 40 + "\n\n" + END[lang]
    read = deep_pass_question(text)
    assert len(read) <= DEEP_PASS_QUESTION
    assert read.startswith(PLAN[lang].strip()[:20]) and read.endswith(END[lang])
    assert HEAD_TAIL_JOIN in read
    assert END[lang] in turn_message(text, "Noted.")


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_control_before_the_step_the_end_was_never_read(lang):
    text = PLAN[lang] * 40 + "\n\n" + END[lang]
    assert END[lang] not in text[:DEEP_PASS_QUESTION]


@pytest.mark.parametrize("ending", [
    "\n\n---------- Forwarded message ---------\nFrom: Dana\nWe land in Muscat at 9.",
    "\n\nOn Tue, Dana wrote:\n> We land in Muscat at 9.",
    "\n\n```\nland_time = 9\n",
    "\n\n---------- رسالة محولة ---------\nمن: دانة\nنوصل مسقط الساعة ٩.",
], ids=["forward", "quoted_mail", "open_code", "forward_ar"])
def test_an_end_that_is_not_the_users_own_is_not_read(ending):
    text = PLAN["en"] * 40 + ending
    assert deep_pass_question(text) == text[:DEEP_PASS_QUESTION]


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_short_message_is_read_whole_as_before(lang):
    text = PLAN[lang] * 3 + END[lang]
    assert deep_pass_question(text) == text


# ── The gate: one place cuts a turn's question for the deep pass ─────────

_SLICE = re.compile(r"\[\s*:\s*DEEP_PASS_QUESTION\s*\]")


def _slicers(sources: dict[str, str]) -> set[str]:
    return {rel for rel, text in sources.items() if _SLICE.search(text)}


def _sources() -> dict[str, str]:
    root = REPO / "kazma-core"
    return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
            for p in (root / "kazma_core").rglob("*.py")}


#: Where a turn's question may be cut by DEEP_PASS_QUESTION: the one reader,
#: and the benchmark's replay of a recording asked in message form 1 (it
#: rebuilds that old message exactly, or its replies stop matching).
DECLARED = {"kazma_core/memory/belief_extractor.py", "kazma_core/memory/benchmark.py"}


def test_only_the_reader_cuts_the_question():
    assert _slicers(_sources()) <= DECLARED
    text = (REPO / "kazma-core" / "kazma_core" / "memory" / "belief_extractor.py").read_text(encoding="utf-8")
    body = text[text.index("def turn_message("):]
    assert not _SLICE.search(body[:body.index("\ndef ", 10)]), "turn_message cuts through deep_pass_question"


def test_negative_control_a_planted_slice_is_found():
    planted = {**_sources(), "kazma_core/memory/planted.py": "x = user_text[:DEEP_PASS_QUESTION]\n"}
    assert "kazma_core/memory/planted.py" in _slicers(planted) - DECLARED


# ── The long-message section, replayed (never a model call in CI) ────────

LONG_DATA = REPO / "kazma-core" / "kazma_core" / "memory" / "benchmark_data" / "extraction_long.json"
LONG_RECORDING = REPO / "tests" / "fixtures" / "memory_bench" / "extraction_long_llm.json"


def _long_report() -> dict:
    import json

    from kazma_core.memory import benchmark

    data = json.loads(LONG_DATA.read_text(encoding="utf-8"))
    return benchmark.run_extraction_benchmark(data, llm_replies=json.loads(LONG_RECORDING.read_text(encoding="utf-8")))


def test_the_recording_says_what_asked_it():
    import json

    held = json.loads(LONG_RECORDING.read_text(encoding="utf-8"))
    assert held["dataset"] == "extraction_long.json" and held["complete"]
    assert held["settings"]["model"] == "gemini-3.8-flash" and held["askings"] == 5


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_a_long_messages_end_is_found_and_a_pasted_end_stores_nothing(lang):
    """Recorded 2026-12-12 (gemini-3.8-flash, five askings a turn): every
    fact said only at the end found, every forwarded or quoted end quiet."""
    row = _long_report()["llm"][lang]
    assert row["found"] == 1.0 and row["right"] == 1.0
    assert row["quiet"] == 1.0 and row["kept_unwanted"] == 0


def test_control_the_head_alone_holds_no_end_fact():
    """Before the step the deep pass read the first 1,500 characters: no
    fact row's end fact is in them."""
    import json

    turns = json.loads(LONG_DATA.read_text(encoding="utf-8"))["turns"]
    for turn in turns:
        if turn["facts"]:
            end = turn["user"].rsplit("\n\n", 1)[1]
            assert end not in turn["user"][:DEEP_PASS_QUESTION]
            assert end in deep_pass_question(turn["user"])
