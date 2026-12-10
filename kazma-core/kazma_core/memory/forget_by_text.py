"""What a forget by text reads, shows and checks (``forget.forget_mentions`` forgets).

"Forget everything that mentions X" is final, so the person sees what it
forgets before approving it (the recall fixes' reviews, 2026-12-02):

* **One scan** (:func:`scan`) reads every place memory keeps text -- the
  memories, facts current and archived, weekly summaries, changes,
  groupings, entities, the legacy tables, queued turns and Kazma's lessons --
  and every column of each row in Python: SQLite's ``OR`` stopped at the
  first column that matched, so a form only a later column held was never
  seen. Each finding is a :class:`Hit`: the store, the row's id, the column,
  the form (``mention_match.Form``) and where it is.
* **The card carries references, never text** (:func:`mentions_inventory`,
  :func:`forget_mentions_note`): every form with its count, whether it is
  forgotten, and ``(store, id, column, start, end)`` references for its
  examples. The approval record (``hitl_gates.db``, kept 90 days and carried
  by migration bundles) and the checkpoint's interrupt hold no memory's
  words; the web renders the examples live, when it shows the card
  (:func:`render_examples`, ``/api/pending-approvals``). A chat app's card
  lists the forms and counts only: a message there is a copy Kazma cannot
  take back (``memory_stores.ERASURE_HORIZON``).
* **What was approved is what runs** (:func:`fingerprint`): the note carries
  a fingerprint of the chosen forms and every row they reach. The chat graph
  recomputes the card when it resumes and asks again if it changed; the tool
  checks the approved fingerprint against a fresh scan before the journal and
  refuses when they differ (``RefusedBeforeEffect``), and then forgets by the
  ids it found.
* **A shared space** (Spaces §70 (6), decision N32): someone who does not own
  the space forgets only their own messages and the facts filed under them
  or said by them; the card says so.

Blocking (the memory databases and the settings store): async callers use
``asyncio.to_thread``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, NamedTuple

from kazma_core.memory.mention_match import MIN_LETTERS, Form, Needle, id_key, loose, register

logger = logging.getLogger(__name__)

__all__ = [
    "CARD_FORMS",
    "PREVIEW_CHARS",
    "STORES",
    "Hit",
    "Scan",
    "chosen_keys",
    "fingerprint",
    "forget_mentions_note",
    "mention_too_short",
    "mentions_inventory",
    "render_examples",
    "scan",
]

#: How much of a memory an example quotes.
PREVIEW_CHARS = 80
#: The most forms a card lists; the rest are counted ("and N more forms"), so
#: the card fits a chat app's message (Telegram 4,096 characters, Discord
#: 2,000) whatever the memory holds.
CARD_FORMS = 12
#: Examples a form shows, each from another row, the exact form's included:
#: what reads as the name and what reads as another word ("بشكل كامل" for
#: "أمل", "I will go" for "Will") is seen before anything is approved. No
#: list decides which forms are other words.
EXAMPLES = 3
#: Every store a forget by text forgets in, in the card's order.
STORES = ("episodes", "facts", "archived", "summaries", "changes", "groupings", "entities", "legacy_episodes",
          "legacy_entities", "queue", "lessons")


class Hit(NamedTuple):
    """A form of the needle in one column of one row of one store: the row's
    id (what a forget forgets by), its place (the table's rowid, an opaque
    reference for the card), the words on either side (examples are picked
    from different ones), and where the form is."""

    store: str
    id: str
    column: str
    form: Form
    start: int
    end: int
    place: int = 0
    near: tuple[str, str] = ("", "")
    #: For a form found in an id or a name: what a card shows of it
    #: (``Needle.label``), never the id when it holds other words.
    label: str = ""


@dataclass
class Scan:
    """What one scan found: every :class:`Hit`, the entities found but
    protected (``entity_protection``), the forms "About me" holds, whether the
    scan was the asker's own memories only (a shared space), and each fact's
    source (chat, turn, subject, predicate) for the keep-out."""

    hits: list[Hit] = field(default_factory=list)
    protected: list[str] = field(default_factory=list)
    about_me: list[Form] = field(default_factory=list)
    own_only: bool = False
    sources: dict[str, tuple[str, int]] = field(default_factory=dict)
    #: How a capital that only starts a sentence was read (:func:`_settle_starts`).
    starts: str = "start"
    #: The hamza spellings of a bare-alef needle kept apart (:func:`_settle_alefs`).
    apart: frozenset[str] = frozenset()

    def ids(self, needle: Needle) -> dict[str, list[str]]:
        """Every row a forget with *needle* (its chosen forms) reaches, by store."""
        out: dict[str, list[str]] = {store: [] for store in STORES}
        seen: set[tuple[str, str]] = set()
        for hit in self.hits:
            if needle.chooses(hit.form) and (hit.store, hit.id) not in seen:
                seen.add((hit.store, hit.id))
                out[hit.store].append(hit.id)
        return out

    def about_me_holds(self, needle: Needle) -> bool:
        return any(needle.chooses(form) for form in self.about_me)


def mention_too_short(text: str | None) -> int | None:
    """:data:`mention_match.MIN_LETTERS` when *text* has fewer letters or
    digits than it, read loosely ("فِي", "مـن" are two), else None: the same
    three in either language ("عمر", "Ali", "Sam")."""
    return MIN_LETTERS if Needle.of(str(text or "")).letters < MIN_LETTERS else None


def chosen_keys(needle: Needle) -> frozenset[str]:
    """The forms a forget with *needle* forgets: those chosen, or the exact one."""
    return needle.chosen if needle.chosen is not None else frozenset({needle.key})


def fingerprint(ids: dict[str, list[str]], chosen: Iterable[str]) -> str:
    """``fp:`` and a hash of every row a forget reaches (store and id, sorted)
    and the forms chosen: what an approval approved. Short and plain, so the
    approval record's credential mask (§67) leaves it whole."""
    digest = hashlib.sha256()
    for store in sorted(ids):
        for row in sorted(ids[store]):
            digest.update(f"{store}\x1f{row}\x1e".encode())
    digest.update(b"\x1d")
    for key in sorted(chosen):
        digest.update(key.encode() + b"\x1e")
    return "fp:" + digest.hexdigest()[:24]


