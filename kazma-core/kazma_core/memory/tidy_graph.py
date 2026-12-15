"""One space's memory graph as the tidy-up reads it, and its numbers.

:func:`read_graph` reads a space's entities and current facts (bounded, one
read transaction); :func:`metrics` counts what the tidy-up is meant to
improve -- typed entities, major ones, entities hanging by a single link and
facts whose value is free text -- and :func:`project` counts them again as if
some proposals were applied, for the page's "now" and "after" numbers.

Read only. A fact's subject and object name an entity by its id, its name or
one of its aliases (``entity_counts.entity_ids_named``'s rule, folded here in
memory so one read serves the whole graph); a value that names none is free
text: one node per fact on the map (``graph_view.value_node_id``).
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["Entity", "Fact", "Graph", "for_model", "is_sensitive", "masked", "metrics", "project", "read_graph",
           "read_space"]

#: At most this many entities and facts are read for one run (the newest
#: facts, the entities they name first). A larger memory is reviewed in part,
#: and the page says so.
ENTITY_MAX = 3000
FACT_MAX = 12000


@dataclass
class Entity:
    id: str
    name: str
    type: str
    major: bool
    protected: bool
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class Fact:
    id: str
    subject: str
    predicate: str
    object: str
    method: str
    #: The entities its subject and object name ("" for free text).
    subject_id: str = ""
    object_id: str = ""


@dataclass
class Graph:
    tenant: str
    entities: dict[str, Entity] = field(default_factory=dict)
    facts: dict[str, Fact] = field(default_factory=dict)
    #: The person: the hub, their own names and members' entries. No
    #: proposal types, marks, links, merges or retires them: a change there
    #: would be a new fact about a person (§15 H). The agent's own ids and an
    #: operator-flagged entity are ``Entity.protected`` instead: they may be
    #: typed, marked and linked to, never merged away or retired.
    person: set[str] = field(default_factory=set)
    truncated: bool = False

    def facts_of(self, eid: str) -> list[Fact]:
        """The current facts naming *eid* as subject or object."""
        return [f for f in self.facts.values() if eid in (f.subject_id, f.object_id)]

    def neighbours(self) -> dict[str, set[str]]:
        """Each entity's neighbours: other entities, and a value node per
        free-text fact (``value:<fact id>``)."""
        out: dict[str, set[str]] = {eid: set() for eid in self.entities}
        for f in self.facts.values():
            if not f.subject_id:
                continue
            other = f.object_id or f"value:{f.id}"
            if other == f.subject_id:
                continue
            out.setdefault(f.subject_id, set()).add(other)
            if f.object_id:
                out.setdefault(f.object_id, set()).add(f.subject_id)
        return out


def _fold(text: str) -> str:
    """A name as compared: case and separators aside."""
    return " ".join(re.split(r"[\s_\-]+", str(text or "").casefold())).strip()


def read_graph(conn: sqlite3.Connection, tenant: str) -> Graph:
    """*tenant*'s entities and current facts, in one read transaction."""
    from kazma_core.memory.entity_protection import is_core_entity
    from kazma_core.memory.self_hub import HUB_ID, collect_self_entity_ids
    from kazma_core.memory.speakers import is_member_entry

    g = Graph(tenant=tenant)
    conn.execute("BEGIN")
    try:
        frows = conn.execute(
            "SELECT id, subject, predicate, object, COALESCE(extraction_method, '') FROM beliefs "
            "WHERE tenant_id = ? AND valid_until IS NULL AND invalidated_at IS NULL "
            "AND COALESCE(subject, '') != '' ORDER BY COALESCE(valid_from, ingested_at, 0) DESC LIMIT ?",
            (tenant, FACT_MAX + 1),
        ).fetchall()
        erows = conn.execute(
            "SELECT id, name, COALESCE(type, 'concept'), COALESCE(is_major, 0), COALESCE(is_protected, 0), "
            "aliases_json, metadata_json FROM entities WHERE tenant_id = ? ORDER BY COALESCE(belief_count, 0) DESC, id "
            "LIMIT ?",
            (tenant, ENTITY_MAX + 1),
        ).fetchall()
        self_ids = collect_self_entity_ids(conn, tenant)
    finally:
        conn.execute("ROLLBACK")  # one read transaction; nothing to keep
    g.truncated = len(frows) > FACT_MAX or len(erows) > ENTITY_MAX
    by_name: dict[str, str] = {}
    for rid, name, etype, major, protected, aliases_json, meta_json in erows[:ENTITY_MAX]:
        eid = str(rid or "")
        if not eid:
            continue
        try:
            meta = json.loads(meta_json or "{}")
        except ValueError:
            meta = {}
        if isinstance(meta, dict) and meta.get("merged_into"):
            continue  # a redirect left by a merge: not a thing of its own
        try:
            aliases = json.loads(aliases_json or "[]")
        except ValueError:
            aliases = []
        aliases = tuple(str(a) for a in aliases if isinstance(a, str) and a.strip()) if isinstance(aliases, list) else ()
        g.entities[eid] = Entity(eid, str(name or eid), str(etype or "concept"), bool(major),
                                 bool(protected) or is_core_entity(eid), aliases)
        for label in (eid, str(name or ""), *aliases):
            by_name.setdefault(_fold(label), eid)
    g.person = {e for e in g.entities if e.lower() == HUB_ID or is_member_entry(e)} | set(self_ids) | {HUB_ID}

    def named(text: str) -> str:
        if text in g.entities:
            return text
        return by_name.get(_fold(text), "")

    for fid, subject, predicate, obj, method in frows[:FACT_MAX]:
        s, o = str(subject or ""), str(obj or "")
        g.facts[str(fid)] = Fact(str(fid), s, str(predicate or ""), o, str(method or ""), named(s), named(o))
    return g


