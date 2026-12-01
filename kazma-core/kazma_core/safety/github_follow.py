"""Follow and unfollow on the GitHub account linked to the bound space.

The skill sends the HTTP. This module is the one decision the approval
card, the preflight and the skill share: which logins a call may change,
whether the token shows the follow permission, and the words both
languages use. A missing permission is refused before a card and before
any follow is sent.

An unknown write is not sent again blind. The next call reads its receipt,
then ``GET /user/following/{login}``, and only then completes the old
receipt or sends once under a new one. The receipt comes first: a GET is
evidence only about writes that ended before it was sent.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "FOLLOW_ACT_CAP",
    "FOLLOW_LIST_MAX",
    "FOLLOW_TOOLS",
    "LACKS_FOLLOW",
    "LOGIN_RE",
    "NO_ACCOUNT",
    "REQUEST_TIMEOUT_S",
    "UNREACHABLE",
    "WRITE_GAP_S",
    "LoginPlan",
    "approval_text",
    "complete_known",
    "linked_token",
    "next_step_lines",
    "partial_comparison_lines",
    "permission_sentence",
    "preflight_refusal",
    "prepare_logins",
    "render_receipt",
]

#: How many logins one call may follow or unfollow. The rest are a count
#: on the card and the receipt, never a second list of names.
FOLLOW_ACT_CAP = 50

#: A longer list is refused before a card and before any request.
FOLLOW_LIST_MAX = 500

#: GitHub's secondary limit is about 80 writes a minute. Writes wait at
#: least this long apart. Reads do not.
WRITE_GAP_S = 0.8

#: Every request the follow tools send, the write included, is given this
#: timeout, and ``pinned_request`` holds the whole call (name lookup, connect,
#: answer) to it. A started receipt's in-flight bound is built from this
#: number, the one the write passes (:func:`_write_bound_s`).
REQUEST_TIMEOUT_S = 20.0

#: Letters, digits, single hyphens, at most 39. Consecutive hyphens fail.
LOGIN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")

FOLLOW_TOOLS = frozenset({"github_follow", "github_unfollow"})

_THREAD = "github-follow"
_USER_URL = "https://api.github.com/user"
_ATTEMPT_CAP = 20

#: The same sentence the GitHub reads raise when this space has no account.
#: ``git_github_manager.tools._NO_ACCOUNT`` is this string.
NO_ACCOUNT = (
    "Error: this space has no GitHub account connected. Connect one on the Workspace page "
    "(a token, or Sign in with GitHub); the GitHub tools refuse here until then."
)

LACKS_FOLLOW = (
    "Error: The linked GitHub account lacks the follow permission. "
    "Re-link it on the Workspace page (disconnect GitHub, then Connect GitHub) "
    "and grant the follow permission (user:follow). "
    "حساب جيت هاب المرتبط لا يملك صلاحية المتابعة. "
    "أعد ربطه من صفحة مساحة العمل (افصل جيت هاب ثم اربطه) وامنح صلاحية المتابعة."
)

#: Token kinds that can hold GitHub's Followers permission although no header
#: shows it ahead of a write: GitHub decides at the first write, and a 401 or
#: 403 there stops the batch (:data:`REFUSED_BY_GITHUB`). Live 2026-11-30: the
#: owner's fine-grained token, with Followers set, was refused before the card.
_DECIDED_BY_GITHUB = frozenset({"fine-grained", "app-user"})

#: A token with no X-OAuth-Scopes header that cannot follow as a person: an
#: installation token, or a kind we do not know.
_NEEDS_CLASSIC = (
    "Error: This token does not list OAuth scopes. "
    "Use Sign in with GitHub on the Workspace page, or a classic token with user:follow. "
    "Nothing was changed. "
    "هذا الرمز لا يعرض صلاحيات أوث. "
    "استخدم تسجيل الدخول بجيت هاب من صفحة مساحة العمل، أو رمزا كلاسيكيا يحمل user:follow. "
    "لم يتغير شيء."
)

#: Added to the receipt when GitHub answered a follow, an unfollow or its read
#: with 401 or 403: that login was not changed and the rest were not sent.
REFUSED_BY_GITHUB = (
    "GitHub refused this account's follow or unfollow (HTTP 401 or 403), so the rest were not sent. "
    "For a fine-grained token: on GitHub, Settings > Developer settings > Personal access tokens > "
    "Fine-grained tokens > this token > Account permissions > Followers: Read and write. "
    "For a classic token: tick user:follow. A rate limit answers the same way: if the permission "
    "is set, try again in a few minutes. "
    "رفض جيت هاب المتابعة أو إلغاءها لهذا الحساب (HTTP 401 أو 403)، فلم يُرسل الباقي. "
    "للرمز الدقيق: في جيت هاب، الإعدادات > إعدادات المطورين > رموز الوصول الشخصية > "
    "الرموز الدقيقة > هذا الرمز > صلاحيات الحساب > المتابِعون: قراءة وكتابة. "
    "للرمز الكلاسيكي: فعّل user:follow. حدّ المعدل يجيب بالطريقة نفسها: إن كانت الصلاحية "
    "مضبوطة فأعد المحاولة بعد دقائق."
)

UNREACHABLE = (
    "Error: GitHub could not be reached, so the follow permission was not checked. "
    "Nothing was changed. "
    "تعذر الوصول إلى جيت هاب، فلم تُفحص صلاحية المتابعة. لم يتغير شيء."
)

_NO_SPACE = (
    "Error: No space is bound, so this GitHub account cannot be used. Nothing was changed. "
    "لا توجد مساحة مرتبطة، فلا يُستخدم حساب جيت هاب. لم يتغير شيء."
)

_EMPTY = (
    "Error: Name the GitHub logins to follow or unfollow. Nothing was changed. "
    "اذكر حسابات جيت هاب التي تُتابَع أو تُلغى متابعتها. لم يتغير شيء."
)

_NOT_TEXT = (
    "Error: Each GitHub login must be text. Nothing was changed. "
    "كل اسم حساب في جيت هاب يجب أن يكون نصا. لم يتغير شيء."
)

_INVALID = (
    "Error: '{shown}' is not a GitHub login. A login is letters, digits and single hyphens, "
    "at most 39 characters. Nothing was changed. "
    "ليس اسم حساب في جيت هاب. الاسم حروف وأرقام وشرطات مفردة، وبحد أقصى 39 حرفا. لم يتغير شيء."
)

_TOO_LONG = (
    "Error: A follow or unfollow list is at most 500 logins. Nothing was changed. "
    "قائمة المتابعة أو إلغاء المتابعة بحد أقصى 500 حساب. لم يتغير شيء."
)

_HEADING = {
    "follow": "chat.github_follow_heading",
    "unfollow": "chat.github_unfollow_heading",
}

#: The catalog sentences, used only when the UI package cannot be imported.
#: The same words as ``kazma_ui.i18n.catalog.chat``.
_CATALOG_FALLBACK = {
    "chat.github_follow_heading": (
        "Will follow these logins:",
        "ستتم متابعة هذه الحسابات:",
    ),
    "chat.github_unfollow_heading": (
        "Will unfollow these logins:",
        "ستُلغى متابعة هذه الحسابات:",
    ),
    "chat.github_follow_more": (
        "and {n} more, not included",
        "و{n} غيرها، غير مشمولة",
    ),
    "chat.github_follow_unknown": (
        "unknown (not repeated; check it on GitHub)",
        "غير معروف (لم يُكرَّر؛ تحقق منه في جيت هاب)",
    ),
    "chat.github_follow_blocked": (
        "blocked (an earlier outcome is unknown and could not be checked; check it on GitHub)",
        "متوقف (نتيجة سابقة غير معروفة ولم يُتحقق منها؛ تحقق منها في جيت هاب)",
    ),
}

#: One call at a time per login in this process, on any event loop and any
#: thread. The set is the lock. The guard covers only the check-and-add (a
#: set operation, never an await and never the HTTP call), so it is a thread
#: lock. An ``asyncio.Lock`` belongs to one loop: a call on a second loop in
#: the same process waited for a wake-up sent from the first loop's thread,
#: which never reached it, or failed as bound to a different event loop.
#: Another process is held off by the receipts.
_HELD_KEYS: set[tuple[str, str]] = set()
_HELD_GUARD = threading.Lock()

_JOURNAL_ERRORS = (sqlite3.Error, OSError, TypeError, ValueError, OverflowError)


@dataclass(frozen=True)
class LoginPlan:
    """Logins this call will change, and how many more are not included."""

    act: tuple[str, ...]
    extra: int


def _shown(raw: str) -> str:
    text = "".join(ch for ch in str(raw) if ch.isprintable() and ch not in "\r\n{}")
    text = text.strip()
    if len(text) > 39:
        text = text[:39]
    return text


def prepare_logins(users: Any) -> tuple[LoginPlan | None, str | None]:
    """``(plan, None)`` or ``(None, sentence)``. No network.

    A bare string is one login. One login that is not a GitHub login refuses
    the whole call. Duplicates collapse, case-insensitively, keeping the first
    spelling. The first :data:`FOLLOW_ACT_CAP` are acted on. The rest, up to
    :data:`FOLLOW_LIST_MAX`, are a count and are not named. A longer list is
    refused whole, before a card, and its names are not repeated.
    """
    if isinstance(users, str):
        users = [users]
    if not isinstance(users, list) or not users:
        return None, _EMPTY
    seen: dict[str, str] = {}
    order: list[str] = []
    for item in users:
        if not isinstance(item, str):
            return None, _NOT_TEXT
        login = item.strip()
        if not LOGIN_RE.fullmatch(login):
            shown = _shown(item) or "(empty)"
            return None, _INVALID.replace("{shown}", shown)
        key = login.casefold()
        if key in seen:
            continue
        seen[key] = login
        order.append(login)
    if not order:
        return None, _EMPTY
    if len(order) > FOLLOW_LIST_MAX:
        return None, _TOO_LONG
    extra = max(0, len(order) - FOLLOW_ACT_CAP)
    return LoginPlan(tuple(order[:FOLLOW_ACT_CAP]), extra), None


def _for_graph(sentence: str) -> str:
    """The preflight sentence. The graph adds one ``Error:`` prefix itself."""
    text = str(sentence or "").strip()
    if text.startswith("Error: "):
        return text[len("Error: "):]
    if text.startswith("Error:"):
        return text[len("Error:"):].lstrip()
    return text


def _pair(key: str) -> tuple[str, str]:
    """The catalog's English and Arabic for one card or receipt line.

    The same guard as the other core modules that read the UI catalog:
    when that package is not installed, the baked sentence is used.
    """
    try:
        from kazma_ui.i18n.catalog.chat import TRANSLATIONS
    except ImportError:
        return _CATALOG_FALLBACK[key]
    row = TRANSLATIONS[key]
    return str(row["en"]), str(row["ar"])


def _card_lines(action: str, plan: LoginPlan) -> str:
    """Both languages, the logins that will change, then a count of the rest."""
    english, arabic = _pair(_HEADING[action])
    lines = [english + " / " + arabic]
    lines.extend("- " + login for login in plan.act)
    if plan.extra:
        more_en, more_ar = _pair("chat.github_follow_more")
        lines.append(more_en.format(n=plan.extra) + " / " + more_ar.format(n=plan.extra))
    return "\n".join(lines)


def approval_text(tool: str, args: Any) -> str | None:
    """The card's login list, or None when this call is not a follow list.

    None leaves the ordinary argument rendering. An invalid list is None
    too: that call is refused before a card is shown. Headings come from
    the catalog, in both languages.
    """
    action = "follow" if tool == "github_follow" else "unfollow" if tool == "github_unfollow" else ""
    if not action:
        return None
    users = args.get("users") if isinstance(args, dict) else None
    plan, problem = prepare_logins(users)
    if problem is not None or plan is None:
        return None
    return _card_lines(action, plan)


def next_step_lines(count: int) -> list[str]:
    """A suggestion the follow-back read may print. It follows or unfollows no one.

    Only a complete comparison calls this. An incomplete one prints
    :func:`partial_comparison_lines` and no count.
    """
    if count <= 0:
        return []
    number = str(int(count))
    return [
        "Next step, if you want: unfollow these " + number
        + ". That asks for your approval; this read did not change anything.",
        "الخطوة التالية، إن أردت: إلغاء متابعة هذا العدد " + number
        + ". ذلك يطلب موافقتك؛ هذه القراءة لم تغيّر شيئا.",
    ]


def partial_comparison_lines() -> list[str]:
    """Both lists are partial. No unfollow count is suggested."""
    return [
        "Both lists are partial: a page was missing, an error, or the page cap was reached. "
        "No unfollow count is suggested.",
        "القائمتان ناقصتان: صفحة مفقودة أو خطأ أو بلغ الحد. لا يُقترح عدد لإلغاء المتابعة.",
    ]


def _shown_status(status: str) -> str:
    if status == "unknown":
        english, arabic = _pair("chat.github_follow_unknown")
        return english + " / " + arabic
    if status == "blocked":
        english, arabic = _pair("chat.github_follow_blocked")
        return english + " / " + arabic
    return status


def _receipt_payload(rows: list[tuple[str, str]]) -> str:
    """The receipt's JSON, from the statuses already decided. No catalog."""
    return json.dumps(
        {"acts": [{"login": login, "status": status} for login, status in rows]},
        ensure_ascii=False,
    )


