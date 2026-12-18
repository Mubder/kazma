"""Every way a chat app hands on a message reads a typed Help request first.

The Kazma Guide's second re-review (2026-12-18,
``G:/KazmaAudit/guide-rereview2-astra``, H1 and H6, High): Slack's history
polling had its own copy of the media step, without the Help branch Socket
Mode had. A voice note's transcript went before a typed "/help <question>"
caption, so the question was logged at INFO and, with a task running,
steered into its inbox. The one rule: a typed Help request goes on with its
words alone, before any media work (``guide_command.help_as_typed``), and no
log line shows its words but through ``receive_log.logged_text``.

The gate finds every receive path in ``kazma_gateway`` by its code -- a
function that puts an inbound message on the gateway's queue (or calls an
adapter's ``_enqueue``), the queue named however the code names it: a
local alias, an alias of one, an attribute bound to it, an argument
annotated as one, its ``put_nowait`` handed on to be called later (the
Guide re-review 3, F4) -- and each must be declared in
:data:`RECEIVE_PATHS`:

* ``typed``: a person's own words, with any file, caption or voice note.
  Driven here through the adapter's real code from its transport's entry
  (Socket Mode, history polling, the gateway's MESSAGE_CREATE, Telegram's
  one update entry for polling and webhook, WhatsApp's webhook reader)
  with "/help <question>" sent beside an audio note and a file: nothing is
  fetched or transcribed, the question is in no log line at any level, and
  the message is handed on as Help. Controls: the same entry with ordinary
  words transcribes or fetches (the driver reaches the media code), and an
  edit carrying a Help caption is handed on by no path.
* ``words_only``: a press on one of Kazma's own buttons, or a native slash
  command: no file can ride it -- every message it builds has no
  attachments (by keyword, in their place among the positional arguments,
  from a splat, or set afterwards) and it calls no media step (checked on
  its code).
* ``helper``: puts what declared paths built (WhatsApp's ``_enqueue``).

A new path fails the gate until it is declared and, if typed, driven.
Each driven case failed at a9db56ac4 for Slack's polling; the others are
the class gate's coverage (they passed there).
"""

from __future__ import annotations

import ast
import asyncio
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from kazma_gateway import guide_command
from tests.test_guide_understanding import rendered_log

ROOT = Path(__file__).resolve().parents[1]
GATEWAY = ROOT / "kazma-gateway" / "kazma_gateway"
QUESTION = "where is the private pear canary 1846"

#: Every receive path of every chat app, by ``module:qualified name``.
RECEIVE_PATHS: dict[str, str] = {
    "adapters/discord.py:DiscordAdapter._process_and_enqueue": "typed",
    "adapters/discord.py:DiscordAdapter._handle_interaction": "words_only",
    "adapters/discord_commands.py:handle": "words_only",
    "adapters/slack.py:SlackAdapter._finalize_event": "typed",
    "adapters/slack.py:SlackAdapter._handle_message": "typed",
    "adapters/slack.py:SlackAdapter._listen_socket_mode": "words_only",
    "adapters/slack_commands.py:handle": "words_only",
    "adapters/telegram.py:TelegramAdapter._process_update": "typed",
    "adapters/telegram.py:TelegramAdapter._handle_callback_query": "words_only",
    "adapters/whatsapp.py:WhatsAppAdapter._process": "typed",
    "adapters/whatsapp.py:WhatsAppAdapter._button": "words_only",
    "adapters/whatsapp.py:WhatsAppAdapter._enqueue": "helper",
}

#: The media steps a message's files and voice notes go through.
_MEDIA = frozenset({"_read_media", "_prefetch_private_files", "_maybe_transcribe_audio", "transcribe_message",
                    "transcribe_inbound_message", "download_media", "_handle_voice_message",
                    "_handle_media_message", "download_audio_bytes", "transcribe_audio"})


def _is_queue(node: ast.AST | str, aliases: frozenset[str]) -> bool:
    """Whether *node* (or its code) reads as an inbound queue: its code names
    a queue, or it is a name or attribute bound to one (*aliases*)."""
    text = node if isinstance(node, str) else ast.unparse(node)
    return "queue" in text.lower() or text in aliases


