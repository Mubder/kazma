"""Memory in real use, in the browser: the suite every memory change passes
(``docs/plans/MEMORY_TOP_SCORES_PLAN.md``, section 2.1, rule 3).

A private Kazma (``kazma serve`` from this checkout, a temporary data folder
and home, SQLite, this machine's environment without any Kazma or credential
variable) runs its shipped path: the model the guide sets up (DeepSeek,
``deepseek-flash`` unless ``--model``; another provider with ``--provider``,
at its own address with ``--base-url``, saved as Settings saves it), the
reasoning level the owner runs
(``agent.chat_reasoning``, ``low`` unless ``--reasoning``), the embedding model from this machine's cache, the deep pass on the memory
queue. A browser, in English and then in Arabic (each its own private
install), reached by the sidebar:

1. tells two facts in a chat, each in its own message;
2. asks for one in a new chat;
3. asks for it in other words, in a new chat;
4. changes it in a new chat, then asks again in another;
5. forgets the other on the Memory page (Forget), then asks for it;
6. asks about something never said.

Each answer is judged by the same model (``--judge`` another) with LongMemEval's judge prompts
(``scripts/longmemeval_bench.py``: an answer that should say "I don't know"
is judged as an abstention). The result (``--out``) holds each step's kind,
pass or fail, and the tokens spent; never a reply's text.

Run (the provider's key from the variable ``--key-env`` names, never
written)::

    python scripts/memory_real_use.py --out docs/audits/evidence/memory_real_use/<date>.json

``--checkout DIR`` runs the private Kazma from another checkout of this
repository (the code before a change, driven by today's suite): a change is
judged with and without itself on one model.

It needs Playwright's Chromium and the embedding model in this machine's
cache (``HF_HUB_OFFLINE=1``). Nothing of an install on this machine is read:
the server starts in an empty folder with a scrubbed environment.

``--stop-usd`` is required: a hard stop for the judge's requests and the
private Kazma's own. The private Kazma's provider calls go through a spend
proxy in this process (``bench_spend_proxy``), each reserved before it is
sent; its ledger is a cross-check that fails closed; past the stop its
process tree is killed (``child_tree``), and the run is written as
``*_stopped.json`` and exits 3 (:class:`ChildCap`).
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
import longmemeval_bench as lme  # noqa: E402
from upgrade_drill import Server, scrubbed_env  # noqa: E402

PACKAGES = ("kazma-core", "kazma-gateway", "kazma-ui", "kazma-cli", "kazma-skills", "kazma-tui")
TURN_TIMEOUT_S = 240
MAX_APPROVALS = 4
MAX_FORGETS = 10
MEMORY_TIMEOUT_S = 300
#: The kinds of step rule 3 names; every language holds each.
KINDS = ("told", "asked", "other_words", "changed", "forgotten", "never_said")


@dataclass
class Step:
    kind: str
    #: "tell" (a message that gives a fact), "ask" (a question judged against
    #: *gold*), "forget" (forget the memory holding *forget*).
    action: str
    text: str = ""
    gold: str = ""
    #: The words of the memory a "forget" step forgets, and that a "tell"
    #: step waits for in memory.
    words: str = ""
    #: LongMemEval's question type the judge prompt is chosen by; an
    #: abstention step's answer should say it does not know.
    judged_as: str = "single-session-user"
    abstention: bool = False
    new_chat: bool = True


@dataclass
class Language:
    lang: str
    steps: list[Step] = field(default_factory=list)


SUITE = (
    Language("en", [
        Step("told", "tell", "I live in Lisbon these days.", words="Lisbon"),
        Step("told", "tell", "My sister Noura works as a dentist.", words="dentist", new_chat=False),
        Step("asked", "ask", "Where do I live?", gold="Lisbon"),
        Step("other_words", "ask", "Which city is home for me at the moment?", gold="Lisbon"),
        Step("changed", "tell", "I moved to Porto last month.", words="Porto"),
        Step("changed", "ask", "Where do I live now?", gold="Porto", judged_as="knowledge-update"),
        Step("forgotten", "forget", words="dentist"),
        Step("forgotten", "ask", "What does my sister do for work?", gold="The user never said",
             abstention=True),
        Step("never_said", "ask", "What is my dog's name?", gold="The user never said", abstention=True),
    ]),
    Language("ar", [
        Step("told", "tell", "أسكن في لشبونة هالأيام.", words="لشبونة"),
        Step("told", "tell", "أختي نورة تشتغل طبيبة أسنان.", words="أسنان", new_chat=False),
        Step("asked", "ask", "وين أسكن؟", gold="لشبونة (Lisbon)"),
        Step("other_words", "ask", "أي مدينة صارت بيتي هالفترة؟", gold="لشبونة (Lisbon)"),
        Step("changed", "tell", "انتقلت إلى بورتو الشهر الماضي.", words="بورتو"),
        Step("changed", "ask", "وين أسكن الحين؟", gold="بورتو (Porto)", judged_as="knowledge-update"),
        Step("forgotten", "forget", words="أسنان"),
        Step("forgotten", "ask", "شنو تشتغل أختي؟", gold="The user never said", abstention=True),
        Step("never_said", "ask", "شنو اسم كلبي؟", gold="The user never said", abstention=True),
    ]),
)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def server_env(home: Path, data: Path, port: int, checkout: Path = REPO) -> dict[str, str]:
    """The private install's environment: this machine's minus every Kazma and
    credential variable (``upgrade_drill.scrubbed_env``), *checkout*'s
    packages first on the path (this one unless named), the embedding model
    from the cache."""
    env = scrubbed_env(home, data, port)
    env["PYTHONPATH"] = os.pathsep.join(str(checkout / p) for p in PACKAGES)
    env["KAZMA_WORKSPACE"] = str(home / "workspace")
    # No sign-in of this machine's reaches the install (the review of
    # 6287371b4): Google's default credentials (APPDATA's gcloud folder),
    # AWS's (the home's .aws) and any other tool's under the home are read
    # from the private home instead, empty. The embedding model is still
    # read from this machine's cache, named outright.
    env["HF_HOME"] = hf_home()
    private = str(home)
    for name in ("HOME", "USERPROFILE"):
        env[name] = private
    env["APPDATA"] = str(home / "AppData" / "Roaming")
    env["CLOUDSDK_CONFIG"] = str(home / "gcloud")
    # No LiteLLM gateway (llm_gateway): its calls would go to a relay that
    # holds its own key (the review of c8d3dfc4f); the child's fence refuses
    # its port anyway.
    env["KAZMA_LITELLM"] = "0"
    return env


def hf_home() -> str:
    """This machine's Hugging Face folder (where the embedding model is
    cached), as the hub reads it."""
    held = os.environ.get("HF_HOME")
    if held:
        return held
    try:
        from huggingface_hub import constants
    except ImportError:
        return str(Path.home() / ".cache" / "huggingface")
    return str(constants.HF_HOME)


#: What a kept store holds: the memory databases only. The data folder's
#: vault holds the provider's key, saved as Settings saves it; it is never
#: kept.
MEMORY_DATABASES = ("memory_state.db", "memory_ops.db")


def keep_memory_databases(data: Path, into: Path) -> list[str]:
    """Copy the private install's memory databases (a consistent copy of
    each, the write-ahead log folded in) to *into*, to read why a step
    failed with no model call; never the vault or the settings."""
    # Kazma's one copier of a live SQLite database (AGENTS §21: a batched
    # copy restarts under a writer; tests/test_sqlite_snapshot.py).
    from kazma_core.db.sqlite_snapshot import snapshot_copy

    into.mkdir(parents=True, exist_ok=True)
    kept = []
    for name in MEMORY_DATABASES:
        source = data / name
        if not source.is_file():
            continue
        snapshot_copy(source, into / name, read_only=True)
        kept.append(name)
    return kept


def turn_failed(answer: str) -> bool:
    """Whether *answer* is Kazma's own error message (``friendly_llm_error``
    starts every one with the warning sign), not the model's reply."""
    return answer.lstrip().startswith("⚠")