def _receipt_plain(action: str, rows: list[tuple[str, str]]) -> str:
    """A receipt that cannot raise: the statuses, then their JSON."""
    kind = "follow" if action == "follow" else "unfollow"
    lines = [kind]
    lines.extend("- " + login + ": " + status for login, status in rows)
    return "\n".join(lines) + "\n" + _receipt_payload(rows)


def render_receipt(action: str, rows: list[tuple[str, str]], *, extra: int = 0) -> str:
    """Kazma's own per-login receipt. Not a GitHub body, and not an error line.

    The rows are plain data. A failure while wording them still returns
    those statuses, so a write that was already sent is not reported as an
    unknown effect.
    """
    try:
        return _receipt_words(action, rows, extra=extra)
    except (ImportError, KeyError, TypeError, ValueError):
        logger.warning("[github-follow] receipt text fell back action=%s", action)
        return _receipt_plain(action, rows)


def _receipt_words(action: str, rows: list[tuple[str, str]], *, extra: int) -> str:
    if action == "follow":
        head = (
            "Follow with the GitHub account linked to this space. Each login is one act. "
            "متابعة بحساب جيت هاب المرتبط بهذه المساحة. كل حساب فعل واحد."
        )
    else:
        head = (
            "Unfollow with the GitHub account linked to this space. Each login is one act. "
            "إلغاء المتابعة بحساب جيت هاب المرتبط بهذه المساحة. كل حساب فعل واحد."
        )
    lines = [head]
    for login, status in rows:
        lines.append("- " + login + ": " + _shown_status(status))
    if extra > 0:
        more_en, more_ar = _pair("chat.github_follow_more")
        lines.append(more_en.format(n=extra) + " / " + more_ar.format(n=extra))
    return "\n".join(lines) + "\n" + _receipt_payload(rows)