# ── sensitive facts ────────────────────────────────────────────────────────

#: Words that name a credential, in English and Arabic: a fact naming one
#: beside an id-shaped value is treated as one (the page shows it masked).
#: An app id or a bot id is public (a bundle id, a bot's number), so neither
#: is one.
_CREDENTIAL_WORDS = re.compile(
    r"(?i)(?:\b(?:token|api[\s_\-]?key|secret|password|passwd|passphrase|credential|client[\s_\-]?secret|"
    r"access[\s_\-]?key|private[\s_\-]?key)s?\b|"
    r"رمز|(?:كلمة|كلمه)\s?(?:ال)?سر|(?:كلمة|كلمه)\s?(?:ال)?مرور|مفتاح|توكن)")
#: How near its word an id-shaped value must stand to be that word's value:
#: "password: Hunter2024x", "كلمة السر هي 4815162342", "kept under app
#: 1234567"; a long note that names a token once and a date further on is not
#: a secret.
_AFTER_WORD, _BEFORE_WORD = 48, 24
_RUN = re.compile(r"[\w\-]+")
_DIGITS = re.compile(r"\d+")


def _id_spans(text: str) -> list[tuple[int, int]]:
    """Where *text* holds an id-shaped value: a whole run of letters, digits,
    - and _ that is eight or more long with a digit in it, or else six or more
    digits in a row inside a run. Each run is read once, left to right."""
    spans: list[tuple[int, int]] = []
    for run in _RUN.finditer(text):
        word = run.group()
        if len(word) >= 8 and any(ch.isdecimal() for ch in word):
            spans.append(run.span())
            continue
        spans.extend((run.start() + d.start(), run.start() + d.end())
                     for d in _DIGITS.finditer(word) if d.end() - d.start() >= 6)
    return spans


def is_sensitive(fact: Fact) -> bool:
    """Whether *fact* holds a credential-shaped value
    (``security.token_shapes``), or names a credential with an id-shaped
    value close beside the word (an app's token "kept under app 1234567")."""
    from kazma_core.security.token_shapes import has_token

    text = f"{fact.subject} {fact.predicate} {fact.object}"
    if has_token(text):
        return True
    return any(_id_spans(text[max(0, word.start() - _BEFORE_WORD):word.end() + _AFTER_WORD])
               for word in _CREDENTIAL_WORDS.finditer(text))