# ── The scan ───────────────────────────────────────────────────────────

#: How a column is read: as text written in sentences (a turn, a summary, a
#: lesson), as a value that is not (a fact's value, a name: no capital there
#: starts a sentence), as an id, or as a name (an id that may be a person's
#: name in the other alphabet).
_TEXT, _VALUE, _ID, _NAME = "text", "value", "id", "name"


def _rows(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...]) -> list[Any]:
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc) or "no such column" in str(exc):
            return []  # a database older than the table
        raise


def _near(value: str, start: int, end: int) -> tuple[str, str]:
    """The words on either side of a form, read loosely."""
    before = loose(value[:start])[0].split()
    after = loose(value[end:])[0].split()
    return (before[-1] if before else "", after[0] if after else "")


def _hits(needle: Needle, store: str, row_id: str, column: str, value: Any, how: str, place: int = 0) -> list[Hit]:
    if value is None or value == "":
        return []
    text = str(value)
    found = (needle.find(text, prose=how == _TEXT) if how in (_TEXT, _VALUE)
             else needle.find_id(text, name=how == _NAME))
    return [Hit(store, row_id, column, f.form, f.start, f.end, place, _near(text, f.start, f.end),
                needle.label(text, f.form) if f.form.key.startswith("#") else "") for f in found]


def _read(conn: sqlite3.Connection, needle: Needle, out: Scan, store: str, source: str, where: str,
          params: tuple[Any, ...], columns: tuple[tuple[str, str, str], ...]) -> list[tuple[Any, ...]]:
    """Every row of *source* that may hold a form, each column read in Python
    (``(column, SQL expression, how)``). Returns the rows read."""
    exprs = ", ".join(expr for _name, expr, _how in columns)
    maybe = " OR ".join(f"kazma_maybe({expr})" for _name, expr, _how in columns)
    rows = _rows(conn, f"SELECT id, rowid, {exprs} FROM {source} WHERE {where} AND ({maybe})",  # nosec B608 - constants
                 params)
    for row in rows:
        for at, (name, _expr, how) in enumerate(columns, start=2):
            out.hits += _hits(needle, store, str(row[0]), name, row[at], how, int(row[1] or 0))
    return rows