def _space() -> str:
    """The bound space. Spaces off is the owner's space. No fallback when enforced."""
    from kazma_core.spaces.connected_accounts import connected_space

    return connected_space()


def linked_token() -> str:
    """The bound space's GitHub token. Blocking. Async callers use ``to_thread``.

    When the gateway imports, :func:`get_github_token` is the only source:
    a non-owner space never falls through to the process environment. The
    environment is read only when that module cannot be imported. With
    Spaces enforced and no space bound, :class:`NoSpaceBound` is raised
    and the caller's token is not read.
    """
    from kazma_core.spaces.scope import NoSpaceBound

    try:
        _space()
    except NoSpaceBound:
        raise
    try:
        from kazma_gateway.routers.github_client import get_github_token
    except ImportError:
        from kazma_core.spaces.connected_accounts import owners_environment

        return owners_environment("GITHUB_TOKEN") or ""
    return get_github_token() or ""


def _oauth_scope_header(headers: Any) -> str | None:
    """The ``X-OAuth-Scopes`` value when the header is present, else None.

    Missing and empty are not the same. An empty value is present and means
    the token carries no scopes.
    """
    if headers is None:
        return None
    try:
        keys = list(headers.keys())
    except AttributeError:
        return None
    for key in keys:
        if str(key).lower() == "x-oauth-scopes":
            value = headers[key]
            return "" if value is None else str(value)
    return None