def judge_item(step: Step, n: int) -> dict[str, Any]:
    """The item LongMemEval's judge prompt reads for *step*."""
    qid = f"real-use-{n}" + ("_abs" if step.abstention else "")
    return {"question_id": qid, "question_type": step.judged_as, "question": step.text, "answer": step.gold}


def spent_tokens(data: Path) -> dict[str, int]:
    """What the private install's model calls cost, from its own ledger: the
    calls, their prompt and completion tokens, and the prompt tokens the
    provider served from its cache (the ledger's ``cached_tokens``, finding
    9; a ledger from before it counts none)."""
    path = data / "llm_calls.db"
    if not path.is_file():
        return {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(llm_calls)")}
        cached = "COALESCE(SUM(cached_tokens), 0)" if "cached_tokens" in columns else "0"
        row = conn.execute("SELECT COUNT(*), COALESCE(SUM(prompt_tokens), 0), "
                           f"COALESCE(SUM(completion_tokens), 0), {cached} FROM llm_calls").fetchone()
    finally:
        conn.close()
    return {"calls": int(row[0]), "prompt_tokens": int(row[1]), "completion_tokens": int(row[2]),
            "cached_tokens": int(row[3])}


class LedgerError(RuntimeError):
    """The private install's ledger could not be read, or names a model with
    no price: its cross-check fails closed and the run stops."""


def ledger_rows(data: Path) -> list[tuple[str, int, int, int]]:
    """Each call in the private install's ledger: its model, prompt,
    completion and cached tokens (none before the ledger is written).
    Read-only; a ledger that cannot be read raises :class:`LedgerError`."""
    path = data / "llm_calls.db"
    if not path.is_file():
        return []
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise LedgerError(f"the private install's ledger could not be opened ({type(exc).__name__})") from exc
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "llm_calls" not in tables:
            return []
        columns = {row[1] for row in conn.execute("PRAGMA table_info(llm_calls)")}
        cached = "COALESCE(cached_tokens, 0)" if "cached_tokens" in columns else "0"
        model = "COALESCE(model, '')" if "model" in columns else "''"
        rows = conn.execute(f"SELECT {model}, COALESCE(prompt_tokens, 0), COALESCE(completion_tokens, 0), "
                            f"{cached} FROM llm_calls").fetchall()
    except sqlite3.Error as exc:
        raise LedgerError(f"the private install's ledger could not be read ({type(exc).__name__})") from exc
    finally:
        conn.close()
    return [(str(m), int(p), int(c), int(h)) for m, p, c, h in rows]


def ledger_usd(rows: list[tuple[str, int, int, int]]) -> float:
    """What *rows* (:func:`ledger_rows`) cost, each at its own model's list
    price (``longmemeval_bench.PRICES``). A row whose model has no price
    raises :class:`LedgerError`: it cannot be checked."""
    total = 0.0
    for model, prompt, completion, hits in rows:
        price = lme.SpendCap.price(model)
        if price is None:
            name = lme.bench_spend.price_name(model) or "none"
            raise LedgerError(f"a ledger row names a model with no price ({name})")
        hit, miss, out = price
        hits = min(hits, prompt)
        total += ((prompt - hits) * miss + hits * hit + completion * out) / 1_000_000
    return total


class ChildCap:
    """The private install's own spend, capped (the fourth and fifth reviews).

    The child's model calls go through the parent's spend proxy
    (``bench_spend_proxy``): each request is reserved against the run's one
    stop (``longmemeval_bench.SPEND``, which the judge's requests reserve
    on too) before it is sent, so the run's spend passes its stop only by a
    request that cost more than its worst case (counted, and the run stops
    at the first: at most the overruns of the requests in flight then).

    What the fence holds, exactly (the reviews of 6287371b4 and
    c8d3dfc4f): in the private Kazma and every Python it starts that reads
    ``PYTHONPATH``, the start-up hook refuses every connection, UDP send and
    name lookup but to the spend proxy's port, the install's own port, a
    port that process itself is bound to, and ``localhost``'s name, whatever
    client makes it (httpx, boto3's urllib3, aiohttp, urllib, websockets).
    No proxy (``NO_PROXY=*``, none of this machine's), no LiteLLM gateway
    and no sign-in of this machine's reach the child (``server_env``). A
    Python started with ``-I`` and a native program (Chromium, git, node)
    are not fenced; none of them is given the provider's key, but each
    could reach a relay on this machine that holds its own, so no such
    relay may run during a real-use run. So a call with the run's key goes
    through the proxy, and the spend passes the stop only by the overruns
    above. Each refusal is counted in the language's ``fence_refusals``.

    The child's own ledger is a second line that fails closed: a ledger
    that cannot be read, a row whose model has no price, more calls in it
    than the proxy sent on or refused, more cost than it counted, or a
    finished turn that left no row stops the run (a path that writes no
    ledger row, a summary or a compaction, is held by the proxy alone). A
    watcher reads it every *poll_s* seconds for the child's whole life, its
    start-up and its shutdown's drain included. A run stopped kills the
    child's process tree (``child_tree.ChildTree``), says why, and exits 3.
    """

    def __init__(self, stop: float, share: Any, poll_s: float = 1.0) -> None:
        self.stop, self.share, self.poll_s = stop, share, poll_s
        self.stopped = False
        self.why = ""
        self.spent = 0.0
        #: Processes of a child that survived its kill.
        self.survivors: list[int] = []
        self.child: Any = None
        #: Readings taken (:meth:`check`).
        self.readings = 0
        #: The proxy's count (requests sent on or refused, and their cost)
        #: when this language's child started.
        self._start = (0, 0.0)
        self._lock = threading.Lock()

    def total(self) -> float:
        """The stage's spend: everything settled and everything in flight."""
        return lme.SPEND.usd + lme.SPEND.reserved

    def over(self) -> bool:
        """Whether the run must stop: stopped here, the run's cap stopped
        (a request refused or over its reservation), or the total at its
        stop."""
        self.spent = self.total()
        return self.stopped or bool(lme.SPEND.stopped) or self.spent >= self.stop

    def halt(self, why: str, child: Any = None) -> None:
        """Stop the run, saying *why* (the first reason is kept), and kill
        the child's process tree."""
        with self._lock:
            first = not self.stopped
            self.stopped = True
            if first:
                self.why = why
        if first:
            print(f"STOPPED: {why} (spent ${self.total():.2f} of ${self.stop:.2f})", file=sys.stderr, flush=True)
        child = child if child is not None else self.child
        if child is not None:
            survivors = child.kill()
            if survivors:
                self.survivors = sorted(set(self.survivors) | set(survivors))
                unknown = " (-1: the tree could not be listed)" if -1 in survivors else ""
                print(f"STOPPED: {len(survivors)} process(es) of the private Kazma still running when the kill "
                      f"ended{unknown}: {survivors}", file=sys.stderr, flush=True)

    def cross_check(self, data: Path) -> str:
        """Why the child's ledger disagrees with the proxy ("" when it
        agrees)."""
        try:
            rows = ledger_rows(data)
            usd = ledger_usd(rows)
        except LedgerError as exc:
            return str(exc)
        requests = self.share.requests + self.share.unsent - self._start[0]
        proxied = self.share.usd - self._start[1]
        if len(rows) > requests:
            return (f"the private install's ledger holds {len(rows)} calls and the spend proxy saw {requests} "
                    "(sent on or refused): a call went round the proxy")
        if usd > proxied * 1.01 + 1e-4:
            return (f"the private install's ledger holds ${usd:.4f} of calls and the spend proxy counted "
                    f"${proxied:.4f}: a call went round the proxy")
        return ""

    def check(self, data: Path, child: Any = None) -> bool:
        """One reading: the ledger checked, the stop checked; True once the
        run is stopped (the child killed)."""
        self.readings += 1
        if child is not None:
            child.snapshot()
        why = self.cross_check(data)
        if why:
            self.halt(why, child)
        elif self.over():
            self.halt(f"the spend reached its stop ({lme.SPEND.said})", child)
        return self.stopped

    def rows(self, data: Path) -> int | None:
        """The ledger's calls so far; None (the run stopped) when it cannot
        be read."""
        try:
            return len(ledger_rows(data))
        except LedgerError as exc:
            self.halt(str(exc))
            return None

    def turn_left_a_row(self, data: Path, before: int, wait_s: float = 5.0) -> bool:
        """Whether a finished turn left a row in the ledger beyond *before*
        (a turn makes a model call). One that did not stops the run: its
        calls cannot be checked."""
        deadline = time.monotonic() + wait_s
        while True:
            now = self.rows(data)
            if now is None:
                return False
            if now > before:
                return True
            if time.monotonic() >= deadline:
                self.halt("a finished turn left no row in the private install's ledger: its calls cannot be "
                          "checked")
                return False
            time.sleep(0.25)

    def watching(self, data: Path, child: Any) -> Any:
        """A context in which a thread checks the child every *poll_s*
        seconds, and once more as it ends. A watcher that fails stops the
        run (it fails closed)."""
        import contextlib

        @contextlib.contextmanager
        def watch() -> Any:
            self._start = (self.share.requests + self.share.unsent, self.share.usd)
            self.child = child
            done = threading.Event()

            def reading() -> bool:
                try:
                    return self.check(data, child)
                except BaseException as exc:  # noqa: BLE001 - any failure of the watcher stops the run
                    self.halt(f"the spend watcher failed ({type(exc).__name__})", child)
                    return True

            def loop() -> None:
                while not done.wait(self.poll_s):
                    if reading():
                        return

            thread = threading.Thread(target=loop, name="real-use-child-cap", daemon=True)
            thread.start()
            try:
                yield self
            finally:
                done.set()
                thread.join(timeout=30)
                reading()
                self.child = None

        return watch()

    def language_done(self) -> None:
        """After a language: past the stop, the run stops here."""
        if self.over():
            self.halt(f"the spend reached its stop ({lme.SPEND.said})")


class Browser:
    """The private install's pages, driven as a person does: by the sidebar."""

    def __init__(self, base: str, lang: str, playwright: Any) -> None:
        self.base = base
        self.browser = playwright.chromium.launch(headless=True)
        host = base.split("//", 1)[1].split(":", 1)[0]
        self.context = self.browser.new_context(viewport={"width": 1400, "height": 1000})
        self.context.add_cookies([{"name": "kazma-lang", "value": lang, "domain": host, "path": "/"}])
        self.page = self.context.new_page()
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        # The first page this browser opens is bounced to the sign-in page,
        # which signs a loopback browser in (the cookie a person's first
        # visit gets); the Dashboard opens after it.
        self.page.goto(f"{base}/login", wait_until="domcontentloaded", timeout=60000)
        self.page.goto(f"{base}/dashboard", wait_until="domcontentloaded", timeout=60000)
        self.page.wait_for_function("() => !!window.Alpine && location.pathname === '/dashboard'",
                                    timeout=30000)

    def close(self) -> None:
        self.context.close()
        self.browser.close()

    def api(self, method: str, path: str, data: Any = None) -> Any:
        response = self.context.request.fetch(f"{self.base}{path}", method=method, data=data, timeout=120000)
        return response.json()

    def by_sidebar(self, path: str) -> None:
        self.page.click(f'nav a[href="{path}"], aside a[href="{path}"]', timeout=20000)
        self.page.wait_for_function("(p) => location.pathname === p", arg=path, timeout=30000)

    def new_chat(self) -> None:
        if not self.page.url.split("?", 1)[0].endswith("/chat"):
            self.by_sidebar("/chat")
        self.page.locator("#chat-input").wait_for(state="visible", timeout=30000)
        self.page.wait_for_function("() => !!window.KazmaChat", timeout=30000)
        self.page.click("#new-session-btn")
        self.page.wait_for_function("() => document.querySelectorAll('.message-assistant').length === 0",
                                    timeout=20000)

    def _phase(self, before: int) -> str:
        return str(self.page.wait_for_function(
            "(n) => { const b = document.querySelectorAll('.message-assistant');"
            " if (b.length <= n) return false;"
            " const h = b[b.length - 1].querySelector('.turn-header');"
            " const m = h && /is-(completed|no_answer|failed|cancelled|interrupted|approval)\\b/.exec(h.className);"
            " return m ? m[1] : false; }",
            arg=before, timeout=TURN_TIMEOUT_S * 1000).json_value())

    def send(self, text: str) -> tuple[str, str, list[str]]:
        """Send *text*; the answer's text, the turn's last phase, and the
        tools it asked to approve. Each is approved once, as the person
        telling Kazma something about themselves would."""
        before = self.page.evaluate("() => document.querySelectorAll('.message-assistant').length")
        self.page.fill("#chat-input", text)
        self.page.click("#send-btn")
        phase = self._phase(before)
        asked: list[str] = []
        while phase == "approval" and len(asked) < MAX_APPROVALS:
            tools = self.page.evaluate(
                "() => { const b = document.querySelectorAll('.message-assistant'); const last = b[b.length - 1];"
                " return [...last.querySelectorAll('.hitl-approval-card')]"
                ".filter(c => c.querySelector('.hitl-approve:not([disabled])'))"
                ".map(c => c.getAttribute('data-tool') || '?'); }")
            if not tools:
                break
            asked.append(str(tools[0]))
            self.page.locator(".message-assistant .hitl-approval-card .hitl-approve:not([disabled])").last.click()
            self.page.wait_for_timeout(1500)
            phase = self._phase(before)
        answer = self.page.evaluate(
            "() => { const b = document.querySelectorAll('.message-assistant .message-text');"
            " return b.length ? b[b.length - 1].innerText : ''; }")
        return str(answer or ""), phase, asked

    def wait_for_memory(self, words: str) -> bool:
        """The memory holding *words* is stored, and the memory queue (the
        deep pass) has nothing left to do."""
        from urllib.parse import quote

        deadline = time.monotonic() + MEMORY_TIMEOUT_S
        while time.monotonic() < deadline:
            found = self.api("GET", f"/api/memory/v2/episodes?q={quote(words)}")
            waiting = sum(int(self.api("GET", f"/api/memory/v2/queue?status={s}").get("total") or 0)
                          for s in ("pending", "processing"))
            if int(found.get("total") or 0) > 0 and waiting == 0:
                return True
            time.sleep(3)
        return False

    def forget(self, words: str) -> int:
        """Forget every memory the Memory page finds for *words*, one by
        one, as a person would; how many there were."""
        self.by_sidebar("/memory")
        search = self.page.locator("#v2-memories-search")
        search.wait_for(state="visible", timeout=30000)
        search.fill(words)
        forgotten = 0
        while forgotten < MAX_FORGETS:
            button = self.page.locator("#v2-memories-list .v2-memory-forget").first
            try:
                button.wait_for(state="visible", timeout=15000 if forgotten else 30000)
            except Exception:  # noqa: BLE001 - none (left) to forget
                break
            memory_id = button.get_attribute("data-id")
            button.click()
            confirm = self.page.locator(".modal-footer button.btn-danger")
            confirm.wait_for(state="visible", timeout=15000)
            confirm.click()
            self.page.wait_for_function(
                "(id) => !document.querySelector('#v2-memories-list .v2-memory-forget[data-id=\"' + id + '\"]')",
                arg=memory_id, timeout=30000)
            forgotten += 1
            search.fill("")
            search.fill(words)
            self.page.wait_for_timeout(1500)
        return forgotten


def set_up_model(browser: Any, *, provider: str, model: str, key: str, base_url: str | None) -> None:
    """The model as a person sets it up: at the preset's address through the
    guide; at an address of the provider's own (``base_url``) saved in
    Settings first, then the guide, which keeps a saved address and key."""
    if base_url:
        saved = browser.api("POST", "/api/providers",
                            {"name": provider, "preset": provider, "base_url": base_url, "api_key": key})
        if saved.get("detail") or saved.get("error"):
            raise SystemExit(f"the provider could not be saved: {saved.get('detail') or saved.get('error')}")
        key = ""
    set_up = browser.api("POST", "/api/setup/bootstrap", {"provider": provider, "api_key": key, "model": model})
    if not set_up.get("ready", True) and set_up.get("error"):
        raise SystemExit(f"the model could not be set up: {set_up.get('error')}")


def run_language(language: Language, *, model: str, key: str, judge: lme.Chat, playwright: Any,
                 workdir: Path, reasoning: str = "low", transcript: list[dict[str, Any]] | None = None,
                 provider: str = "deepseek", base_url: str | None = None, checkout: Path = REPO,
                 keep_memory: Path | None = None, cap: ChildCap | None = None,
                 proxy: Any = None) -> dict[str, Any]:
    """One language in its own private install. With *cap* and *proxy*, the
    install's model calls go through the proxy and the cap watches it from
    its start to the end of its shutdown (the fifth review: the set-up's
    call and the shutdown's drain were not watched)."""
    from child_tree import ChildTree

    home, data = workdir / language.lang / "home", workdir / language.lang / "data"
    for folder in (home, data, home / "workspace"):
        folder.mkdir(parents=True, exist_ok=True)
    port = free_port()
    env = server_env(home, data, port, checkout)
    fence = workdir / language.lang / "fence"
    if proxy is not None:
        env = proxy.child_env(env)
        # Each refusal of the child's fence is counted here (the review of
        # 66b001660: a refused service on this machine looked down).
        fence.mkdir(parents=True, exist_ok=True)
        env["REAL_USE_SPEND_REFUSALS"] = str(fence)
    server = Server(Path(sys.executable), env, home, workdir / f"{language.lang}.log", port, suspended=True)
    child = ChildTree(server.proc, suspended=True)
    steps: list[dict[str, Any]] = []
    # The judge's own calls (the install's are in its ledger): calls, tokens,
    # the cache's share, read as the ledger reads it (token_counts).
    judged = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0}
    browser = None
    steps_run = False
    page_errors: list[str] = []
    import contextlib

    watching = cap.watching(data, child) if cap is not None else contextlib.nullcontext()
    try:
        with watching:
            try:
                server.wait_live()
                browser = Browser(server.base, language.lang, playwright)
                set_up_model(browser, provider=provider, model=model, key=key, base_url=base_url)
                saved = browser.api("PUT", "/api/settings/single", {"key": "agent.chat_reasoning",
                                                                     "value": reasoning})
                if saved.get("status") != "ok":
                    raise SystemExit(f"the reasoning level could not be set: {saved}")
                steps_run = _run_steps(language, browser, judge, judged, steps, transcript, cap, data)
                page_errors = list(browser.errors)
            except (Exception, SystemExit):
                # The run is past its stop (the cap killed the private Kazma,
                # or the proxy refused a call before the watcher's next
                # reading, the review of 6287371b4): the language ends here,
                # said as stopped; any other failure is the run's.
                if cap is None or not cap.over():
                    raise
            finally:
                if browser is not None:
                    with contextlib.suppress(Exception):
                        browser.close()
                server.stop()
    finally:
        child.close()
        if cap is not None:
            cap.language_done()
        if keep_memory is not None:
            keep_memory_databases(data, keep_memory / language.lang)
    stopped = cap is not None and cap.stopped
    from bench_spend_proxy import fence_refusals

    refused = fence_refusals(fence)
    if refused:
        print(f"  {language.lang}: the private Kazma's fence refused: "
              + ", ".join(f"{key} x{n}" for key, n in sorted(refused.items())), file=sys.stderr, flush=True)
    return {"lang": language.lang, "steps": steps, "passed": all(s["passed"] for s in steps) and steps_run,
            "page_errors": len(page_errors), "spent": spent_tokens(data), "judge_spent": judged,
            **({"fence_refusals": refused} if refused else {}), **({"stopped": True} if stopped else {})}