def _hands_on(node: ast.AST, aliases: frozenset[str] = frozenset()) -> bool:
    """Whether *node* puts a message on a queue -- a call of its ``put`` or
    ``put_nowait``, or the bound method handed on to be called later
    (``call_soon_threadsafe(queue.put_nowait, msg)``) -- or names ``_enqueue``.
    A queue is any expression naming one, or a name bound to one
    (*aliases*: ``inbox = self._queue`` then ``inbox.put(msg)``, the Guide
    re-review 3, F4)."""
    if not isinstance(node, ast.Attribute):
        return False
    return node.attr == "_enqueue" or (node.attr in ("put", "put_nowait") and _is_queue(node.value, aliases))


def _bindings(node: ast.AST) -> list[tuple[ast.AST, ast.AST]]:
    """``(target, value)`` of each name or attribute *node* binds: an
    assignment (also of a tuple, pair by pair), an annotated one, a walrus,
    a ``with ... as``; an argument annotated as a queue binds itself."""
    pairs: list[tuple[ast.AST, ast.AST]] = []
    if isinstance(node, ast.Assign):
        for target in node.targets:
            if isinstance(target, (ast.Tuple, ast.List)) and isinstance(node.value, (ast.Tuple, ast.List)):
                pairs.extend(zip(target.elts, node.value.elts, strict=False))
            else:
                pairs.append((target, node.value))
    elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
        pairs.append((node.target, node.value))
    elif isinstance(node, ast.withitem) and node.optional_vars is not None:
        pairs.append((node.optional_vars, node.context_expr))
    elif isinstance(node, ast.arg) and node.annotation is not None:
        pairs.append((ast.Name(id=node.arg), node.annotation))
    return [(t, v) for t, v in pairs if isinstance(t, (ast.Name, ast.Attribute))]


def _queue_aliases(scope: ast.AST, known: frozenset[str] = frozenset(), *,
                   attributes: bool = False) -> frozenset[str]:
    """The names and attributes *scope* binds to a queue (beside *known*;
    *attributes*: the attributes alone), followed to the last alias of an alias."""
    pairs = [(ast.unparse(t), ast.unparse(v)) for node in ast.walk(scope) for t, v in _bindings(node)
             if not attributes or isinstance(t, ast.Attribute)]
    aliases = set(known)
    while True:
        more = {t for t, v in pairs if _is_queue(v, frozenset(aliases))} - aliases
        if not more:
            return frozenset(aliases)
        aliases |= more


def _functions(source: str) -> dict[str, ast.AST]:
    """Each top-level function and method of *source*, by qualified name."""
    out: dict[str, ast.AST] = {}

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.")
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out[prefix + child.name] = child

    visit(ast.parse(source), "")
    return out


def receive_paths(source: str, module: str) -> set[str]:
    """The functions of *source* that hand an inbound message on. An
    attribute the module binds to a queue anywhere (``self._inbox =
    self._queue``) is one in every function; a local name, in its own."""
    shared: frozenset[str] | None = None
    found = set()
    for name, fn in _functions(source).items():
        puts = [n for n in ast.walk(fn) if isinstance(n, ast.Attribute) and n.attr in ("put", "put_nowait", "_enqueue")]
        if not puts:
            continue
        if shared is None:
            shared = _queue_aliases(ast.parse(source), attributes=True)
        aliases = _queue_aliases(fn, shared)
        if any(_hands_on(n, aliases) for n in puts):
            found.add(f"{module}:{name}")
    return found


def _sources() -> dict[str, str]:
    return {p.relative_to(GATEWAY).as_posix(): p.read_text(encoding="utf-8") for p in sorted(GATEWAY.rglob("*.py"))}


def test_every_receive_path_is_declared() -> None:
    found = set().union(*(receive_paths(src, mod) for mod, src in _sources().items()))
    assert found == set(RECEIVE_PATHS), (
        "declare each new receive path in RECEIVE_PATHS (and drive it below if a person's words reach it): "
        f"new {sorted(found - set(RECEIVE_PATHS))}, gone {sorted(set(RECEIVE_PATHS) - found)}")