def _token_kind(token: str) -> str:
    if token.startswith("ghs_"):
        return "installation"
    if token.startswith("ghu_"):
        return "app-user"
    if token.startswith("github_pat_"):
        return "fine-grained"
    return "oauth"


def _follow_grant(token: str, status: int, headers: Any) -> str | None:
    """None when this ``GET /user`` response shows the token may follow.

    An OAuth token is judged by ``X-OAuth-Scopes`` as whole scopes: ``user:follow``,
    or the parent scope ``user`` (``read:user`` does not include follow).
    A missing header is a fine-grained or app user token, whose Followers
    permission no header shows: GitHub decides at the first write. Any
    other token with no header cannot follow as a person. An empty header
    is present and means no scopes. Nothing here sends a follow.
    """
    if status >= 500:
        return UNREACHABLE
    if not (200 <= status < 300):
        return LACKS_FOLLOW
    raw = _oauth_scope_header(headers)
    if raw is None:
        kind = _token_kind(token)
        if kind in _DECIDED_BY_GITHUB:
            logger.info("[github-follow] follow permission not shown ahead (%s): GitHub decides", kind)
            return None
        logger.info("[github-follow] no OAuth scope header (%s)", kind)
        return _NEEDS_CLASSIC
    parts = {part.strip() for part in raw.split(",") if part.strip()}
    if "user" in parts or "user:follow" in parts:
        return None
    logger.info("[github-follow] follow permission not shown (%s)", _token_kind(token))
    return LACKS_FOLLOW