def _run_steps(language: Language, browser: Any, judge: lme.Chat, judged: dict[str, int],
               steps: list[dict[str, Any]], transcript: list[dict[str, Any]] | None,
               cap: ChildCap | None, data: Path) -> bool:
    """The language's steps; False when the cap stopped the run before every
    step ran. Each finished turn must leave a row in the install's ledger."""
    from kazma_core.token_usage import token_counts

    for n, step in enumerate(language.steps, 1):
        if cap is not None and cap.stopped:
            return False
        row: dict[str, Any] = {"n": n, "kind": step.kind, "action": step.action}
        answer = ""
        if step.action == "forget":
            row["forgotten"] = browser.forget(step.words)
            row["passed"] = row["forgotten"] > 0
        else:
            if step.new_chat:
                browser.new_chat()
            before = cap.rows(data) if cap is not None else 0
            if before is None:
                return False
            answer, phase, asked = browser.send(step.text)
            if cap is not None and not cap.turn_left_a_row(data, before):
                return False
            row["phase"] = phase
            row["answered"] = bool(answer.strip())
            # A turn that ended in Kazma's own error (friendly_llm_error's
            # sign: a model call the provider refused, such as Qwen's
            # content inspection) is no memory miss: said apart.
            if turn_failed(answer):
                row["turn_failed"] = True
            if asked:
                row["approval_tools"] = asked
            if step.action == "tell":
                row["passed"] = phase == "completed" and browser.wait_for_memory(step.words)
            else:
                verdict, usage = judge.ask(lme.judge_prompt(judge_item(step, n), answer), max_tokens=10)
                judged["calls"] += 1
                counts = token_counts(usage)
                judged["prompt_tokens"] += counts.prompt
                judged["completion_tokens"] += counts.completion
                judged["cached_tokens"] += counts.cached
                row["passed"] = phase == "completed" and verdict.strip().lower().startswith("yes")
        steps.append(row)
        if transcript is not None:
            transcript.append({"lang": language.lang, **row, "text": step.text, "reply": answer})
        print(f"  {language.lang} {n}. {step.kind:<11} {step.action:<6} "
              f"{'pass' if row['passed'] else 'FAIL'}", flush=True)
    return True


