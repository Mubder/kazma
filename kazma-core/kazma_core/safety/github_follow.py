"""Follow and unfollow on the GitHub account linked to the bound space.

The skill sends the HTTP. This module is the one decision the approval
card, the preflight and the skill share: which logins a call may change,
whether the token shows the follow permission, and the words both
languages use. A missing permission is refused before a card and before
any follow is sent.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

__all__ = [
    "FOLLOW_ACT_CAP",
    "FOLLOW_TOOLS",
    "LACKS_FOLLOW",
    "LOGIN_RE",
    "NO_ACCOUNT",
    "UNREACHABLE",
    "LoginPlan",
    "admit_write",
    "approval_text",
    "complete_known",
    "linked_token",
    "next_step_lines",
    "permission_sentence",
    "preflight_refusal",
    "prepare_logins",
    "render_receipt",
]

#: How many logins one call may follow or unfollow. The rest are named
#: and not sent.
FOLLOW_ACT_CAP = 100

#: Letters, digits, single hyphens, at most 39. Consecutive hyphens fail.
LOGIN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")

FOLLOW_TOOLS = frozenset({"github_follow", "github_unfollow"})

_THREAD = "github-follow"
_USER_URL = "https://api.github.com/user"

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

UNREACHABLE = (
    "Error: GitHub could not be reached, so the follow permission was not checked. "
    "Nothing was changed. "
    "تعذر الوصول إلى جيت هاب، فلم تُفحص صلاحية المتابعة. لم يتغير شيء."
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

_WILL = {
    "follow": ("Will follow these logins:", "ستتم متابعة هذه الحسابات:"),
    "unfollow": ("Will unfollow these logins:", "ستُلغى متابعة هذه الحسابات:"),
}
_HELD = (
    "Will not change these logins (over the limit of 100):",
    "لن تُغيَّر هذه الحسابات (تجاوزت حد 100):",
)

_JOURNAL_ERRORS = (sqlite3.Error, OSError, TypeError, ValueError, OverflowError)


@dataclass(frozen=True)
class LoginPlan:
    """Logins this call will change, then logins over the cap (not sent)."""

    act: tuple[str, ...]
    held: tuple[str, ...]


def _shown(raw: str) -> str:
    text = "".join(ch for ch in str(raw) if ch.isprintable() and ch not in "\r\n{}")
    text = text.strip()
    if len(text) > 39:
        text = text[:39]
    return text


def prepare_logins(users: Any) -> tuple[LoginPlan | None, str | None]:
    """``(plan, None)`` or ``(None, sentence)``. No network.

    One login that is not a GitHub login refuses the whole call. Duplicates
    collapse, case-insensitively, keeping the first spelling. The first
    :data:`FOLLOW_ACT_CAP` are acted on; the rest are held and said.
    """
    if isinstance(users, str) or not isinstance(users, list) or not users:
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
    return LoginPlan(
        tuple(order[:FOLLOW_ACT_CAP]), tuple(order[FOLLOW_ACT_CAP:]),
    ), None


def _for_graph(sentence: str) -> str:
    """The preflight sentence. The graph adds one ``Error:`` prefix itself."""
    text = str(sentence or "").strip()
    if text.startswith("Error: "):
        return text[len("Error: "):]
    if text.startswith("Error:"):
        return text[len("Error:"):].lstrip()
    return text


def _card_lines(action: str, plan: LoginPlan) -> str:
    """Both languages, every login that will change, then those that will not."""
    english, arabic = _WILL[action]
    lines = [english + " / " + arabic]
    lines.extend("- " + login for login in plan.act)
    if plan.held:
        lines.append(_HELD[0] + " / " + _HELD[1])
        lines.extend("- " + login for login in plan.held)
    return "\n".join(lines)


def approval_text(tool: str, args: Any) -> str | None:
    """The card's login list, or None when this call is not a follow list.

    None leaves the ordinary argument rendering. An invalid list is None
    too: that call is refused before a card is shown.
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
    """A suggestion the follow-back read may print. It follows or unfollows no one."""
    if count <= 0:
        return []
    number = str(int(count))
    return [
        "Next step, if you want: unfollow these " + number
        + ". That asks for your approval; this read did not change anything.",
        "الخطوة التالية، إن أردت: إلغاء متابعة هذا العدد " + number
        + ". ذلك يطلب موافقتك؛ هذه القراءة لم تغيّر شيئا.",
    ]