def _bearer(token: str) -> dict[str, str]:
    return {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Kazma-Agent-Framework",
        "X-GitHub-Api-Version": "2022-11-28",
        "Authorization": "Bearer " + token,
    }


async def permission_sentence(token: str) -> str | None:
    """None when ``GET /user`` shows the token may follow. Never a follow itself."""
    import httpx

    from kazma_core.security.pinned_request import pinned_request
    from kazma_core.web_acquire.result import AcquisitionError

    try:
        response = await pinned_request(
            "GET", _USER_URL, headers=_bearer(token), timeout=REQUEST_TIMEOUT_S,
        )
    except (AcquisitionError, httpx.HTTPError, TimeoutError, OSError, ValueError) as exc:
        logger.warning("[github-follow] GET /user failed (%s)", type(exc).__name__)
        return UNREACHABLE
    status = int(response.status_code)
    logger.info("[github-follow] GET /user status=%s", status)
    return _follow_grant(token, status, response.headers)


async def preflight_refusal(name: str, arguments: Any) -> str | None:
    """Why this follow must not reach a card, or None when the card may be shown.

    The sentence has no ``Error:`` prefix: the graph adds one. Invalid
    logins, a list over 500, no bound space and a missing permission are
    refused here, before any follow.
    """
    from kazma_core.spaces.scope import NoSpaceBound

    if name not in FOLLOW_TOOLS:
        return None
    # No list yet (the always-ask card routing calls with empty arguments).
    # A present list that is not GitHub logins is refused here, before a card.
    if not isinstance(arguments, dict) or "users" not in arguments:
        return None
    users = arguments.get("users")
    _plan, problem = prepare_logins(users)
    if problem:
        return _for_graph(problem)
    try:
        token = await asyncio.to_thread(linked_token)
    except NoSpaceBound:
        return _for_graph(_NO_SPACE)
    if not token:
        return _for_graph(NO_ACCOUNT)
    problem = await permission_sentence(token)
    if problem:
        return _for_graph(problem)
    return None