def _class(key: str) -> str:
    """A Latin form's class of case: small letters ("L") or a capital ("P")."""
    return "L" if key == key.lower() else "P"


def _settle_starts(needle: Needle, hits: list[Hit]) -> str:
    """How a capital that only starts a sentence reads ("Omar called me
    today."): as the class of case the rest of memory writes the word in, when
    it writes only one -- the name's ("P") when no small-letter "omar" is
    anywhere, the small letters' ("L") when no capital is; a form of its own
    ("start") when memory holds both (the recall fixes' review: a name at
    the start of a sentence was kept while "عمر اتصل" was forgotten)."""
    if needle.is_arabic:
        return "start"
    mine = _class(needle.key)
    seen = {mine if h.form.kind == "exact" else ("P" if mine == "L" else "L")
            for h in hits if h.form.kind in ("exact", "case")}
    if seen == {"P", "L"}:
        return "start"
    return "L" if seen == {"L"} else "P"


def _settle_alefs(needle: Needle, hits: list[Hit]) -> frozenset[str]:
    """The hamza spellings of the needle kept apart: when the needle leaves
    an alef bare ("امل") and memory writes it with two different hamzas
    ("أمل", hope; "آمل", I hope), each is a form of its own; with one, it is
    the needle written fully, the exact form (the recall fixes' recheck: "امل"
    took both)."""
    if not needle.is_arabic:
        return frozenset()
    spellings = {h.form.key for h in hits if h.form.kind == "exact" and h.form.key != needle.key}
    return frozenset(spellings) if len(spellings) > 1 else frozenset()


def settled(needle: Needle, form: Form, starts: str, apart: frozenset[str] = frozenset()) -> Form:
    """*form* as the scan read it: an exact Arabic form under the needle's
    key unless its hamza spelling is kept apart (:func:`_settle_alefs`), then
    a spelling of its own; a sentence start (``^X``) read as the class
    *starts* names (:func:`_settle_starts`) -- the exact form when that is
    the needle's class, else the other case's form ("will" for small letters,
    never the needle's own key)."""
    if form.kind == "exact" and form.key != needle.key and needle.is_arabic:
        return Form(form.key, "spelling") if form.key in apart else Form(needle.key, "exact")
    if form.kind != "start" or starts not in ("P", "L"):
        return form
    if starts == _class(needle.key):
        return Form(needle.key, "exact")
    word = form.key.removeprefix("^")
    return Form(word.lower() if starts == "L" else word, "case")


def form_mark(key: str) -> str:
    """How a keep-out names a chosen form (``memory_fact_keepouts``): an
    id's key as it is (a salted hash), a text form as ``w<n>:`` and a hash of
    its n words read loosely -- never the words."""
    if key.startswith("#"):
        return key
    words = [w for w in re.split(r"[\W_]+", loose(key.removeprefix("^"))[0]) if w]
    return f"w{len(words)}:" + hashlib.sha256(" ".join(words).encode()).hexdigest()[:24]


def fact_marks(values: Iterable[object], *, sizes: Iterable[int], salt: str) -> set[str]:
    """Every mark a fact's fields could carry (:func:`form_mark`): each
    field's id key, and each run of *sizes* of its words."""
    out: set[str] = set()
    for value in values:
        text = str(value or "")
        if not text:
            continue
        out.add(id_key(text, salt))
        words = [w for w in re.split(r"[\W_]+", loose(text)[0]) if w]
        for n in set(sizes):
            for at in range(len(words) - n + 1):
                out.add(f"w{n}:" + hashlib.sha256(" ".join(words[at:at + n]).encode()).hexdigest()[:24])
    return out


def _own_account(tenant: str) -> str | None:
    """The asker, when a forget by text may reach their own memories only: a
    shared space they do not own (N32: a turn is its author's and the space's
    owner's to forget). None everywhere else. An unreadable identity store
    raises: what may be forgotten is never guessed."""
    from kazma_core.memory.speakers import room
    from kazma_core.spaces.scope import bound_asker

    if not room(tenant).shared:
        return None
    asker = bound_asker()
    from kazma_core.spaces import identity

    if asker and identity.owns_space(asker, str(tenant)):
        return None
    return asker or ""


