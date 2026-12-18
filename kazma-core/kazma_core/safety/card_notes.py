"""What an approval card says about a call beyond its arguments, in English and Arabic.

A note is data the gate attaches to the card's payload (``card_notes``):
``{"code": <one of NOTE_TEXT>, ...its values}``. Every surface words it from
this table: the chat apps' cards (``kazma_gateway.agent_handler.hitl``) and
the swarm bus card (``swarm.safety``) through :func:`note_lines`; the web chat
card from the catalog (``chat.hitl_note_<code>``), which
``tests/test_outside_text_fetch.py`` holds equal to this table.

Notes (2026-11-11):

* ``outside_fetch`` -- the call fetches an address that came from text Kazma
  read (a page, a mail, a document), not from the user's message or a search
  result (``safety.outside_text_fetch``).
* ``outside_memory`` -- the turn's memory quotes outside text (a page, a
  file, a forward the user shared before), so every call with an effect asks,
  YOLO included (``safety.outside_text_fetch.memory_taint_asks``, the memory
  poisoning fix, 2026-12-01).
* ``already_done`` / ``repeat_unknown`` -- an action outside Kazma to the
  same place was already done in this chat, or tried with an outcome nobody
  knows: when, which tool, where -- never what it returned. Kazma never
  decides whether the call repeats it; the card asks
  (``agent.effect_journal.repeat_of``, 2026-12). ``note_where`` words the
  place.
* ``git_programs`` -- the repository configures programs git runs for this
  command: hooks, filter and diff drivers, an ssh command, a pager
  (``safety.git_repo_programs``).
* ``forget_mentions_forms`` / ``forget_mentions_none`` -- a forget by text:
  every form the memory holds ("عمر", "وعمر", "العمر"), each with what it
  touches, what kind of form it is, and forgotten or kept; how to choose others (``memory.forget_by_text``; the
  recall fixes' reviews, 2026-12-02: the forget is final, and the card named
  the word alone). The note carries references to its examples, never their
  text: the web renders them live; a chat app's card says where they are.
  Its lines come from the ``forget_*`` texts.

Why a card asked (2026-12-18, the owner's "Yes, add the reason": a card that
said only "generate_image · Approve" read as random). Every reason the chat
graph's tool worker cards a call for is a note of :data:`REASON_CODES`, set
where the decision is made (``graph_tool_worker._ask``, which every call the
card holds goes through) and said on every surface from this table:
``outside_fetch``, ``outside_memory``, ``already_done`` / ``repeat_unknown``
above; ``repeat_unread`` (whether it repeats an earlier action could not be
read); ``git_write``; ``answered_card`` (a call an answered card showed); and
the approval floor's reasons (``hitl.FLOOR_REASONS``: ``always_ask``,
``mcp_outside_space``, ``mcp_not_allowlisted``, ``set_to_ask``, ``risk_tier``,
``unclassified``). A reason is its code and at most a host: never a memory's
words, an argument or anything of another space. On a card of several calls,
a reason that is not every call's names its tools (``of``,
:func:`reason_notes`).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["NOTE_TEXT", "REASON_CODES", "card_fields", "card_language", "forget_card_fits", "forget_fingerprints",
           "forget_not_shown", "forget_note_fingerprints", "forget_shown", "is_forget_note", "is_reason",
           "note_lines", "reason_notes"]

#: code -> {"en": ..., "ar": ...}. ``{host}`` / ``{items}`` are filled from the note.
NOTE_TEXT: dict[str, dict[str, str]] = {
    "outside_fetch": {
        "en": "This address came from text Kazma read, not from you or a search result: {host}",
        "ar": "هذا العنوان جاء من نص قرأته كاظمه، لا منك ولا من نتيجة بحث: {host}",
    },
    "outside_memory": {
        "en": "This chat recalled a memory that quotes outside text (a web page, a file or a forward), so Kazma "
              "asks before each action.",
        "ar": "استدعت هذه المحادثة ذكرى تقتبس نصًا من الخارج (صفحة ويب أو ملف أو رسالة محوّلة)، لذلك تستأذنك "
              "كاظمه قبل كل إجراء.",
    },
    "repeat_unread": {
        "en": "Kazma could not check whether this repeats something done earlier in this chat, so it will not "
              "run it now; it asks again once it can check.",
        "ar": "لم تستطع كاظمه التحقق إن كان هذا يكرر شيئًا تم من قبل في هذه المحادثة، لذلك لن تنفّذه الآن، "
              "وستسأل مرة أخرى حين تستطيع التحقق.",
    },
    # The same words as the chat apps' gateway.hitl.asks_every_time, which a
    # card that carries no reasons (an older one) still says.
    "always_ask": {
        "en": "This tool asks you every time: YOLO and grants cannot skip it.",
        "ar": "هذه الأداة تطلب موافقتك في كل مرة: لا يتخطاها YOLO ولا الأذونات.",
    },
    "git_write": {
        "en": "This git command changes the repository, so it asks every time, YOLO included.",
        "ar": "أمر git هذا يغيّر المستودع، لذلك يطلب موافقتك في كل مرة، حتى في وضع YOLO.",
    },
    "set_to_ask": {
        "en": "This tool is on the list of tools that require approval (Settings), so it asks first.",
        "ar": "هذه الأداة في قائمة الأدوات التي تتطلب موافقة (الإعدادات)، لذلك تطلب موافقتك أولًا.",
    },
    "risk_tier": {
        "en": "This tool is marked as risky, so it asks before it runs.",
        "ar": "هذه الأداة مصنّفة خطرة، لذلك تطلب موافقتك قبل أن تعمل.",
    },
    "unclassified": {
        "en": "Kazma has no risk level for this tool, so it asks before it runs.",
        "ar": "لا تعرف كاظمه درجة خطورة هذه الأداة، لذلك تطلب موافقتك قبل أن تعمل.",
    },
    "mcp_not_allowlisted": {
        "en": "This tool comes from a connected MCP server and is not on the list of its tools that run "
              "without asking.",
        "ar": "هذه الأداة من خادم MCP متصل، وليست في قائمة أدواته التي تعمل دون موافقة.",
    },
    "mcp_outside_space": {
        "en": "In this space every tool from a connected MCP server asks first.",
        "ar": "في هذه المساحة تطلب كل أداة من خادم MCP متصل موافقتك أولًا.",
    },
    "answered_card": {
        "en": "This call was on a card that was already answered, and that answer decides it.",
        "ar": "كان هذا الاستدعاء في بطاقة أُجيب عنها، وتلك الإجابة هي التي تقرّر أمره.",
    },
    # A reason of some of a card's several calls: which ones.
    "reason_of": {
        "en": "{reason} ({tools})",
        "ar": "{reason} ({tools})",
    },
    "git_programs": {
        "en": "This repository sets programs git runs for this command: {items}",
        "ar": "هذا المستودع يحدد برامج يشغّلها git لهذا الأمر: {items}",
    },
    "readd_deletes": {
        "en": "You asked to re-add or schedule posts; this deletes published ones.",
        "ar": "طلبت إعادة إضافة المنشورات أو جدولتها؛ هذا يحذف منشورات منشورة.",
    },
    "already_done": {
        "en": "Already done at {when}: {tool}{where}. Do this one too?",
        "ar": "تم هذا من قبل في {when}: {tool}{where}. هل تنفّذ هذا أيضًا؟",
    },
    "repeat_unknown": {
        "en": "Tried at {when}: {tool}{where}, and whether it happened is unknown. Send it again, say it went "
              "out, or skip it.",
        "ar": "جرت محاولة في {when}: {tool}{where}، ولا يُعرف إن تمت. أرسله مرة أخرى، أو قل إنه تم إرساله، أو تخطَّه.",
    },
    "note_where": {
        "en": " to {destination}",
        "ar": " إلى {destination}",
    },
    "forget_mentions_forms": {
        "en": "Forget everything that mentions \u201c{text}\u201d. What it forgets for good: {total}. "
              "Every form of the words in memory (✓ forgotten, ○ kept):",
        "ar": "نسيان كل ما يذكر \u201c{text}\u201d. ما سينساه نهائيًا: {total}. كل صيغ الكلمات في الذاكرة "
              "(✓ تُنسى، ○ تبقى):",
    },
    "forget_mentions_none": {
        "en": "Forget everything that mentions \u201c{text}\u201d. Nothing would be forgotten now.",
        "ar": "نسيان كل ما يذكر \u201c{text}\u201d. لن يُنسى شيء الآن.",
    },
    "forget_not_shown": {
        "en": "Nothing was forgotten: this card's forms were not shown here. Answer it where every form it "
              "forgets is listed (the chat, a chat app, the terminal UI or kazma ask).",
        "ar": "لم يُنسَ شيء: صيغ هذه البطاقة لم تُعرض هنا. أجب عليها حيث تُعرض كل صيغة تُنسى (المحادثة، "
              "تطبيق المحادثة، واجهة الطرفية أو kazma ask).",
    },
    "forget_receipt_stale": {
        "en": "Nothing was forgotten: this approval's receipt does not match this card now. "
              "Check its forms here and approve again.",
        "ar": "لم يُنسَ شيء: إيصال هذه الموافقة لا يطابق هذه البطاقة الآن. راجع صيغها هنا ووافق مرة أخرى.",
    },
    "forget_form_chosen": {"en": "✓ {form} — {count}, {kind}", "ar": "✓ {form} — {count}، {kind}"},
    "forget_form_kept": {"en": "○ {form} — {count}, {kind}", "ar": "○ {form} — {count}، {kind}"},
    "forget_form_none_now": {"en": "none now", "ar": "لا شيء الآن"},
    "forget_kind_exact": {"en": "the words as written", "ar": "الكلمات كما كُتبت"},
    "forget_kind_chosen": {"en": "chosen", "ar": "مختارة"},
    "forget_kind_start": {"en": "a capital that starts a sentence", "ar": "حرف كبير في أول جملة"},
    "forget_kind_case": {"en": "another case", "ar": "بحالة أحرف أخرى"},
    "forget_kind_spelling": {"en": "another spelling", "ar": "بكتابة أخرى"},
    "forget_kind_joined": {"en": "written joined or apart", "ar": "موصولة أو مفصولة"},
    "forget_kind_prefixed": {"en": "with a prefix", "ar": "مع سابقة"},
    "forget_kind_article": {"en": "with or without the article", "ar": "مع أل التعريف أو دونها"},
    "forget_kind_attached": {"en": "inside a handle or beside digits", "ar": "داخل معرّف أو بجانب أرقام"},
    "forget_kind_id": {"en": "in a name or id Kazma keeps", "ar": "في اسم أو معرّف تحفظه كاظمه"},
    "forget_kind_other_alphabet": {"en": "the name in the other alphabet", "ar": "الاسم بالحروف الأخرى"},
    "forget_forms_more": {"en": "Forms not listed here: {more}.", "ar": "صيغ لم تُذكر هنا: {more}."},
    "forget_own_only": {
        "en": "In this shared space it forgets only your own messages and the facts about you; "
              "the space's owner can forget the rest.",
        "ar": "في هذه المساحة المشتركة تُنسى رسائلك أنت والحقائق عنك فقط؛ ويستطيع مالك المساحة نسيان الباقي.",
    },
    "forget_too_many": {
        "en": "Too many forms to show here: narrow the request, or answer this card in Kazma's web chat, "
              "which lists every form it forgets.",
        "ar": "الصيغ أكثر مما تتسع له هذه البطاقة: ضيّق الطلب، أو أجب على البطاقة في محادثة كاظمه على الويب، "
              "فهي تعرض كل صيغة تُنسى.",
    },
    "forget_turn_facts": {
        "en": "Each memory forgotten takes with it the facts its message taught.",
        "ar": "كل ذكرى تُنسى تُنسى معها الحقائق التي تعلّمتها كاظمه من رسالتها.",
    },
    "forget_examples_web": {
        "en": "Examples of each form are on this card in Kazma's web chat.",
        "ar": "أمثلة كل صيغة في هذه البطاقة في محادثة كاظمه على الويب.",
    },
    "forget_forms_choose": {
        "en": "To forget other forms, deny, and tell Kazma which forms to forget.",
        "ar": "لنسيان صيغ أخرى، ارفض، وقل لـ كاظمه أي الصيغ يُنسى.",
    },
}

#: The notes of a forget by text: a header, then one line per form, then how
#: to choose others (:func:`_forget_lines`).
_FORGET_NOTES = ("forget_mentions_forms", "forget_mentions_none")

#: The notes that say why a card asked: one for each reason the tool worker
#: cards a call for (``graph_tool_worker._ask``; ``hitl.FLOOR_REASONS`` are
#: the approval floor's). ``tests/test_approval_card_says_why.py`` holds
#: every one to a reason the tool worker gives and to its words here.
REASON_CODES: frozenset[str] = frozenset({
    "outside_fetch", "outside_memory", "already_done", "repeat_unknown", "repeat_unread", "git_write",
    "answered_card", "always_ask", "mcp_outside_space", "mcp_not_allowlisted", "set_to_ask", "risk_tier",
    "unclassified",
})

#: Reasons whose note names its own call (when, which tool, where): one per
#: call, never merged with another's.
_REASONS_PER_CALL = frozenset({"already_done", "repeat_unknown"})

#: Between the tools a reason of several calls names, by language.
_TOOLS_SEPARATOR = {"en": ", ", "ar": "، "}

#: Texts of the table that are parts of another note's line, never a note.
_PARTS_OF_NOTES = frozenset({"note_where", "reason_of"})


def is_reason(note: Any) -> bool:
    """Whether *note* says why its card asked (:data:`REASON_CODES`)."""
    return isinstance(note, dict) and note.get("code") in REASON_CODES


def reason_notes(calls: list[tuple[str, list[dict[str, Any]]]]) -> list[dict[str, Any]]:
    """The notes that say why a card asked, from each of its calls' reasons
    (``(tool, reasons)`` per call, in the card's order): the same reason of
    several calls is one note, and on a card of several calls a reason that
    is not every call's names its tools (``of``). A repeat's note names its
    own call and stays one per call."""
    out: list[dict[str, Any]] = []
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    held: dict[tuple[str, str], list[int]] = {}
    for at, (_tool, reasons) in enumerate(calls):
        for reason in reasons:
            if not is_reason(reason):
                continue
            code = str(reason["code"])
            if code in _REASONS_PER_CALL:
                out.append(dict(reason))
                continue
            key = (code, str(reason.get("host") or ""))
            if key not in merged:
                merged[key] = dict(reason)
                held[key] = []
                out.append(merged[key])
            if at not in held[key]:
                held[key].append(at)
    if len(calls) > 1:
        for key, note in merged.items():
            if len(held[key]) < len(calls):
                tools = [str(calls[at][0]) for at in held[key]]
                note["of"] = [tool for i, tool in enumerate(tools) if tool and tool not in tools[:i]]
    return out


def card_language(user_text: str | None) -> str:
    """``"ar"``, ``"en"``, or ``""`` (both) for the message a card answers."""
    from kazma_core.language_lock import detect_user_language

    lang = detect_user_language(user_text or "")
    return lang if lang in ("ar", "en") else ""


#: How long a forget by text's note may be in one language on a chat app's
#: card: forms past it are counted with those not listed (Discord takes
#: 2,000 characters a message, Telegram 4,096; the card names the call too).
_FORGET_BUDGET = 1200


def _forget_kind(form: dict[str, Any], lang: str) -> str:
    """What a form is, in *lang*: its kind (``mention_match.KINDS``)."""
    kind = str(form.get("kind") or "exact").replace(" ", "_")
    return NOTE_TEXT.get(f"forget_kind_{kind}", NOTE_TEXT["forget_kind_chosen"])[lang]


def _number(value: Any) -> int:
    return int(value) if isinstance(value, int) or str(value or "").isdigit() else 0


def _forms_of(note: dict[str, Any]) -> list[dict[str, Any]]:
    forms = note.get("forms")
    return [f for f in forms if isinstance(f, dict)] if isinstance(forms, list) else []


def _form_text(form: dict[str, Any]) -> str:
    """A form as a card names it: its key, and for a form found in a name or
    id what the person can read of it first ("omar_… (#3f2a1b9c)")."""
    key = str(form.get("form") or "")
    shown = str(form.get("shown") or "")
    return f"{shown} ({key})" if shown and shown != key else key


def _form_line(form: dict[str, Any], lang: str) -> str:
    count = _number(form.get("count"))
    return NOTE_TEXT["forget_form_chosen" if form.get("chosen") else "forget_form_kept"][lang].format(
        form=_form_text(form), kind=_forget_kind(form, lang),
        count=str(count) if count else NOTE_TEXT["forget_form_none_now"][lang])


def _chosen_fit(note: dict[str, Any], lang: str, budget: int) -> bool:
    """Whether every chosen form of a forget-by-text note fits *budget* in *lang*."""
    head = len(NOTE_TEXT[str(note.get("code"))][lang]) + 8
    return head + sum(len(_form_line(f, lang)) + 1 for f in _forms_of(note) if f.get("chosen")) <= budget


def _budgets(lang: str) -> list[tuple[str, int]]:
    """The languages a chat app's card is worded in, each with its budget."""
    if lang in ("ar", "en"):
        return [(lang, _FORGET_BUDGET)]
    return [("ar", _FORGET_BUDGET // 2), ("en", _FORGET_BUDGET // 2)]


def card_fields(card: Any) -> dict[str, Any]:
    """What every surface that carries an approval card carries of it beside
    its tool and arguments: its notes (a forget by text's forms above all),
    their language, the jail note and what its message says beyond the call
    (``message_note``, "" for nothing more) -- the live chat frame, the pending list
    and its checkpoint fallback alike. The chat's live frame copied a fixed
    set of fields and dropped them: a forget card drew no form there, and its
    approval could only be refused (the recall fixes' recheck, 2026-12-03).
    {} for what is not a card."""
    if not isinstance(card, dict):
        return {}
    out: dict[str, Any] = {}
    notes = [n for n in card.get("card_notes") or () if isinstance(n, dict)]
    if notes:
        out["card_notes"] = notes
    if card.get("card_lang"):
        out["card_lang"] = str(card["card_lang"])
    if isinstance(card.get("jail_note"), str) and card["jail_note"]:
        out["jail_note"] = card["jail_note"]
    if isinstance(card.get("message_note"), str):
        out["message_note"] = card["message_note"]
    if isinstance(card.get("effect_card"), dict):
        # A repeat card: its answers and the receipts it asks about, so every
        # surface draws its own buttons (``effect_journal.repeat_of``).
        out["effect_card"] = card["effect_card"]
    return out


def is_forget_note(note: Any) -> bool:
    """Whether *note* is a forget by text's (its forms, or that it forgets
    nothing now): the one test every reader of a card's notes asks."""
    return isinstance(note, dict) and note.get("code") in _FORGET_NOTES


def forget_note_fingerprints(notes: Any) -> dict[str, str]:
    """The fingerprint each forget note in *notes* carries, by its call: what
    a surface that renders the notes draws ({} with none)."""
    return {str(n["call"]): str(n["fp"]) for n in (notes if isinstance(notes, list) else [])
            if is_forget_note(n) and n.get("call") and n.get("fp")}


def forget_fingerprints(card: Any) -> dict[str, str]:
    """The fingerprints a card's forgets by text carry, by call
    (``forget_fp``; ``memory.forget_by_text.fingerprint``): {} for any other
    card."""
    shown = card.get("forget_fp") if isinstance(card, dict) else None
    return {str(k): str(v) for k, v in shown.items() if v} if isinstance(shown, dict) else {}


def forget_not_shown(card: Any, shown: Any) -> str:
    """Why an approval of *card* may not run its forget by text: the surface
    that took it did not show every form it forgets -- *shown*, the
    fingerprints it rendered (``forget_fp``, by call), holds each of the
    card's. "" when nothing is refused. In the card's language (both when
    it has none). Every approval surface asks it at its decision point
    (the recall fixes' xhigh recheck: the terminal UI, ``kazma ask`` and ACP
    approved a forget card that showed the word alone)."""
    wanted = forget_fingerprints(card)
    got = shown if isinstance(shown, dict) else {}
    if all(str(got.get(call) or "") == fp for call, fp in wanted.items()):
        return ""
    lang = str(card.get("card_lang") or "") if isinstance(card, dict) else ""
    words = NOTE_TEXT["forget_not_shown"]
    return words[lang] if lang in ("ar", "en") else f"{words['ar']}\n{words['en']}"


def forget_receipt_stale(card: Any) -> str:
    """Why an approval of *card* that came with a receipt may not run its
    forget: the receipt does not match this card now -- the card was
    refreshed, the server restarted, or the receipt was another session's
    -- so check the forms here and approve again. Worded for each (the
    recheck of 6431a0629's nit). Said apart from :func:`forget_not_shown`,
    which tells the reader to go elsewhere (section 59). In the card's
    language (both when it has none)."""
    lang = str(card.get("card_lang") or "") if isinstance(card, dict) else ""
    words = NOTE_TEXT["forget_receipt_stale"]
    return words[lang] if lang in ("ar", "en") else f"{words['ar']}\n{words['en']}"


#: Of a note, what the chat store and the turn journal keep (a reference):
#: its code, and a forget's call and fingerprint (a hash of what it forgets).
_REFERENCE_KEYS = ("call", "fp")


def _note_reference(note: Any) -> dict[str, Any]:
    """*note* as the chat keeps it: its code and a forget's call and
    fingerprint, marked ``ref``. The page draws the whole note again from
    the pending list when the card is shown."""
    if not isinstance(note, dict):
        return {}
    ref: dict[str, Any] = {"code": str(note.get("code") or ""), "ref": True}
    for key in _REFERENCE_KEYS:
        if note.get(key):
            ref[key] = str(note[key])
    # The tools a reason of several calls names: the card keeps their names
    # anyway (its ``tools``), and a reason with no value is drawn from its
    # reference alone (the chat page's _hitlCardNoteHtml).
    if is_reason(note) and isinstance(note.get("of"), list):
        ref["of"] = [str(tool) for tool in note["of"]]
    return ref


def _card_for_storage(card: Any) -> Any:
    """*card* as the chat store (a turn's parts) and the turn journal keep
    it: each note a reference (:func:`_note_reference`). A forget by text's
    forms and a repository's settings stay in the gate registry alone, which
    ``memory_stores`` declares; the chat kept a third copy of the forms, one
    no forget reached, and the settings unmasked (the xhigh review of
    c0e526477, section 15 I). Anything else is returned as it is."""
    if not isinstance(card, dict) or not isinstance(card.get("card_notes"), list) or not card["card_notes"]:
        return card
    return {**card, "card_notes": [ref for note in card["card_notes"] if (ref := _note_reference(note))]}


#: The chat store's mark that its cards keep their notes as references (the
#: rewrite in ``kazma_ui.session_manager``), kept in the store so a restore
#: brings back its own: a SQLite chat file's ``PRAGMA user_version``...
CHAT_NOTES_AS_REFERENCES_VERSION = 1
#: ...and on Postgres, a settings row in the same database. A writer that
#: brings in chats it cannot vouch for (an importer of rows) clears it.
CHAT_NOTES_AS_REFERENCES_KEY = "system.chat_store.card_notes_as_references"
#: A retired mark: a file in the data dir, which a restore did not bring
#: back with the chats (the recheck of f14852a7d). Removed at a start.
RETIRED_CHAT_NOTES_MARK = "chat_card_notes.v1"
#: The stored chats whose text holds a card's notes and does not read, by
#: "space/chat id", beside the mark: the store is marked as done but for
#: them, and each is alerted once (:func:`note_unreadable_chats`; the
#: recheck of 7edff6f32: they were alerted at every start, for good).
CHAT_NOTES_UNREADABLE_KEY = "system.chat_store.card_notes_unreadable"
#: How many of them an alert names.
_UNREADABLE_NAMED = 10


def note_unreadable_chats(names: list[str] | set[str], *, every: bool) -> bool:
    """Record the stored chats (*names*, "space/chat id") whose text holds a
    card's notes and does not read as JSON, and alert those not recorded
    before, once, with what the operator can do. *every*: *names* is every
    such chat the start's rewrite found (it replaces the record; none
    clears it); else they are added to it (a space brought in). Whether a
    new one was alerted. Blocking: a settings write and the alert."""
    from kazma_core.config_store import get_config_store

    found = set(names)
    before: set[str] = set()

    def updated(held: Any) -> list[str] | None:
        before.clear()
        before.update(str(name) for name in (held or ()) if isinstance(held, list))
        kept = found if every else before | found
        return sorted(kept) or None

    get_config_store().atomic_update(CHAT_NOTES_UNREADABLE_KEY, updated, category="internal")
    new = sorted(found - before)
    if not new:
        return False
    _say_unreadable(new)
    return True


def _say_unreadable(new: list[str]) -> None:
    """The alert for chats newly found unreadable (section 33), naming them
    and saying what the operator can do."""
    from kazma_core.observability.ops_alerts import alert

    named = ", ".join(new[:_UNREADABLE_NAMED])
    if len(new) > _UNREADABLE_NAMED:
        named += f" and {len(new) - _UNREADABLE_NAMED} more"
    sent = alert(
        "chat.card_notes_unrewritten",
        "Stored chats still keep approval cards' notes whole: rewriting them failed.",
        f"{len(new)} stored chats hold approval cards' notes and do not read as JSON, so they cannot be rewritten "
        f"(space/chat id): {named}. A forget's forms and a repository's settings may stay in their stored text, "
        "which the past-chat search reads. Each opens empty: delete it from the chat list, or restore it from a "
        "backup made before it broke. This is said once for each chat.",
        severity="warn",
    )
    if not sent:
        logger.warning("The alert for %d unreadable stored chats could not be sent: the log names each",
                       len(new))


def chat_rows_as_references(value: Any, *, unread: Callable[[], None] | None = None) -> Any:
    """A stored chat's messages or spooled save (JSON text, or decoded) with
    every card's notes as references; *value* itself when nothing in it
    changes or it does not decode. What an importer of chat rows writes.

    Text that holds a card's notes and does not decode is kept as it is,
    and said: a WARNING, and *unread* is called, so the importer can leave
    the store's mark for the start's rewrite to read it again and alert
    (the recheck of 25b85517d: it was kept in silence)."""
    import json

    if not isinstance(value, str) or '"card_notes"' not in value:
        return value
    try:
        held = json.loads(value)
    except ValueError:
        logger.warning("A chat row brought in holds approval cards' notes and does not read as JSON "
                       "(%d characters): it is kept as it is, its notes possibly whole", len(value))
        if unread is not None:
            unread()
        return value
    kept = cards_for_storage(held)
    return value if kept == held else json.dumps(kept, ensure_ascii=False)


#: How deep :func:`cards_for_storage` looks for a card: a turn's parts, a
#: frame's view and its views' payloads are a few levels down.
_STORAGE_DEPTH = 8


def cards_for_storage(value: Any, _depth: int = 0) -> Any:
    """*value* -- a frame, a turn's parts, a chat's messages -- with every
    card in it as a store keeps it (:func:`_card_for_storage`): the card
    itself, a part's payload, a view's and every view's payload. The one
    reader of what the chat store and the turn journal keep (the recheck of
    6431a0629: the journal took its copy before the gate view added the
    views, whose payloads held the forms whole)."""
    if _depth > _STORAGE_DEPTH:
        return value
    if isinstance(value, dict):
        out = {key: cards_for_storage(item, _depth + 1) for key, item in value.items()}
        return _card_for_storage(out) if isinstance(out.get("card_notes"), list) else out
    if isinstance(value, list):
        return [cards_for_storage(item, _depth + 1) for item in value]
    return value


def forget_shown(card: Any, lang: str = "") -> dict[str, str]:
    """What a surface that renders *card*'s notes (:func:`note_lines`) and
    has room for them (:func:`forget_card_fits`) reports it showed: each of
    the card's forget fingerprints that a forget note of the card draws --
    the note of that call, with that fingerprint; {} when it cannot show
    every chosen form. A fingerprint no note draws was not shown (a card
    whose notes were lost reported every fingerprint as shown: the high
    review's L4)."""
    if not isinstance(card, dict) or not forget_card_fits(card.get("card_notes"), lang):
        return {}
    drawn = forget_note_fingerprints(card.get("card_notes"))
    return {call: fp for call, fp in forget_fingerprints(card).items() if drawn.get(call) == fp}


def forget_card_fits(notes: Any, lang: str = "") -> bool:
    """Whether a chat app's card can list every form a forget by text would
    forget (each chosen form, never cut). A card that cannot is refused there
    (no approve), and says so: the web card lists every one."""
    for note in notes if isinstance(notes, list) else []:
        if is_forget_note(note):
            if not all(_chosen_fit(note, code, budget) for code, budget in _budgets(lang)):
                return False
    return True


def _forget_lines(note: dict[str, Any], lang: str, *, budget: int = _FORGET_BUDGET) -> str:
    """A forget by text's note in *lang* (one of "ar", "en") as a chat app
    shows it: its header; every chosen form, never cut -- or, when they do
    not all fit *budget*, that there are too many to show here (the card is
    then refused on the chat app, :func:`forget_card_fits`); the kept forms
    that fit, the rest counted; whose memories in a shared space; that a
    memory forgotten takes its message's facts; where the examples are (the
    web renders them live; a chat app's message keeps no memory's words);
    and how to choose other forms."""
    lines = [NOTE_TEXT[str(note.get("code"))][lang].format(total=str(_number(note.get("total"))),
                                                           text=str(note.get("text") or ""))]
    forms = _forms_of(note)
    chosen = [f for f in forms if f.get("chosen")]
    kept = [f for f in forms if not f.get("chosen")]
    more = _number(note.get("more"))
    if not _chosen_fit(note, lang, budget):
        lines.append(NOTE_TEXT["forget_too_many"][lang])
        more += len(kept)
        kept = []
    else:
        lines += [_form_line(f, lang) for f in chosen]
    used = sum(len(line) + 1 for line in lines)
    for at, form in enumerate(kept):
        line = _form_line(form, lang)
        if used + len(line) > budget:
            more += len(kept) - at
            break
        lines.append(line)
        used += len(line) + 1
    if more:
        lines.append(NOTE_TEXT["forget_forms_more"][lang].format(more=more))
    if note.get("own_only"):
        lines.append(NOTE_TEXT["forget_own_only"][lang])
    if _number(note.get("total")):
        lines.append(NOTE_TEXT["forget_turn_facts"][lang])
    if forms:
        lines.append(NOTE_TEXT["forget_examples_web"][lang])
        lines.append(NOTE_TEXT["forget_forms_choose"][lang])
    return "\n".join(lines)


def _note_text(note: dict[str, Any], lang: str) -> str:
    """One note in *lang*: ``"ar"``, ``"en"``, or both (Arabic first) for ``""``."""
    code = str(note.get("code") or "")
    text = NOTE_TEXT.get(code)
    if text is None or code in _PARTS_OF_NOTES:
        return ""
    if code in _FORGET_NOTES:
        if lang in ("ar", "en"):
            return _forget_lines(note, lang)
        half = _FORGET_BUDGET // 2
        return f"{_forget_lines(note, 'ar', budget=half)}\n{_forget_lines(note, 'en', budget=half)}"
    items = note.get("items") or []
    destination = " ".join(str(note.get("destination") or "").split())

    def values(each: str) -> dict[str, str]:
        return {
            "host": str(note.get("host") or ""),
            "items": "; ".join(str(i) for i in items) if isinstance(items, list) else str(items),
            "when": str(note.get("when") or ""),
            "tool": str(note.get("tool") or ""),
            # Where it went, when the call names it (a repeat's note).
            "where": NOTE_TEXT["note_where"][each].format(destination=destination) if destination else "",
        }

    of = [str(tool) for tool in note.get("of") or () if tool] if isinstance(note.get("of"), list) else []

    def worded(each: str) -> str:
        line = text[each].format(**values(each))
        if of:
            # Which of the card's calls the reason is about.
            line = NOTE_TEXT["reason_of"][each].format(reason=line, tools=_TOOLS_SEPARATOR[each].join(of))
        return line

    if lang in ("ar", "en"):
        return worded(lang)
    return f"{worded('ar')}\n{worded('en')}"


def note_lines(notes: Any, lang: str = "", *, reasons: bool | None = None, public: bool = False) -> list[str]:
    """Every note of a card's ``card_notes``, worded, in order. *reasons*:
    True for only the notes that say why it asked (:func:`is_reason`), False
    for only the others. *public*: the card is a public action's, whose own
    words say it asks every time, so ``always_ask`` is not said again."""
    if not isinstance(notes, list):
        return []
    out = []
    for note in notes:
        if not isinstance(note, dict) or (reasons is not None and is_reason(note) is not reasons):
            continue
        if public and note.get("code") == "always_ask":
            continue
        line = _note_text(note, lang)
        if line:
            out.append(line)
    return out