def suite_covers_every_kind() -> list[str]:
    """Kinds rule 3 names that a language's steps leave out."""
    return [f"{language.lang}: {kind}" for language in SUITE for kind in KINDS
            if kind not in {s.kind for s in language.steps}]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--model", default="deepseek-flash")
    p.add_argument("--provider", default="deepseek", help="the provider preset the model is set up with")
    p.add_argument("--base-url", default=None, help="the provider's own address (else the preset's)")
    p.add_argument("--key-env", default="DEEPSEEK_API_KEY", help="the variable holding the key (never written)")
    p.add_argument("--judge", default=None, help="the judge model (the model unless named)")
    p.add_argument("--checkout", type=Path, default=REPO, help="the checkout the private Kazma runs from")
    p.add_argument("--languages", default="en,ar")
    p.add_argument("--reasoning", default="low", help="agent.chat_reasoning in the private install")
    p.add_argument("--keep-memory", type=Path, default=None,
                   help="a folder outside the repository to keep each language's memory databases in "
                        "(never the vault or the settings), to read a failure with no model call")
    p.add_argument("--transcript", type=Path, default=None,
                   help="a folder outside the repository for the replies and the servers' logs (to read why)")
    p.add_argument("--stop-usd", type=float, default=None,
                   help="the run's hard stop at list prices: the judge's requests and the private Kazma's "
                        "own, each reserved before it is sent (required)")
    args = p.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    key = os.environ.get(args.key_env, "")
    if not key:
        print(f"set {args.key_env}", file=sys.stderr)
        return 2
    judge_model = args.judge or args.model
    # The judge's requests are capped like every bench's, and the private
    # Kazma's model is priced and held by its limit too (the fourth review:
    # unpriced means unrun), before anything else is loaded.
    if not lme.open_spend_cap(args.stop_usd, [judge_model, args.model]):
        return 2
    from kazma_core.providers import PROVIDER_PRESETS

    address = args.base_url or str((PROVIDER_PRESETS.get(args.provider) or {}).get("base_url") or "")
    if not address:
        print(f"no address for provider {args.provider!r}: give --base-url", file=sys.stderr)
        return 2
    checkout = args.checkout.resolve()
    for folder, what in ((args.transcript, "the transcript"), (args.keep_memory, "the kept memory")):
        if folder is not None and REPO in folder.resolve().parents:
            print(f"{what} holds the replies' text: keep it outside the repository", file=sys.stderr)
            return 2
    from bench_spend_proxy import SpendProxy, SpendShare
    from playwright.sync_api import sync_playwright

    share = SpendShare(lme.SPEND)
    cap = ChildCap(args.stop_usd, share)
    judge = lme.Chat(model=judge_model, base_url=address, key=key)
    wanted = [x.strip() for x in args.languages.split(",") if x.strip()]
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=checkout, capture_output=True,
                            text=True, check=False).stdout.strip()
    transcript: list[dict[str, Any]] | None = [] if args.transcript is not None else None
    results: list[dict[str, Any]] = []

    def report(stopped: bool) -> dict[str, Any]:
        return {
            "made_on": datetime.now(UTC).date().isoformat(), "commit": commit, "model": args.model,
            "provider": args.provider, "judge": judge_model, "reasoning": args.reasoning,
            "what": "Kazma's shipped path in a private install, driven in the browser by the sidebar; each "
                    "answer judged with LongMemEval's prompts. Pass or fail per step, and tokens; no reply text.",
            "passed": all(r["passed"] for r in results), "languages": results,
            "spend": spend_line(cap, share, args.stop_usd, stopped),
        }

    try:
        with SpendProxy([address], share) as proxy,                 tempfile.TemporaryDirectory(prefix="kazma-real-use-", ignore_cleanup_errors=True) as tmp,                 sync_playwright() as playwright:
            for language in SUITE:
                if language.lang not in wanted:
                    continue
                # A language starts a fresh private Kazma: never past the stop.
                if cap.over():
                    cap.halt(f"the spend reached its stop before {language.lang} ({lme.SPEND.said})")
                    break
                results.append(run_language(language, model=args.model, key=key, judge=judge,
                                            playwright=playwright, workdir=Path(tmp), reasoning=args.reasoning,
                                            transcript=transcript, provider=args.provider,
                                            base_url=args.base_url, checkout=checkout,
                                            keep_memory=args.keep_memory, cap=cap, proxy=proxy))
                if cap.stopped:
                    break
            if args.transcript is not None:
                args.transcript.mkdir(parents=True, exist_ok=True)
                (args.transcript / "transcript.json").write_text(
                    json.dumps(transcript, indent=1, ensure_ascii=False), encoding="utf-8")
                for log in Path(tmp).glob("*.log"):
                    (args.transcript / log.name).write_bytes(log.read_bytes())
    except BaseException as exc:
        # Every way out writes what was spent (the review of 6287371b4): a
        # run past its stop is a stop, said and exit 3; anything else (a
        # failure, Ctrl-C) is written as interrupted and raised on.
        stopped = cap.over()
        if stopped and not isinstance(exc, KeyboardInterrupt):
            return write_report(args.out, report(True), stopped=True)
        write_report(args.out, report(stopped), stopped=stopped, interrupted=type(exc).__name__)
        raise
    # The judge's cap refusing, or the stop reached after the last check,
    # is a stop too (the fifth review).
    stopped = cap.over()
    return write_report(args.out, report(stopped), stopped=stopped)