def _digest(space: str, action: str, login: str) -> str:
    return hashlib.sha256(
        json.dumps([space, action, login.casefold()], ensure_ascii=False).encode(),
    ).hexdigest()


def _effect_id(base: str, attempt: int) -> str:
    if attempt <= 1:
        return base
    return base + ":" + str(attempt)


def _section_key(space: str, login: str) -> tuple[str, str]:
    """The one key a login's follow AND unfollow share.

    Both change one edge, ``/user/following/{login}``, and both decide from
    the same read of it. With a key per action, a follow and an unfollow of
    one login ran side by side, and one call's read could come before the
    other's write landed: the stale read that reading the receipt first
    closes for two calls of the same action.
    """
    return (space, login.casefold())


def _claim(key: tuple[str, str]) -> bool:
    """Add *key* when no call holds it. The check and the add are one step."""
    with _HELD_GUARD:
        if key in _HELD_KEYS:
            return False
        _HELD_KEYS.add(key)
        return True


def _release(key: tuple[str, str]) -> None:
    with _HELD_GUARD:
        _HELD_KEYS.discard(key)


@asynccontextmanager
async def _login_section(space: str, login: str):
    """Own this login for the receipt, the read, the send and the finish.

    Yields False when another call in this process already owns it, whatever
    the action and whichever event loop or thread it runs on. That call does
    not enter, so the two never overlap. The thread lock is held only for the
    check-and-add and the release, never across an await.
    """
    key = _section_key(space, login)
    owned = _claim(key)
    try:
        yield owned
    finally:
        if owned:
            _release(key)


def _write_bound_s() -> float:
    """How long a started receipt can still be in flight.

    A send stamps its receipt, waits out the write gap, sends with
    :data:`REQUEST_TIMEOUT_S` (a deadline on the whole call), then finishes
    the receipt, whose open may wait the journal's connect timeout. Each
    number is the one that step uses, read when this is asked.
    """
    from kazma_core.agent.effect_journal import _CONNECT_TIMEOUT_S

    return WRITE_GAP_S + REQUEST_TIMEOUT_S + float(_CONNECT_TIMEOUT_S)


def _started_in_flight(started_at: Any) -> bool:
    """A started row younger than the write's bound. Nothing is sent or settled."""
    try:
        age = time.time() - float(started_at)
    except (TypeError, ValueError):
        return True
    return age < _write_bound_s()