def scan(needle: Needle, *, tenant: str, conn: sqlite3.Connection) -> Scan:
    """Every form of *needle* the tenant's memory holds, read once. Read only."""
    from kazma_core.memory.entity_protection import protection
    from kazma_core.memory.forget import _EMPTIED_FACT_COLUMNS, FORGOTTEN_TIER, _owners_tenant
    from kazma_core.memory.speakers import entry_id
    from kazma_core.memory.tenant_view import narrowed_to

    register(conn, needle)
    own = _own_account(tenant)
    out = Scan(own_only=own is not None)
    mine = "" if own is None else " AND json_extract(metadata_json, '$.said_by') = ?"
    mine_params: tuple[Any, ...] = () if own is None else (own,)
    tenant_is = "COALESCE(tenant_id, 'default') = ?"
    _read(conn, needle, out, "episodes", "episodes", f"{tenant_is} AND tier != ?{mine}",
          (tenant, FORGOTTEN_TIER, *mine_params),
          (("user_text", "user_text", _TEXT), ("assistant_text", "assistant_text", _TEXT),
           ("summary_text", "summary_text", _TEXT)))
    tombstoned = " AND ".join(f"{c} = ''" for c in _EMPTIED_FACT_COLUMNS)
    facts_mine = "" if own is None else " AND (subject = ? OR json_extract(metadata_json, '$.said_by') = ?)"
    facts_params: tuple[Any, ...] = () if own is None else (entry_id(own), own)
    fact_columns = (("subject", "subject", _NAME), ("predicate", "predicate", _ID), ("object", "object", _VALUE),
                    ("object", "object", _ID))
    _read(conn, needle, out, "facts", "beliefs", f"{tenant_is} AND NOT ({tombstoned}){facts_mine}",  # nosec B608 - constants
          (tenant, *facts_params), fact_columns)
    archived_mine = "" if own is None else " AND json_extract(original_belief_json, '$.subject') = ?"
    _read(conn, needle, out, "archived", "beliefs_archive", f"{tenant_is} AND json_valid(original_belief_json)"
          f"{archived_mine}", (tenant, *(() if own is None else (entry_id(own),))),
          tuple((name, f"json_extract(original_belief_json, '$.{name}')", how) for name, _e, how in fact_columns))
    _fact_sources(conn, out, tenant)
    if own is None:
        _read(conn, needle, out, "summaries", "memory_summaries", f"{tenant_is} AND status != 'forgotten'",
              (tenant,), (("title", "title", _VALUE), ("summary_text", "summary_text", _TEXT)))
        _read(conn, needle, out, "changes", "memory_changes", tenant_is, (tenant,),
              (("old_value", "old_value", _VALUE), ("new_value", "new_value", _VALUE), ("subject", "subject", _NAME),
               ("predicate", "predicate", _ID)))
        _read(conn, needle, out, "groupings", "graph_associations", tenant_is, (tenant,),
              (("group_root", "group_root", _NAME), ("member", "member", _NAME), ("label", "label", _VALUE)))
        _read(conn, needle, out, "legacy_episodes", "episodes_archive", tenant_is, (tenant,),
              (("user_text", "user_text", _TEXT), ("assistant_text", "assistant_text", _TEXT),
               ("summary_text", "summary_text", _TEXT)))
        _read(conn, needle, out, "entities", "entities", tenant_is, (tenant,),
              (("id", "id", _NAME), ("name", "name", _VALUE), ("aliases_json", "aliases_json", _VALUE),
               ("metadata_json", "metadata_json", _VALUE)))
        entities = {h.id for h in out.hits if h.store == "entities"}
        out.protected = sorted(e for e in entities if protection(conn, e, tenant_id=tenant) is not None)
        out.hits = [h for h in out.hits if not (h.store == "entities" and h.id in out.protected)]
        # The legacy entity archive has no tenant: the owner's, from before Spaces.
        if narrowed_to(tenant) is None or _owners_tenant(tenant):
            _read(conn, needle, out, "legacy_entities", "entities_archive", "1 = 1", (),
                  (("name", "name", _VALUE), ("aliases_json", "aliases_json", _VALUE),
                   ("metadata_json", "metadata_json", _VALUE)))
        _lessons(needle, out, tenant)
    about = _rows(conn, "SELECT about FROM memory_profile WHERE tenant_id = ?", (tenant,)) if own is None else []
    about += _rows(conn, "SELECT about FROM memory_member_profile WHERE tenant_id = ?"
                   + ("" if own is None else " AND account = ?"), (tenant, *mine_params))
    out.about_me = [f.form for row in about for f in needle.find(row[0])]
    _queued(needle, out, tenant, own)
    out.starts = _settle_starts(needle, out.hits)
    out.apart = _settle_alefs(needle, out.hits)
    out.hits = [h._replace(form=settled(needle, h.form, out.starts, out.apart)) for h in out.hits]
    out.about_me = [settled(needle, form, out.starts, out.apart) for form in out.about_me]
    return out