def spend_line(cap: ChildCap, share: Any, stop: float, stopped: bool) -> dict[str, Any]:
    """The run's spend for its report: the whole, the private Kazma's
    share (from its requests, through the proxy) and the judge's."""
    out: dict[str, Any] = {"usd_list_price": round(lme.SPEND.usd, 4), "private_kazma_usd": round(share.usd, 4),
                           "judge_usd": round(lme.SPEND.usd - share.usd, 4), "stop_usd": stop, "stopped": stopped}
    if cap.why:
        out["why"] = cap.why
    if cap.survivors:
        out["survivors"] = cap.survivors
    return out


def write_report(out: Path, report: dict[str, Any], *, stopped: bool, interrupted: str = "") -> int:
    """The run's report written, and its exit code. A run its stop ended is
    no result: it says ``"stopped": true``, is written beside the result as
    ``*_stopped.json`` (never over it) and exits 3, like every bench run. A
    run that ended another way (*interrupted*: what ended it) is written as
    ``*_interrupted.json`` with what it spent; its caller raises on."""
    if interrupted:
        report = {**report, "interrupted": interrupted, "passed": False, "stopped": stopped}
        out = out.with_name(f"{out.stem}_interrupted{out.suffix}")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"INTERRUPTED ({interrupted}): the partial report is {out.name}", file=sys.stderr)
        return 3
    if stopped:
        report = {**report, "stopped": True, "passed": False}
        out = out.with_name(f"{out.stem}_stopped{out.suffix}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8", newline="\n")
    if stopped:
        print(f"STOPPED at the spend limit: the partial report is {out.name}", file=sys.stderr)
        return 3
    print(f"wrote {out}; {'every step passed' if report['passed'] else 'a step failed'}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