def _peek(path: str, effect_id: str) -> tuple[str, float, dict[str, Any] | None] | None:
    """``(state, started_at, result)`` or None. Does not create the database.

    No schema step and no write. The open sees every committed row
    (``connect_read_only(live=True)``), a row committed into a log that a
    writer opened after this read began included: ``immutable=1``, chosen
    when no ``-wal`` was there, read only the main file and missed it.

    A row whose transaction has not committed is invisible to every reader.
    That miss cannot send twice: a send's receipt is taken by one
    ``INSERT OR IGNORE`` under the journal's write lock (``_begin_sync``),
    which waits for that transaction and then refuses the send.
    """
    if not path or not Path(path).is_file():
        return None
    from kazma_core.db.sqlite_session import connect_read_only

    try:
        conn = connect_read_only(path, live=True)
    except (sqlite3.Error, OSError):
        return None
    try:
        row = conn.execute(
            "SELECT state, started_at, result_json FROM tool_effects WHERE effect_id = ?",
            (effect_id,),
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if row is None:
        return None
    result: dict[str, Any] | None = None
    if row[2]:
        try:
            parsed = json.loads(row[2])
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            result = parsed
    try:
        started_at = float(row[1])
    except (TypeError, ValueError):
        started_at = time.time()
    return str(row[0]), started_at, result


def _receipt_sync(action: str, login: str) -> dict[str, Any]:
    """The started receipt, if any, and the id a new send would use.

    Runs in a worker thread: it opens the journal file. Completed rows
    whose status is ``not done`` are evidence of a read and are skipped.
    A started row blocks a blind send. A completed known outcome is the
    id a later deliberate call releases and reuses.

    ``in_flight`` is the started row's age when it was read here, before any
    GET. ``slot_seen`` is the slot's row as read (None when it is not there):
    a send opens only when the slot is still as it was before its GET.
    """
    from kazma_core.paths import tool_effects_db

    space = _space()
    folded = login.casefold()
    base = "github-follow:" + space + ":" + action + ":" + folded
    path = tool_effects_db(create=False)
    started: str | None = None
    started_at: float | None = None
    slot = ""
    slot_seen: tuple[str, float, dict[str, Any] | None] | None = None
    for attempt in range(1, _ATTEMPT_CAP + 1):
        effect_id = _effect_id(base, attempt)
        row = _peek(path, effect_id)
        if row is None:
            slot = effect_id
            break
        state, when, result = row
        if state == "started":
            started = effect_id
            started_at = when
            if attempt < _ATTEMPT_CAP:
                slot = _effect_id(base, attempt + 1)
                slot_seen = _peek(path, slot)
            break
        status = str((result or {}).get("status") or "")
        if status == "not done":
            continue
        slot = effect_id
        slot_seen = row
        break
    return {
        "space": space,
        "started_id": started,
        "started_at": started_at,
        "in_flight": started is not None and _started_in_flight(started_at),
        "slot_id": slot,
        "slot_seen": slot_seen,
        "digest": _digest(space, action, login),
        "tool": "github_follow" if action == "follow" else "github_unfollow",
    }


async def _read_receipt(action: str, login: str) -> dict[str, Any]:
    """This login's receipt, read off the loop. A call reads it before its GET."""
    return await asyncio.to_thread(_receipt_sync, action, login)


def _begin_sync(rec: dict[str, Any]) -> bool:
    from kazma_core.agent.effect_journal import EffectUncertain, _EffectJournal
    from kazma_core.paths import tool_effects_db

    effect_id = str(rec.get("slot_id") or "")
    if not effect_id or rec.get("started_id"):
        return False
    journal = _EffectJournal(tool_effects_db())
    try:
        cached = journal.begin(
            effect_id, rec["digest"], _THREAD, rec["tool"], space=rec["space"],
        )
    except EffectUncertain:
        logger.info("[github-follow] a receipt blocks %s", rec["tool"])
        return False
    except _JOURNAL_ERRORS:
        logger.warning("[github-follow] receipt unavailable for %s", rec["tool"])
        return False
    if cached is None:
        return True
    if str(cached.get("status") or "") == "not done":
        return False
    try:
        if not journal.release_known(effect_id):
            return False
        again = journal.begin(
            effect_id, rec["digest"], _THREAD, rec["tool"], space=rec["space"],
        )
    except EffectUncertain:
        logger.info("[github-follow] a receipt blocks %s", rec["tool"])
        return False
    except _JOURNAL_ERRORS:
        logger.warning("[github-follow] receipt unavailable for %s", rec["tool"])
        return False
    return again is None


def _finish_sync(
    effect_id: str, payload: dict[str, Any], login: str = "", action: str = "",
) -> bool:
    from kazma_core.agent.effect_journal import EffectUncertain, _EffectJournal
    from kazma_core.paths import tool_effects_db

    shown = login or str(payload.get("login") or "")
    journal = _EffectJournal(tool_effects_db())
    try:
        journal.finish(effect_id, payload)
    except (EffectUncertain, *_JOURNAL_ERRORS):
        logger.warning(
            "[github-follow] receipt was not recorded login=%s action=%s",
            shown, action,
        )
        return False
    return True


def _decide_unknown(action: str, read_status: int | None) -> str:
    """``already``, ``resend`` or ``blocked``. Only 204 and 404 are a read.

    Follow took effect on 204. Unfollow took effect on 404. Anything else,
    including no answer and a 5xx, was not checked.
    """
    if read_status not in (204, 404):
        return "blocked"
    took = (
        (action == "follow" and read_status == 204)
        or (action == "unfollow" and read_status == 404)
    )
    return "already" if took else "resend"


async def _apply_started(
    action: str, login: str, rec: dict[str, Any], read_status: int | None,
) -> str | None:
    """Settle the started receipt *rec* showed, or None when it showed none.

    *rec* is :func:`_read_receipt`'s, taken before the GET whose status is
    *read_status*. A started row that was older than the write's bound when
    it was read belongs to a write that had already ended, so a GET sent
    after that read sees what the write did. Read the other way round, a slow
    GET answered before another process's PUT landed settled that receipt as
    ``not done`` and sent a second write (the review of 2026-11-30).

    A row still in flight when read is ``blocked``: nothing is read, sent or
    settled. Without a read (no 204 and no 404), nothing is sent and the
    receipt stays started. A read that shows the act took effect completes
    the receipt and the login is ``already``. A read that shows it did not
    completes it as ``not done`` (the read is the evidence) and the caller
    may send once under a new receipt. Only one call settles a row: the
    finish changes it only while it is still started.
    """
    started = rec.get("started_id")
    if not started:
        return None
    if rec.get("in_flight"):
        return "blocked"
    status = read_status if isinstance(read_status, int) else None
    decision = _decide_unknown(action, status)
    if decision == "blocked":
        return "blocked"
    evidence = {"method": "GET", "status": int(status or 0)}
    if decision == "already":
        outcome = "followed" if action == "follow" else "unfollowed"
        ok = await asyncio.to_thread(_finish_sync, started, {
            "login": login, "status": outcome, "evidence": evidence,
        }, login, action)
        return "already" if ok else "blocked"
    ok = await asyncio.to_thread(_finish_sync, started, {
        "login": login, "status": "not done", "evidence": evidence,
    }, login, action)
    return "resend" if ok else "blocked"


async def _pace_before_write(last: float | None) -> float:
    """The monotonic time after waiting out the write gap. Reads do not call this."""
    now = time.monotonic()
    if last is not None:
        wait = WRITE_GAP_S - (now - last)
        if wait > 0:
            await asyncio.sleep(wait)
            now = time.monotonic()
    return now


async def complete_known(
    action: str, login: str, status: str, *,
    effect_id: str = "", evidence: dict[str, Any] | None = None,
) -> bool:
    """Record a known result and keep the receipt. False when the row was not still started.

    The row stays completed so a call cut short still has every login that
    finished. A later deliberate call releases a known outcome itself.
    A failure to record is logged with the login and the action. The caller
    does not report that login as done.
    """
    payload: dict[str, Any] = {"login": login, "status": status}
    if evidence:
        payload["evidence"] = evidence
    target = effect_id
    if not target:
        rec = await asyncio.to_thread(_receipt_sync, action, login)
        target = str(rec.get("started_id") or rec.get("slot_id") or "")
    if not target:
        return False
    return await asyncio.to_thread(_finish_sync, target, payload, login, action)


async def _open_for_send(
    action: str, login: str, before: dict[str, Any],
) -> tuple[dict[str, Any], bool]:
    """Begin the slot a send uses. False when a started receipt is still open.

    *before* is the receipt read before this call's GET. When the slot is no
    longer what that read showed (another process began, finished or reused
    it since), the GET came before that act and is not evidence for a send:
    nothing is sent.
    """
    rec = await asyncio.to_thread(_receipt_sync, action, login)
    if rec.get("started_id") or not rec.get("slot_id"):
        return rec, False
    if rec.get("slot_id") != before.get("slot_id") or rec.get("slot_seen") != before.get("slot_seen"):
        logger.info("[github-follow] the receipt changed after the read; not sent (%s)", rec["tool"])
        return rec, False
    return rec, await asyncio.to_thread(_begin_sync, rec)