def _fact_sources(conn: sqlite3.Connection, out: Scan, tenant: str) -> None:
    """Where each fact found came from, for the keep-out that stops its turn
    from teaching it again (``forget.fact_keep_out``)."""
    facts = sorted({h.id for h in out.hits if h.store == "facts"})
    for start in range(0, len(facts), 500):
        part = facts[start:start + 500]
        marks = ",".join("?" for _ in part)
        for row in _rows(conn, f"SELECT id, source_session, source_turn, subject, predicate FROM beliefs "  # nosec B608 - "?" marks
                         f"WHERE COALESCE(tenant_id, 'default') = ? AND id IN ({marks})", (tenant, *part)):
            if row[1] and row[2] is not None:
                out.sources[str(row[0])] = (str(row[1]), int(row[2]))
    archived = sorted({h.id for h in out.hits if h.store == "archived"})
    for start in range(0, len(archived), 500):
        part = archived[start:start + 500]
        marks = ",".join("?" for _ in part)
        for row in _rows(conn, f"SELECT id, original_belief_json FROM beliefs_archive "  # nosec B608 - "?" marks
                         f"WHERE COALESCE(tenant_id, 'default') = ? AND id IN ({marks})", (tenant, *part)):
            try:
                original = json.loads(row[1] or "{}")
            except (TypeError, ValueError):
                continue
            if isinstance(original, dict) and original.get("source_session") and original.get("source_turn") is not None:
                out.sources[str(row[0])] = (str(original["source_session"]), int(original["source_turn"]))


def _queued(needle: Needle, out: Scan, tenant: str, own: str | None) -> None:
    """The tenant's queued turns (``post_turn_memory``) holding a form."""
    from kazma_core.memory.forget import _TURN_TEXT_TASKS
    from kazma_core.paths import memory_ops_db

    path = Path(memory_ops_db())
    if not path.is_file():
        return
    from kazma_core.db.sqlite_session import connect_read_only

    try:
        ops = connect_read_only(path)
    except (OSError, sqlite3.Error):
        logger.warning("[forget] the queued turns could not be read for a forget by text", exc_info=True)
        raise
    try:
        register(ops, needle)
        kinds = ",".join("?" for _ in _TURN_TEXT_TASKS)
        mine = "" if own is None else " AND json_extract(payload_json, '$.said_by') = ?"
        _read(ops, needle, out, "queue", "memory_task_queue",
              f"task_type IN ({kinds}) AND json_valid(payload_json) "
              f"AND COALESCE(json_extract(payload_json, '$.tenant_id'), 'default') = ?{mine}",
              (*_TURN_TEXT_TASKS, tenant, *(() if own is None else (own,))),
              (("user_text", "json_extract(payload_json, '$.user_text')", _TEXT),
               ("assistant_text", "json_extract(payload_json, '$.assistant_text')", _TEXT)))
    finally:
        ops.close()


def _lessons(needle: Needle, out: Scan, tenant: str) -> None:
    """Kazma's lessons in the tenant's Soul holding a form, read only."""
    from kazma_core.skills.self_improvement import lesson_items

    for lesson_id, text in lesson_items(tenant):
        out.hits += _hits(needle, "lessons", lesson_id, "text", text, _TEXT)


# ── The card ───────────────────────────────────────────────────────────