def test_control_the_gate_finds_a_new_receive_path() -> None:
    planted = ("class A:\n    async def _poll_edits(self, m):\n        msg = await self._maybe_transcribe_audio(m)\n"
               "        self._queue.put_nowait(msg)\n    def _send(self, out):\n        self._outbox.put(out)\n")
    assert receive_paths(planted, "x.py") == {"x.py:A._poll_edits"}
    assert receive_paths("async def drain(gateway, m):\n    await gateway.queue.put(m)\n", "y.py") == {"y.py:drain"}


def _attachments_position() -> int:
    """Where ``attachments`` stands among ``IncomingMessage``'s positional
    arguments, read from the class itself."""
    import dataclasses

    from kazma_gateway.gateway import IncomingMessage

    return [f.name for f in dataclasses.fields(IncomingMessage)].index("attachments")


def _message_names(source: str) -> frozenset[str]:
    """The names *source* calls ``IncomingMessage`` by (an import's ``as`` too)."""
    names = {"IncomingMessage"}
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names |= {a.asname for a in node.names if a.asname and a.name.rsplit(".", 1)[-1] == "IncomingMessage"}
    return frozenset(names)


def _words_only_problems(fn: ast.AST, names: frozenset[str] = frozenset({"IncomingMessage"})) -> list[str]:
    """Why *fn*, declared words-only, could carry a file: a message built
    with attachments -- by keyword, in their place among the positional
    arguments (the Guide re-review 3, F4), or from a ``*``/``**`` splat that
    could hold them -- a message's attachments set or added to afterwards,
    or a media step called. *names*: what the module calls the message class."""
    out = []
    position = _attachments_position()
    for node in ast.walk(fn):
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Attribute) and t.attr == "attachments" for t in targets):
                out.append(f"line {node.lineno}: a message's attachments set")
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "attr", getattr(node.func, "id", ""))
        if name in names or name == "replace":
            splat = any(isinstance(a, ast.Starred) for a in node.args) or any(k.arg is None for k in node.keywords)
            if any(k.arg == "attachments" for k in node.keywords):
                out.append(f"line {node.lineno}: a message built with attachments")
            elif name in names and len(node.args) > position:
                out.append(f"line {node.lineno}: a message built with attachments in their place")
            elif name in names and splat:
                out.append(f"line {node.lineno}: a message built from a splat that could hold attachments")
        if (isinstance(node.func, ast.Attribute) and node.func.attr in ("append", "extend", "insert")
                and isinstance(node.func.value, ast.Attribute) and node.func.value.attr == "attachments"):
            out.append(f"line {node.lineno}: a message's attachments added to")
        if name in _MEDIA:
            out.append(f"line {node.lineno}: calls {name}")
    return out


def test_a_words_only_path_carries_no_file() -> None:
    sources = _sources()
    problems = {}
    for path, kind in RECEIVE_PATHS.items():
        module, name = path.split(":")
        if kind == "words_only" and (found := _words_only_problems(_functions(sources[module])[name],
                                                                   _message_names(sources[module]))):
            problems[path] = found
    assert problems == {}, problems
    # Negative control: a press that fetched a file is seen.
    planted = _functions("async def press(self, m):\n    x = IncomingMessage('p', 's', 't', attachments=[a])\n"
                         "    await self._prefetch_private_files(x)\n")["press"]
    assert len(_words_only_problems(planted)) == 2


# ── the Guide re-review 3 (2026-12-18, G:/KazmaAudit/guide-rereview3-astra, F4) ──
# Each planted path below was missed at c3a1bfaa5 but the controls.