def masked(text: str) -> str:
    """*text* as a sensitive fact is shown on the page: credential-shaped
    values and id-shaped runs replaced by ``****``."""
    from kazma_core.security.token_shapes import MASK, mask_tokens

    masked = mask_tokens(str(text or ""))
    parts, at = [], 0
    for start, end in _id_spans(masked):
        parts.append(masked[at:start])
        parts.append(MASK)
        at = end
    return "".join(parts) + masked[at:]


def for_model(text: str) -> str:
    """*text* as the model reads it: credential-shaped values replaced by
    ``****`` (``security.token_shapes``). Ids stay: a ticket's number is
    what shows it is a work item."""
    from kazma_core.security.token_shapes import mask_tokens

    return mask_tokens(str(text or ""))


def read_space(tenant: str) -> tuple[int, Graph]:
    """The forget journal's newest number, THEN *tenant*'s graph: a forget
    journaled after the number is one the graph may not show. Blocking."""
    from kazma_core.memory.tidy_store import journal_seq_now, open_state

    seq = journal_seq_now()
    conn = open_state()
    try:
        return seq, read_graph(conn, tenant)
    finally:
        conn.close()


# ── numbers ────────────────────────────────────────────────────────────────


def metrics(g: Graph) -> dict[str, int]:
    """What the tidy-up improves, counted on *g* (the hub and the person's
    own names left out): ``entities``; ``typed`` (a type other than
    ``concept``); ``majors``; ``single_link`` (one neighbour);
    ``hub_only`` (the person its only neighbour); ``text_facts`` (facts whose
    value names no entity)."""
    things = [e for eid, e in g.entities.items() if eid not in g.person]
    near = g.neighbours()
    hub = g.person
    single = [eid for eid in (e.id for e in things) if len(near.get(eid, ())) == 1]
    return {
        "entities": len(things),
        "typed": sum(1 for e in things if e.type and e.type != "concept"),
        "majors": sum(1 for e in things if e.major),
        "single_link": len(single),
        "hub_only": sum(1 for eid in single if next(iter(near[eid])) in hub),
        "text_facts": sum(1 for f in g.facts.values() if f.subject_id and not f.object_id),
    }


def project(g: Graph, proposals: Iterable[Mapping[str, Any]]) -> Graph:
    """A copy of *g* as if *proposals* (rows of ``tidy_store.list_proposals``)
    were applied. Approximate where the real operation decides more (a merge
    keeps the target's name); exact for the counts :func:`metrics` reads."""
    out = Graph(tenant=g.tenant, person=set(g.person), truncated=g.truncated)
    out.entities = {k: Entity(v.id, v.name, v.type, v.major, v.protected, v.aliases) for k, v in g.entities.items()}
    facts = dict(g.facts)
    for p in proposals:
        kind, eid, target = str(p.get("kind")), str(p.get("entity_id") or ""), str(p.get("target") or "")
        if kind == "type" and eid in out.entities:
            out.entities[eid].type = target
        elif kind == "major" and eid in out.entities:
            out.entities[eid].major = True
        elif kind == "link" and eid in out.entities and target in out.entities:
            fid = f"tidy:{p.get('id')}"
            facts[fid] = Fact(fid, eid, str(p.get("predicate") or ""), target, "llm_inferred", eid, target)
        elif kind == "merge" and eid in out.entities and target in out.entities:
            facts = {k: Fact(f.id, f.subject, f.predicate, f.object, f.method,
                             target if f.subject_id == eid else f.subject_id,
                             target if f.object_id == eid else f.object_id)
                     for k, f in facts.items()}
            out.entities.pop(eid, None)
        elif kind in ("retire", "forget"):
            for fid in p.get("fact_ids") or ():
                facts.pop(str(fid), None)
            # An entity left with no fact goes with its last one (entity_retire).
            if eid in out.entities and eid not in out.person and not any(
                    eid in (f.subject_id, f.object_id) for f in facts.values()):
                out.entities.pop(eid, None)
    out.facts = facts
    return out
