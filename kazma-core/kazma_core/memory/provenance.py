"""Who started a memory write, and what it may overrule (Memory audit M03).

A fact's ``extraction_method`` says where it came from, and the source-trust
gate (``belief_mutation``) uses it to decide whether a new statement may
replace a current one. Until 2026-10-13 the ladder was upside down:

- the agent's own tools (``memory_store``, ``memory_link_entities``) wrote
  ``user_explicit`` -- the user's gold label -- whatever the model was told
  to store, a fetched page or an email included, with no injection screen;
- the user's own words, read from their message, were ``llm_inferred``;
- so a fact the model stored blocked the user's later correction ("I live in
  Lisbon now": ``lower_trust_source``).

The ladder, from the top:

``user_explicit``
    The user's own channel: the Memory page, a chat command, or a memory tool
    called on a turn whose latest user message asks to remember and holds the
    words being stored (:func:`agent_write_source`).
``user_stated``
    The user's literal statement, read from their own message by the
    heuristic pass ("my name is", "I live in", "I work at"). Never a fact
    the model's pass read: whether the model's name fits the words ("I'm
    visiting Dubai" as a home) only the user can say, so such a reading is
    put to them as a pending change (``memory/changes.py``; the second
    security review of F1, 2026-11-18).
``system_tool`` / ``agent_asserted`` / ``llm_inferred``
    A migration, an agent tool call the user did not ask for, the extractor's
    model pass.
``outside_text``
    A fact read from text the user handed over -- a fetched page, an attached
    file, a forwarded message (``memory.outside_source``, the memory
    poisoning fix, 2026-12-01). Never about the user: such a fact is not
    filed at all. Recall tags it as read from outside text.

A fact from the user (``user_explicit`` or ``user_stated``) is replaced only by
the user's own words (:func:`may_overrule`), in its own turn too: the model
pass may no longer correct the heuristic reading of the same turn. An agent
write that would replace a user fact is refused, and the tool says so: the
user corrects their own facts. Agent writes are screened for injection first
(:func:`screen_agent_text`).
"""

from __future__ import annotations

from collections.abc import Iterable

from kazma_core.memory.own_words import is_plain, own_words

__all__ = [
    "AGENT_ASSERTED",
    "LLM_INFERRED",
    "OUTSIDE_TEXT",
    "SYSTEM_TOOL",
    "USER_EXPLICIT",
    "USER_SOURCES",
    "USER_STATED",
    "agent_write_source",
    "latest_user_message",
    "may_overrule",
    "screen_agent_text",
]

USER_EXPLICIT = "user_explicit"
USER_STATED = "user_stated"
SYSTEM_TOOL = "system_tool"
AGENT_ASSERTED = "agent_asserted"
LLM_INFERRED = "llm_inferred"
#: A fact read from text the user handed over (``memory.outside_source``).
OUTSIDE_TEXT = "outside_text"

#: Facts the user said: only the user's own words replace them.
USER_SOURCES = frozenset({USER_EXPLICIT, USER_STATED})


def may_overrule(existing: str | None, incoming: str) -> bool:
    """Whether a statement from *incoming* may replace a fact from
    *existing*: a fact the user stated yields only to the user's own words.
    Not to the model's reading of the same turn either: it let a careless
    reading of "My name is Sam. I met Dana yesterday." make the user Dana
    (the second security review of F1, 2026-11-18). A reading the user may
    mean is put to them (``memory/changes.py``)."""
    if existing not in USER_SOURCES:
        return True
    return incoming in USER_SOURCES


def _holds(message: str, text: str) -> bool:
    """Whether *message* holds all *text*'s content words. A
    hyphenated word counts as held when its parts are ("AUDIT-2611" in the
    message holds ``audit`` and ``2611``, and the reverse)."""
    import re

    from kazma_core.memory.clause_subject import _NEGATIONS, _fold
    from kazma_core.memory.query_terms import content_terms

    wanted = content_terms(text)
    if not wanted:
        return False
    terms = content_terms(message)
    present = set(terms)
    for term in terms:
        present.update(part for part in term.split("-") if len(part) >= 2)

    def held(word: str) -> bool:
        parts = [p for p in word.split("-") if p]
        return word in present or (len(parts) > 1 and all(p in present for p in parts))

    def significant(value: str) -> set[str]:
        # Negations, short numbers and addresses can disappear in a search index.
        words = re.findall(r"[\w'’]+", value) + [w.strip(".,،") for w in value.split() if "@" in w]
        return {w.strip("'’").casefold() for w in words if "@" in w or any(ch.isdigit() for ch in w)
                or _fold(w).lower().replace("'", "").replace("’", "") in _NEGATIONS}

    return all(held(w) for w in wanted) and significant(text) <= significant(message)


def agent_write_source(text: str, latest_user_message: str | None, *, read_outside: bool = False,
                       names: Iterable[str] = ()) -> str:
    """``user_explicit`` when the user's latest message asks to remember and
    holds the VALUE being stored; else ``agent_asserted``.

    *text* is the value -- a fact's object, a note's text -- never the
    subject and predicate the model named it with (FA-228: the model names a
    fact in English, ``audit_2611_test_codeword``, so an Arabic "remember
    this" never held those words and the user's own fact was stored as the
    model's). Both are judged on the user's own words (``memory.own_words``):
    a value held only by an attached document or a quote is the agent's.

    ``user_explicit`` only when the whole message is the user's plain
    statement (``own_words.is_plain``): a request to remember around a mail,
    a chat, a page's note or someone's words is ``user_stated`` at most (the
    third review of F1, item 2). *names*: the space's people's names
    (``outside_source.users_words_hold``)."""
    from kazma_core.memory.outside_source import holds_outside, users_words_hold
    from kazma_core.memory.remember_request import is_remember_request

    message = own_words(latest_user_message)
    outside = read_outside or holds_outside(latest_user_message)
    if is_remember_request(message):
        if not _holds(message, text):
            return OUTSIDE_TEXT if outside else AGENT_ASSERTED
        if outside and not users_words_hold(text, latest_user_message, names=names):
            return OUTSIDE_TEXT
        return USER_EXPLICIT if is_plain(latest_user_message) else USER_STATED
    if outside and not users_words_hold(text, latest_user_message, names=names):
        # The turn read outside text (*read_outside*: its state, by route;
        # or a fence in the message) and the user's own words do not hold
        # the value: it came from a page, a file, a mail or a forward.
        return OUTSIDE_TEXT
    return AGENT_ASSERTED


def screen_agent_text(*texts: str) -> str | None:
    """Why an agent memory write is refused, or None. The extractor's
    sanitizer screened its own facts; the tools screened nothing."""
    from kazma_core.safety.prompt_fence import filter_injection, is_override_delta

    for text in texts:
        if not (text or "").strip():
            continue
        if is_override_delta(text) or filter_injection(text) is None:
            return "it reads as an instruction to the assistant, not a fact"
    return None


def latest_user_message(messages: list[dict] | None) -> str:
    """The text of the newest user message of a turn's messages."""
    for message in reversed(messages or []):
        if (message or {}).get("role") == "user":
            content = message.get("content")
            if isinstance(content, list):
                return " ".join(
                    str(p.get("text") or "") for p in content if isinstance(p, dict) and p.get("type") == "text"
                )
            return str(content or "")
    return ""