def mentions_inventory(text: str, *, tenant_id: str, forms: object = None) -> dict[str, Any] | None:
    """What a forget by text of *text* would forget, read only, form by form:
    each form the memory holds (the chosen ones first, "0 now" included),
    what it reaches (everything, counted once), whether it is forgotten,
    and references to up to :data:`EXAMPLES` of its examples
    -- never their text; *total*, what the chosen forms reach; *fp*, the
    fingerprint an approval of it approves; *more*, the forms not listed. None
    when memory cannot be read; ``{"too_short": n}`` for a text shorter than
    *n* letters."""
    from kazma_core.db.sqlite_session import connect_read_only
    from kazma_core.paths import primary_memory_db
    from kazma_core.spaces.scope import space_named_or_bound

    shortest = mention_too_short(text)
    if shortest:
        return {"too_short": shortest, "total": 0, "forms": []}
    caller = space_named_or_bound(tenant_id)
    needle = Needle.of(text, forms, salt=caller)
    path = primary_memory_db()
    try:
        conn = connect_read_only(path) if Path(path).is_file() else sqlite3.connect(":memory:")
    except (OSError, sqlite3.Error):
        logger.warning("[forget] could not read memory to show what a forget by text forgets", exc_info=True)
        return None
    try:
        found = scan(needle, tenant=caller, conn=conn)
    except (OSError, sqlite3.Error, RuntimeError):
        logger.warning("[forget] could not read memory to show what a forget by text forgets", exc_info=True)
        return None
    finally:
        conn.close()
    return _inventory(needle, found)


def _ref(hit: Hit) -> list[Any]:
    """An opaque reference to where a hit is: its store, the row's rowid, a
    short hash of the row's id (the row is checked to be that one when it is
    read), the column and where the form is. Never the id: an entity's is a
    name made a slug, and the card stays in the approval record."""
    return [hit.store, hit.place, _mark(hit.id), hit.column, hit.start, hit.end]


def _pick(hits: list[Hit]) -> list[list[Any]]:
    """Up to :data:`EXAMPLES` references for one form, each from another row,
    and first from different neighbouring words: where a form is another word
    ("اتصل علي", he called me), one of its examples shows it if memory holds
    one."""
    picked: list[Hit] = []
    rows: set[tuple[str, str]] = set()
    near: set[tuple[str, str]] = set()
    for fresh_words in (True, False):
        for hit in hits:
            if len(picked) == EXAMPLES:
                return [_ref(h) for h in picked]
            if (hit.store, hit.id) in rows or (fresh_words and hit.near in near):
                continue
            picked.append(hit)
            rows.add((hit.store, hit.id))
            near.add(hit.near)
    return [_ref(h) for h in picked]


def _inventory(needle: Needle, found: Scan) -> dict[str, Any]:
    chosen = chosen_keys(needle)
    forms: dict[str, dict[str, Any]] = {}
    hits_of: dict[str, list[Hit]] = {}
    for hit in found.hits:
        entry = forms.setdefault(hit.form.key, {"form": hit.form.key, "kind": hit.form.kind,
                                                "chosen": needle.chooses(hit.form), "rows": set(), "refs": []})
        if hit.label and not entry.get("shown"):
            entry["shown"] = hit.label
        entry["rows"].add((hit.store, hit.id))
        hits_of.setdefault(hit.form.key, []).append(hit)
    for key, entry in forms.items():
        entry["refs"] = _pick(hits_of[key])
    for key in sorted(chosen - set(forms)):
        forms[key] = {"form": key, "kind": "exact" if key == needle.key else "chosen", "chosen": True,
                      "rows": set(), "refs": []}
    ids = found.ids(needle)
    reached = {(store, row) for store, rows in ids.items() for row in rows}
    for entry in forms.values():
        # A kept form's count is what it alone would add: a row a chosen
        # form reaches goes anyway.
        entry["count"] = len(entry["rows"] if entry["chosen"] else entry["rows"] - reached)
    picked = [f for f in forms.values() if f["chosen"]]
    kept = sorted((f for f in forms.values() if not f["chosen"]), key=lambda f: (-f["count"], f["form"]))
    # Every chosen form is listed, never cut; the kept ones fill the card.
    listed = sorted(picked, key=lambda f: (-f["count"], f["form"])) + kept[:max(0, CARD_FORMS - len(picked))]
    for entry in listed:
        del entry["rows"]
    return {
        "fp": fingerprint(ids, chosen),
        "text": needle.text,
        "total": len(reached),
        "forms": listed,
        "more": len(kept) - (len(listed) - len(picked)),
        "own_only": found.own_only,
        "starts": found.starts,
        "apart": sorted(found.apart),
    }