@pytest.mark.parametrize("planted", [
    # The report's: a local alias of the queue, then its put.
    "async def poll(self, msg):\n    inbox = self._queue\n    await inbox.put(msg)\n",
    "def poll(self, msg):\n    first = self._queue\n    inbox = first\n    inbox.put_nowait(msg)\n",
    "def poll(self, msg):\n    inbox, n = self._queue, 1\n    inbox.put_nowait(msg)\n",
    "def poll(self, msg):\n    if (inbox := self._queue):\n        inbox.put_nowait(msg)\n",
    "async def poll(inbox: asyncio.Queue, msg):\n    await inbox.put(msg)\n",
    "def poll(self, msg):\n    self._loop.call_soon_threadsafe(self._queue.put_nowait, msg)\n",
    "class A:\n    def start(self):\n        self._inbox = self._queue\n"
    "    async def poll(self, msg):\n        await self._inbox.put(msg)\n",
], ids=["local-alias", "alias-of-an-alias", "tuple-alias", "walrus-alias", "annotated-argument",
        "bound-put-handed-on", "attribute-alias"])
def test_the_gate_follows_a_queue_however_it_is_named(planted) -> None:
    found = receive_paths(planted, "x.py")
    assert found and all(p.endswith("poll") for p in found), found


def test_control_what_is_no_queue_is_no_receive_path() -> None:
    """Controls (passing at c3a1bfaa5): a store's put, an outbox's, a list
    named like an inbox, and the queue read but never put to."""
    for source in ("def save(self, s):\n    store = self._store\n    store.put(s)\n",
                   "def send(self, out):\n    self._outbox.put(out)\n",
                   "def poll(self, m):\n    inbox = []\n    inbox.append(m)\n",
                   "async def wait(self):\n    inbox = self._queue\n    return await inbox.get()\n"):
        assert receive_paths(source, "x.py") == set(), source
    assert receive_paths("def poll(self, m):\n    self._queue.put_nowait(m)\n", "x.py") == {"x.py:poll"}


@pytest.mark.parametrize("built", [
    "IncomingMessage('p', 's', 'hello', [file])",  # the report's: attachments in their place
    "IncomingMessage('p', 's', 'hello', [file], {})",
    "IncomingMessage(*parts)",
    "IncomingMessage('p', 's', **fields)",
    "dataclasses.replace(message, attachments=[file])",
], ids=["positional", "positional-and-context", "star-splat", "keyword-splat", "replaced"])
def test_a_words_only_path_that_builds_a_message_with_a_file_is_seen(built) -> None:
    fn = _functions(f"def press(self, file, message, parts, fields):\n    self._queue.put_nowait({built})\n")["press"]
    assert _words_only_problems(fn), built


@pytest.mark.parametrize("statement", ["message.attachments = [file]", "message.attachments += [file]",
                                       "message.attachments.append(file)", "message.attachments.extend([file])"],
                         ids=["set", "added", "appended", "extended"])
def test_a_words_only_path_that_adds_a_file_afterwards_is_seen(statement) -> None:
    source = (f"def press(self, file):\n    message = IncomingMessage('p', 's', 'hello')\n    {statement}\n"
              "    self._queue.put_nowait(message)\n")
    assert _words_only_problems(_functions(source)["press"]), statement


def test_a_message_class_imported_under_another_name_is_read() -> None:
    source = ("from kazma_gateway.gateway import IncomingMessage as Inbound\n"
              "def press(self, file):\n    self._queue.put_nowait(Inbound('p', 's', 'hello', [file]))\n")
    assert _message_names(source) == {"IncomingMessage", "Inbound"}
    assert _words_only_problems(_functions(source)["press"], _message_names(source))
    assert not _words_only_problems(_functions(source)["press"]), "control: unread without the module's names"


def test_control_a_message_of_words_alone_is_no_problem() -> None:
    """Controls (passing at c3a1bfaa5): the positional reading is the class's
    own -- attachments stand fourth -- and a message with no files, by
    position or keyword, is no problem."""
    from kazma_gateway.gateway import IncomingMessage

    assert _attachments_position() == 3 and IncomingMessage("p", "s", "hello", ["f"]).attachments == ["f"]
    for built in ("IncomingMessage('p', 's', 'hello')", "IncomingMessage('p', 's', 'hello', context_metadata={})",
                  "IncomingMessage(platform='p', sender_id='s', text='hello')", "text.replace('a', 'b')"):
        fn = _functions(f"def press(self, text):\n    self._queue.put_nowait({built})\n")["press"]
        assert _words_only_problems(fn) == [], built


# ── each typed path, driven through its real code ─────────────────────────