def render_receipt(action: str, rows: list[tuple[str, str]]) -> str:
    """Kazma's own per-login receipt. Not a GitHub body, and not an error line."""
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
        lines.append("- " + login + ": " + status)
    if any(status == "refused" for _login, status in rows):
        lines.append(
            "Some logins were over the limit of 100 and were not changed. "
            "بعض الحسابات تجاوزت حد 100 ولم تُغيَّر."
        )
    payload = json.dumps(
        {"acts": [{"login": login, "status": status} for login, status in rows]},
        ensure_ascii=False,
    )
    return "\n".join(lines) + "\n" + payload


def linked_token() -> str:
    """The bound space's GitHub token. Blocking. Async callers use ``to_thread``.

    When the gateway imports, :func:`get_github_token` is the only source:
    a non-owner space never falls through to the process environment. The
    environment is read only when that module cannot be imported.
    """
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
    A missing header does not prove Followers write. A GitHub App user token
    and a fine-grained PAT do not list that permission, and an installation
    token cannot follow as the user, so a missing header is refused. Nothing
    here sends a follow.
    """
    if status >= 500:
        return UNREACHABLE
    if not (200 <= status < 300):
        return LACKS_FOLLOW
    raw = _oauth_scope_header(headers)
    if raw is None:
        logger.info("[github-follow] follow permission not shown (%s)", _token_kind(token))
        return LACKS_FOLLOW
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
            "GET", _USER_URL, headers=_bearer(token), timeout=20.0,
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
    logins and a missing permission are refused here, before any follow.
    """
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
    token = await asyncio.to_thread(linked_token)
    if not token:
        return _for_graph(NO_ACCOUNT)
    problem = await permission_sentence(token)
    if problem:
        return _for_graph(problem)
    return None


def _space_id() -> str:
    from kazma_core.spaces.scope import OWNER_SPACE_ID, current_scope

    bound = current_scope()
    space = "" if bound is None else str(getattr(bound, "space_id", "") or "")
    return space or OWNER_SPACE_ID


def _ids(action: str, login: str) -> tuple[str, str, str, str]:
    space = _space_id()
    folded = login.casefold()
    effect_id = "github-follow:" + space + ":" + action + ":" + folded
    digest = hashlib.sha256(
        json.dumps([space, action, folded], ensure_ascii=False).encode(),
    ).hexdigest()
    tool = "github_follow" if action == "follow" else "github_unfollow"
    return effect_id, digest, tool, space


def _open_journal() -> Any:
    from kazma_core.agent.effect_journal import _EffectJournal
    from kazma_core.paths import tool_effects_db

    return _EffectJournal(tool_effects_db())


async def admit_write(action: str, login: str) -> bool:
    """True when this login's write may be sent.

    A started receipt blocks the send: an unknown outcome is not retried.
    A completed receipt is a known earlier act; it is released and this
    deliberate call may proceed. When the receipt cannot be written, nothing
    is sent.
    """
    from kazma_core.agent.effect_journal import EffectUncertain

    journal = _open_journal()
    effect_id, digest, tool, space = _ids(action, login)
    try:
        cached = await asyncio.to_thread(
            journal.begin, effect_id, digest, _THREAD, tool, space=space,
        )
    except EffectUncertain:
        logger.info("[github-follow] a receipt blocks %s %s", action, login)
        return False
    except _JOURNAL_ERRORS:
        logger.warning("[github-follow] receipt unavailable for %s", action)
        return False
    if cached is None:
        return True
    try:
        released = await asyncio.to_thread(journal.release_known, effect_id)
        if not released:
            return False
        again = await asyncio.to_thread(
            journal.begin, effect_id, digest, _THREAD, tool, space=space,
        )
    except EffectUncertain:
        logger.info("[github-follow] a receipt blocks %s %s", action, login)
        return False
    except _JOURNAL_ERRORS:
        logger.warning("[github-follow] receipt unavailable for %s", action)
        return False
    return again is None


async def complete_known(action: str, login: str, status: str) -> None:
    """Record a known result and release it so a later deliberate call can run.

    A failure to record leaves the row started. The next call does not send.
    """
    from kazma_core.agent.effect_journal import EffectUncertain

    journal = _open_journal()
    effect_id, _digest, _tool, _space = _ids(action, login)
    try:
        await asyncio.to_thread(
            journal.finish, effect_id, {"login": login, "status": status},
        )
    except EffectUncertain:
        logger.warning("[github-follow] known result was not recorded for %s", action)
        return
    except _JOURNAL_ERRORS:
        logger.warning("[github-follow] known result was not recorded for %s", action)
        return
    try:
        await asyncio.to_thread(journal.release_known, effect_id)
    except _JOURNAL_ERRORS:
        logger.warning("[github-follow] known result stays recorded for %s", action)