def forget_mentions_note(arguments: Any, *, tenant_id: str) -> dict[str, Any] | None:
    """The approval card's note for a ``memory_forget_mentions`` call
    (``safety.card_notes``): :func:`mentions_inventory` under a code --
    ``forget_mentions_forms``, or ``forget_mentions_none`` when the chosen
    forms reach nothing anywhere. The fingerprint first. None when the call
    names no text or memory cannot be read. Blocking (the memory database)."""
    args = arguments if isinstance(arguments, dict) else {}
    text = str(args.get("text") or "").strip()
    if not text:
        return None
    seen = mentions_inventory(text, tenant_id=tenant_id, forms=args.get("forms"))
    if seen is None or seen.get("too_short"):
        return None
    code = "forget_mentions_forms" if seen["total"] else "forget_mentions_none"
    return {"fp": seen["fp"], "code": code, **{k: v for k, v in seen.items() if k != "fp"}}


# ── Examples, rendered when a card is shown ────────────────────────────

#: What a reference may name, store by store: the table, the columns it may
#: read and how it finds the row. Anything else in a reference reads nothing.
_SOURCES: dict[str, tuple[str, frozenset[str], str]] = {
    "episodes": ("episodes", frozenset({"user_text", "assistant_text", "summary_text"}),
                 "tier != 'forgotten'"),
    "facts": ("beliefs", frozenset({"subject", "predicate", "object"}), "1 = 1"),
    "archived": ("beliefs_archive", frozenset({"subject", "predicate", "object"}), "json_valid(original_belief_json)"),
    "summaries": ("memory_summaries", frozenset({"title", "summary_text"}), "status != 'forgotten'"),
    "changes": ("memory_changes", frozenset({"old_value", "new_value", "subject", "predicate"}), "1 = 1"),
    "groupings": ("graph_associations", frozenset({"group_root", "member", "label"}), "1 = 1"),
    "entities": ("entities", frozenset({"id", "name", "aliases_json", "metadata_json"}), "1 = 1"),
    "legacy_episodes": ("episodes_archive", frozenset({"user_text", "assistant_text", "summary_text"}), "1 = 1"),
}


def render_examples(note: dict[str, Any], *, tenant_id: str) -> dict[str, list[str]]:
    """The examples of a forget-by-text note (:func:`forget_mentions_note`),
    read now from where its references point in the card's own space
    (*tenant_id*: the caller passes the card's, never the viewer's), each
    around the form it shows and cut to :data:`PREVIEW_CHARS`: ``{form:
    [excerpt, ...]}``. A reference whose row is gone, is another row now, or
    no longer holds the form gives nothing. Read only; blocking."""
    from kazma_core.db.sqlite_session import connect_read_only
    from kazma_core.paths import primary_memory_db
    from kazma_core.spaces.scope import space_named_or_bound

    text = str(note.get("text") or "")
    forms = [f for f in note.get("forms") or [] if isinstance(f, dict)]
    if not text or not forms:
        return {}
    tenant = space_named_or_bound(tenant_id)
    needle = Needle.of(text, salt=tenant)
    starts = str(note.get("starts") or "start")
    apart = frozenset(str(k) for k in note.get("apart") or [])
    path = primary_memory_db()
    if not Path(path).is_file():
        return {}
    conn = connect_read_only(path)
    try:
        lessons: dict[str, str] | None = None
        out: dict[str, list[str]] = {}
        for form in forms:
            key = str(form.get("form") or "")
            for ref in form.get("refs") or []:
                if not (isinstance(ref, list) and len(ref) == 6 and isinstance(ref[1], int)):
                    continue
                store, place, mark, column, start = str(ref[0]), ref[1], str(ref[2]), str(ref[3]), ref[4]
                if store == "lessons":
                    if lessons is None:
                        from kazma_core.skills.self_improvement import lesson_items

                        lessons = {_mark(i): t for i, t in lesson_items(tenant)}
                    value = lessons.get(mark)
                elif store == "queue":
                    value = _queued_text(place, mark, column, tenant)
                else:
                    value = _stored_text(conn, store, place, mark, column, tenant)
                excerpt = _excerpt(needle, value, key, start if isinstance(start, int) else 0,
                                   prose=(store, column) in _PROSE, starts=starts, apart=apart)
                if excerpt:
                    out.setdefault(key, []).append(excerpt)
        return out
    finally:
        conn.close()