class _Media:
    """The media steps under every adapter, standing in and counting: the
    shared voice download and speech-to-text, and each app's own file and
    voice fetch."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from kazma_gateway.adapters import voice_helpers as vh

        self.download = AsyncMock(return_value=b"fake")
        self.transcribe = AsyncMock(return_value="hello")
        self.app = AsyncMock()  # an app's own fetch (Slack's private files, a Telegram file, WhatsApp media)
        monkeypatch.setattr(vh, "voice_refused", AsyncMock(return_value=None))
        monkeypatch.setattr(vh, "live_voice_settings", lambda: dict(enabled=True, stt_provider="stub",
                                                                    stt_language="en"))
        monkeypatch.setattr(vh, "download_audio_bytes", self.download)
        monkeypatch.setattr(vh, "transcribe_audio", self.transcribe)

    def reached(self) -> int:
        return self.download.await_count + self.transcribe.await_count + self.app.await_count


_AUDIO_AND_FILE_SLACK = [dict(id="F1", mimetype="audio/ogg", name="note.ogg"),
                         dict(id="F2", mimetype="application/pdf", name="plan.pdf")]


async def _slack(media: _Media, text: str, *, polled: bool) -> list:
    from kazma_gateway.adapters.slack import SlackAdapter

    a = SlackAdapter(bot_token="xoxb-test", app_token="xapp-test", allowed_users=["U7"])
    a._queue = asyncio.Queue()

    async def prefetch(msg):
        await media.app(msg)
        return msg

    a._prefetch_private_files = prefetch
    event = dict(type="message", user="U7", channel="D7", channel_type="im", text=text, ts="11",
                 subtype="file_share", files=_AUDIO_AND_FILE_SLACK)
    if polled:
        await a._handle_message("D7", {k: v for k, v in event.items() if k != "channel"})
    else:
        incoming = a._accept_event(event)
        assert incoming is not None
        await a._finalize_event(incoming, event)
    # An edit of a message carries a Help caption: no path hands it on.
    edit = dict(type="message", subtype="message_changed", channel="D7", ts="12",
                message=dict(user="U7", text=text, ts="11", files=_AUDIO_AND_FILE_SLACK))
    assert a._accept_event(edit) is None
    return _drain(a._queue)


async def _discord(media: _Media, text: str) -> list:
    from kazma_gateway.adapters.discord import DiscordAdapter

    a = DiscordAdapter(token="fake:token", allowed_users=["7"])
    queue: asyncio.Queue = asyncio.Queue()
    a._queue = queue
    data = dict(id="31", channel_id="11", author=dict(id="7", username="sam"), content=text, attachments=[
        dict(id="a1", content_type="audio/ogg", filename="note.ogg", url="https://cdn.discordapp.com/a/note.ogg"),
        dict(id="a2", content_type="application/pdf", filename="plan.pdf", url="https://cdn.discordapp.com/a/p.pdf"),
    ])
    parsed = a._accept_message(data)
    assert parsed is not None
    await a._process_and_enqueue(parsed, queue)
    return _drain(queue)


async def _telegram(media: _Media, text: str) -> list:
    from kazma_gateway.adapters.telegram import TelegramAdapter

    a = TelegramAdapter(token="123:fake", allow_all=False, allowed_users=[7])
    queue: asyncio.Queue = asyncio.Queue()
    a._queue = queue
    a._announce_if_added_to_group = AsyncMock()
    a._set_reaction = AsyncMock()

    async def voice(message):
        await media.app(message)
        return "hello"

    async def file(message, update):
        await media.app(message)
        return None

    a._handle_voice_message = voice
    a._handle_media_message = file
    person = {"from": {"id": 7, "is_bot": False, "username": "sam"}, "chat": {"id": 7, "type": "private"}, "date": 1}
    updates = [
        {"update_id": 1, "message": {**person, "message_id": 3, "caption": text,
                                     "voice": {"file_id": "v", "duration": 2, "mime_type": "audio/ogg"}}},
        {"update_id": 2, "message": {**person, "message_id": 4, "caption": text,
                                     "document": {"file_id": "d", "file_name": "plan.pdf",
                                                  "mime_type": "application/pdf"}}},
        # An edit with the same caption is never handed on.
        {"update_id": 3, "edited_message": {**person, "message_id": 3, "caption": text, "edit_date": 2,
                                            "voice": {"file_id": "v", "duration": 2, "mime_type": "audio/ogg"}}},
    ]
    for update in updates:
        await a._process_update(update, queue)
    return _drain(queue)


async def _whatsapp(media: _Media, text: str) -> list:
    from kazma_gateway.adapters.whatsapp import WhatsAppAdapter
    from kazma_gateway.adapters.whatsapp_parse import WaInbound

    async def download(media_id, **_kw):
        await media.app(media_id)
        return b"x", "application/pdf"

    client = SimpleNamespace(download_media=download, aclose=AsyncMock(), mark_read=AsyncMock())
    a = WhatsAppAdapter("EAAG-test-token", "555", allowed_users=["+965 9999 1234"], client=client)
    queue: asyncio.Queue = asyncio.Queue()
    a._queue = queue
    a._mark_read = AsyncMock()
    base = dict(from_id="96599991234", name="sam", phone_number_id="555", timestamp=1.0)
    await a._process(WaInbound(message_id="m1", kind="document", text=text, media_id="d1",
                               mime="application/pdf", filename="plan.pdf", **base))
    await a._process(WaInbound(message_id="m2", kind="image", text=text, media_id="i1", mime="image/png", **base))
    return _drain(queue)


def _drain(queue: asyncio.Queue) -> list:
    out = []
    while not queue.empty():
        out.append(queue.get_nowait())
    return out


_DRIVERS = {
    "adapters/slack.py:SlackAdapter._finalize_event": lambda media, text: _slack(media, text, polled=False),
    "adapters/slack.py:SlackAdapter._handle_message": lambda media, text: _slack(media, text, polled=True),
    "adapters/discord.py:DiscordAdapter._process_and_enqueue": _discord,
    "adapters/telegram.py:TelegramAdapter._process_update": _telegram,
    "adapters/whatsapp.py:WhatsAppAdapter._process": _whatsapp,
}


def test_every_typed_path_is_driven() -> None:
    assert set(_DRIVERS) == {p for p, kind in RECEIVE_PATHS.items() if kind == "typed"}


@pytest.fixture
def chat_world(monkeypatch):
    from kazma_core.spaces import scope

    monkeypatch.setattr(scope, "_enforced", False)
    for name in ("KAZMA_GATEWAY_ADMINS", "KAZMA_GATEWAY_OPEN_TO_EVERYONE", "KAZMA_GATEWAY_STRICT_ALLOWLIST"):
        monkeypatch.delenv(name, raising=False)
    return _Media(monkeypatch)


@pytest.mark.parametrize("path", sorted(_DRIVERS))
async def test_a_typed_help_with_a_file_and_a_voice_note_is_read_first(path, chat_world, caplog) -> None:
    """Each typed path: "/help <question>" beside a voice note and a file is
    handed on as typed -- nothing fetched or transcribed, its words in no
    log line at any level."""
    caplog.set_level(1)
    handed = await _DRIVERS[path](chat_world, "/help " + QUESTION)
    assert handed, "the Help request is handed on"
    for msg in handed:
        assert guide_command.is_help(msg.text) and QUESTION in msg.text, msg.text
        assert not msg.attachments, "Help reads its words alone"
    assert chat_world.reached() == 0, "a file was fetched or a voice note transcribed for Help"
    shown = rendered_log(caplog)
    assert QUESTION not in shown
    assert "/help [its words are not logged]" in shown, "control: the line is there"


@pytest.mark.parametrize("path", sorted(_DRIVERS))
async def test_control_ordinary_words_with_a_file_reach_the_media_step(path, chat_world, caplog) -> None:
    caplog.set_level(1)
    handed = await _DRIVERS[path](chat_world, "please read this " + QUESTION)
    assert chat_world.reached() > 0, "the driver reaches the media step"
    assert QUESTION in rendered_log(caplog), "an ordinary message's start is logged"
    assert all(not guide_command.is_help(m.text) for m in handed)