def _mark(row_id: object) -> str:
    """A row's id as a reference holds it: its hash, as a form found in an id
    is keyed (``mention_match.id_key``)."""
    return id_key(row_id).removeprefix("#")


def _stored_text(conn: sqlite3.Connection, store: str, place: int, mark: str, column: str,
                 tenant: str) -> str | None:
    source = _SOURCES.get(store)
    if source is None or column not in source[1]:
        return None
    table, _columns, where = source
    expr = f"json_extract(original_belief_json, '$.{column}')" if store == "archived" else column
    rows = _rows(conn, f"SELECT id, {expr} FROM {table} WHERE rowid = ? "  # nosec B608 - constants only
                       f"AND COALESCE(tenant_id, 'default') = ? AND {where}", (place, tenant))
    if not rows or _mark(rows[0][0]) != mark or rows[0][1] is None:
        return None
    return str(rows[0][1])


def _queued_text(place: int, mark: str, column: str, tenant: str) -> str | None:
    from kazma_core.db.sqlite_session import connect_read_only
    from kazma_core.paths import memory_ops_db

    if column not in ("user_text", "assistant_text") or not Path(memory_ops_db()).is_file():
        return None
    ops = connect_read_only(memory_ops_db())
    try:
        rows = _rows(ops, f"SELECT id, json_extract(payload_json, '$.{column}') FROM memory_task_queue "  # nosec B608 - column checked
                          "WHERE rowid = ? AND json_valid(payload_json) "
                          "AND COALESCE(json_extract(payload_json, '$.tenant_id'), 'default') = ?", (place, tenant))
    finally:
        ops.close()
    if not rows or _mark(rows[0][0]) != mark or rows[0][1] is None:
        return None
    return str(rows[0][1])


#: The columns written in sentences (:data:`_TEXT`): the rest are values.
_PROSE = frozenset({("episodes", "user_text"), ("episodes", "assistant_text"), ("episodes", "summary_text"),
                    ("legacy_episodes", "user_text"), ("legacy_episodes", "assistant_text"),
                    ("legacy_episodes", "summary_text"), ("summaries", "summary_text"), ("queue", "user_text"),
                    ("queue", "assistant_text"), ("lessons", "text")})


def _excerpt(needle: Needle, value: str | None, key: str, near: int, *, prose: bool = True,
             starts: str = "start", apart: frozenset[str] = frozenset()) -> str:
    """*value* on one line, cut to :data:`PREVIEW_CHARS` around the form
    *key* nearest *near* (a sentence start read as the card read it); "" when
    it no longer holds that form."""
    if not value:
        return ""
    found = [f for f in needle.find(value, prose=prose) + needle.find_id(value, name=True)
             if settled(needle, f.form, starts, apart).key == key]
    if not found:
        return ""
    hit = min(found, key=lambda f: abs(f.start - near))
    from kazma_core.memory.outside_source import quoted_excerpt

    if "<kazma:data" in value:
        # What a turn quoted from outside is a labelled quotation that keeps
        # its label wherever the example cuts it: cut where the text stands
        # as stored (its fences need their lines), then made one line (the
        # C5 review's High, its sibling).
        begin = max(0, min(hit.start - PREVIEW_CHARS // 3, len(value) - PREVIEW_CHARS))
        return " ".join(quoted_excerpt(value, begin, begin + PREVIEW_CHARS).split())
    line_start = hit.start
    flat = " ".join(value.split())
    # Where the form is on the one line: the text before it, with its spaces made one.
    at = len(" ".join(value[:line_start].split())) + (1 if line_start and value[line_start - 1].isspace() else 0)
    at = min(at, len(flat))
    if len(flat) <= PREVIEW_CHARS:
        return flat
    begin = max(0, min(at - PREVIEW_CHARS // 3, len(flat) - PREVIEW_CHARS))
    return quoted_excerpt(flat, begin, begin + PREVIEW_CHARS)
