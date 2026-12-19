"""Poll X mentions and route summons into the auto-reply pipeline.

Modelled on :mod:`kazma_core.x_api.scheduled_fire`, with three differences
that come straight from what that loop taught us:

**It installs a tenant before touching config.** Provider and connector
credentials are tenant-scoped vault rows; a loop with no ContextVar resolves
none of them. Measured on the live install 2026-09-17: ``ConfigStore.get()``
returns 4/4 X credentials with ``tenant="default"`` installed and **0/4**
without. Cron and connector-health both shipped this bug before this loop
existed; it is not a theoretical hazard.

**Read quota is the budget, not rate limit.** The Free tier cannot call this
endpoint at all, and the paid tiers meter *tweets read* per month. Poll
interval is operator config with a 60s floor, and ``since_id`` means a quiet
account costs one near-empty response per poll rather than a re-read of the
window. A page shorter than the size asked for is the end. After three polls
with no new mention the wait doubles each time, up to one hour, and the
health block shows that wait.

**A summon is an @mention.** Allowlist (or ``anyone``), optional trigger,
not our own tweet. A bare reply under Kazma's own post is ignored (X
pre-fills @handle). A *quote* of someone else, or an x.com / t.co status
link in the mention, is the post to react to even if the mention sits
under our tweet. A standalone ``@handle 😂`` is a summon. Everything that
survives goes to
:func:`kazma_core.x_api.reply.handle_summon`, which claims it idempotently
before spending a model call.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from kazma_core.db import availability

logger = logging.getLogger(__name__)

__all__ = [
    "start_mentions_loop",
    "stop_mentions_loop",
    "ensure_mentions_loop",
    "get_mentions_task",
    "poll_once",
    "read_the_rest",
]

_loop_task: asyncio.Task | None = None
#: (user_id, handle) for the connected account. It cannot change without
#: new credentials, but the poller called verify_credentials on EVERY
#: cycle -- a request per 10 minutes forever, and two identical rows in
#: the audit log for every poll, burying the posts.
_identity: tuple[str, str] | None = None
_identity_key = ""
_DEFAULT_POLL = 600.0
#: Consecutive failures before the loop backs off hard. A 429 or a revoked
#: token should not mean one doomed request every ten minutes forever.
_MAX_CONSECUTIVE_ERRORS = 5
_BACKOFF_S = 3600.0
#: A 429 waits until reset, and not past one poll plus this cushion.
_RATE_CUSHION_S = 30.0
_pages_this_poll = 0
#: Successful polls in a row that found no new mention. Three, then the
#: wait doubles from the configured interval, and not past one hour.
_quiet_empty = 0


def get_mentions_task() -> asyncio.Task | None:
    return _loop_task


async def start_mentions_loop(poll_interval: float | None = None) -> None:
    """Start the poller (idempotent). Called once from the app lifespan."""
    global _loop_task
    if _loop_task is not None and not _loop_task.done():
        return
    from kazma_core.background import spawn_background

    _loop_task = spawn_background(
        _loop(poll_interval), name="x-mentions-poll", never_completes=True
    )
    logger.info("[x-mentions] poller started")


async def stop_mentions_loop() -> None:
    global _loop_task, _identity
    _identity = None
    if _loop_task is not None:
        from kazma_core.bounded_cancel import cancel_and_wait

        await cancel_and_wait(_loop_task, what="X mentions poller")
        _loop_task = None
        logger.info("[x-mentions] poller stopped")


async def ensure_mentions_loop() -> bool:
    """Start or stop the poller to match live config. Returns whether it is running.

    Called from boot AND from Settings save, so turning auto-reply on in a
    running server no longer needs a restart. Config is re-read under
    tenant ``default`` because connector credentials are tenant-scoped -- the
    owner's space, whole, once Spaces is enforced (``x_work_scope``): the
    poller answers mentions of the owner's X account.

    A settings save comes through here, so the quiet wait returns to the
    configured interval.
    """
    _reset_quiet_interval()
    from kazma_core.x_api.filtered_stream import filtered_stream_status
    from kazma_core.x_api.ownership import x_work_scope
    from kazma_core.x_api.stance import get_reply_config

    owners = await asyncio.to_thread(x_work_scope, "default")
    with owners():
        # The stream status reads the owner's entitlements. Outside this
        # scope that read asks for a space and the poller never starts.
        cfg = await asyncio.to_thread(get_reply_config)  # ConfigStore + vault reads
        stream = await asyncio.to_thread(filtered_stream_status)
    if stream == "on":
        logger.error("[x-mentions] filtered stream stays off")
    if cfg.can_draft():
        await start_mentions_loop()
        task = get_mentions_task()
        return task is not None and not task.done()
    await stop_mentions_loop()
    return False


async def _loop(poll_interval: float | None) -> None:
    from kazma_core.x_api.client import XApiError
    from kazma_core.x_api.health import record_cycle

    errors = 0
    while True:
        wait = poll_interval or _DEFAULT_POLL
        # Settings and the post ledger live in the database: a poll while it
        # is away only fails (and counts toward the hour's backoff). The
        # outage is said once, by db.availability.
        if await availability.wait_while_away():
            return
        try:
            from kazma_core.x_api.ownership import x_work_scope

            # Everything below reads tenant-scoped config/credentials: the
            # owner's (the owner's space, whole, once Spaces is enforced).
            owners = await asyncio.to_thread(x_work_scope, "default")
            with owners():
                from kazma_core.x_api.stance import get_reply_config

                # Off the loop (ConfigStore reads). to_thread copies the
                # context, so tenant_scope still applies in the thread.
                cfg = await asyncio.to_thread(get_reply_config)
                if poll_interval is None:
                    wait = float(cfg.poll_interval_s)
                if cfg.can_draft():
                    await poll_once(cfg=cfg)
                    wait = _quiet_interval(wait)
            errors = 0
            await asyncio.to_thread(
                record_cycle, "mentions", success=True, interval=wait, pages=_pages_this_poll,
            )
        except asyncio.CancelledError:
            raise
        except XApiError as exc:
            if exc.status == 429:
                wait = _rate_limit_wait(exc, poll_interval=wait)
                await asyncio.to_thread(
                    record_cycle, "mentions", success=False, interval=wait,
                    error=_describe_failure(exc), rate_limited=True, pages=_pages_this_poll,
                )
                logger.warning("[x-mentions] rate limited (HTTP 429); waiting %.0fs", wait)
            else:
                errors, wait = await _count_hard_failure(exc, errors=errors, wait=wait)
        except Exception as exc:
            errors, wait = await _count_hard_failure(exc, errors=errors, wait=wait)
        await asyncio.sleep(wait)


#: The statuses X answers when the account may not read mentions: the Free
#: tier, a revoked or wrong token. Only these get the tier/token advice.
_REFUSED_STATUSES = frozenset({401, 403})


def _remember_pages(count: int) -> None:
    global _pages_this_poll
    _pages_this_poll = int(count or 0)


def _reset_quiet_interval() -> None:
    """The configured interval again: Refresh, a settings save, or a new mention."""
    global _quiet_empty
    _quiet_empty = 0


def _note_quiet_poll(*, found_new: bool) -> None:
    """Count a scheduled poll that reached X. A new mention clears the run."""
    global _quiet_empty
    _quiet_empty = 0 if found_new else _quiet_empty + 1


def _quiet_interval(base: float) -> float:
    """Wait after quiet polls. Under three empty polls, the configured interval.

    From the third empty poll the wait doubles each time and stops at one
    hour. It never goes under ``base`` (``connectors.x.reply.poll_interval_s``
    on the normal path).
    """
    configured = float(base)
    if _quiet_empty < 3:
        return configured
    wait = configured
    for _ in range(_quiet_empty - 2):
        if wait <= 0 or wait >= _BACKOFF_S:
            break
        wait *= 2
    if wait > _BACKOFF_S:
        wait = _BACKOFF_S
    if wait < configured:
        return configured
    return wait


async def _read_usage(client: Any) -> None:
    """One usage read after mentions succeeded. The class, not the instance:
    a mock invents attributes and would look like a usage call."""
    from kazma_core.x_api.client import XApiError
    from kazma_core.x_api.health import remember_usage, usage_refused

    if usage_refused():
        return
    method = getattr(type(client), "get_usage", None)
    if method is None:
        return
    try:
        body = await method(client)
    except XApiError as exc:
        if exc.status == 403:
            remember_usage(None, entitled=False)
        return
    if isinstance(body, dict):
        remember_usage(body, entitled=True)


def _rate_limit_wait(exc: BaseException, *, poll_interval: float, now: float | None = None) -> float:
    """Sleep until X's reset, and not past one poll interval plus a cushion."""
    import math
    import time

    clock = time.time() if now is None else now
    cap = max(1.0, float(poll_interval)) + _RATE_CUSHION_S
    waits: list[float] = []
    for value, absolute in (
        (getattr(exc, "retry_after_seconds", None), False),
        (getattr(exc, "rate_limit_reset", None), True),
    ):
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number) and number >= 0:
            waits.append(number - clock if absolute else number)
    if not waits:
        return max(1.0, min(cap, float(poll_interval)))
    return max(1.0, min(cap, max(waits)))


async def _count_hard_failure(exc: BaseException, *, errors: int, wait: float) -> tuple[int, float]:
    """401, 403, and transport failures still earn the hour of backoff."""
    from kazma_core.x_api.health import record_cycle

    errors += 1
    await asyncio.to_thread(
        record_cycle, "mentions", success=False, interval=wait, error=_describe_failure(exc),
        http_status=getattr(exc, "status", None),
    )
    logger.error("[x-mentions] poll error (%d consecutive): %s", errors,
                 _describe_failure(exc), exc_info=True)
    if errors >= _MAX_CONSECUTIVE_ERRORS:
        logger.error(
            "[x-mentions] %d consecutive failures — backing off %.0fs. %s",
            errors, _BACKOFF_S, _failure_advice(exc),
        )
        return 0, _BACKOFF_S
    return errors, wait


def _describe_failure(exc: BaseException) -> str:
    """The poll failure in one line: X's own words and status, or the error."""
    from kazma_core.x_api.client import XApiError

    if isinstance(exc, XApiError):
        text = str(exc) or "X API error"
        return f"{text} (HTTP {exc.status})" if exc.status else text
    return f"{type(exc).__name__}: {exc}"[:300]


def _failure_advice(exc: BaseException) -> str:
    """What to check after a run of failures, from the LAST failure's kind.

    It always said "check the X tier and the tokens"; on 2026-10-28 the
    failures were timeouts during a network outage, and that advice sent the
    reader to the wrong place.
    """
    from kazma_core.x_api.client import XApiError

    if isinstance(exc, XApiError) and exc.status in _REFUSED_STATUSES:
        return (f"X refused the request (HTTP {exc.status}): check the X tier "
                "(Free cannot read mentions) and the tokens.")
    if isinstance(exc, XApiError) and exc.status == 429:
        return "X is rate limiting (HTTP 429): the read quota or the poll interval."
    if isinstance(exc, XApiError) and exc.status == 0:
        return f"X could not be reached ({exc}): the network or X itself."
    return f"Last error: {_describe_failure(exc)}"


#: X ids are snowflakes: ``(id >> 22)`` is milliseconds since this epoch.
_TWITTER_EPOCH_MS = 1288834974657


def _snowflake_start_time(tweet_id: str, *, later_s: int = 0) -> str:
    """The second a tweet id was minted in, as X's ``start_time``, or "".
    *later_s* seconds on, it is an ``end_time`` that still covers the id.

    The mentions cursor asks X for mentions FROM this moment instead of
    "after this id". X answers ``since_id=<deleted tweet>`` with
    ``result_count: 0`` forever (live 2026-09-18), and the fallback that
    recovered from it re-read the latest window on EVERY quiet poll, because
    a quiet account and a dead cursor look the same: 25 billed tweet reads
    every 10 minutes, with a WARNING each time (live 2026-09-26). A time
    cannot be deleted. Floored to the second, so the boundary tweet itself
    comes back (X's start_time is inclusive) and is dropped by id.
    """
    try:
        n = int(str(tweet_id or "").strip())
    except ValueError:
        return ""
    if n <= 0:
        return ""
    ms = (n >> 22) + _TWITTER_EPOCH_MS
    return datetime.fromtimestamp(ms / 1000 + later_s, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


#: Polls one press of "Read the rest now" may take: 800 mentions at X's
#: smaller page size are 11.
_REST_POLLS = 12
#: How far before the first read a mention may have been written and still be
#: answered: whoever switches replies on does not expect them under old posts.
_FIRST_READ_ANSWERS_S = 86400.0


def written_at(tweet: dict[str, Any]) -> float | None:
    """When X says a post was written, else the time in its id, else None (ids
    from before November 2010 hold no time)."""
    try:
        return datetime.fromisoformat(str(tweet.get("created_at") or "")).timestamp()
    except ValueError:
        pass
    ident = str(tweet.get("id") or "")
    ms = int(ident) >> 22 if ident.isascii() and ident.isdigit() else 0
    return (ms + _TWITTER_EPOCH_MS) / 1000 if ms > 86_400_000 else None


def _read_people(
    store: Any, tweets: list[dict[str, Any]], *, account_id: str, handle: str,
) -> tuple[dict[str, dict[str, Any]], set[str], set[str]]:
    """Who wrote each mention, the mentions of people who asked for replies to
    stop, in this batch or before it, and of those the ones that ask it.

    The whole batch is read for withdrawals before any trigger, classifier,
    draft or send: a later STOP must protect even an earlier pending question.
    Run in a worker thread, because three pages of long posts take a while.
    """
    from kazma_core.x_api.consent import mention_facts, opts_out
    from kazma_core.x_api.context import source_text

    people, stopped, asking = {}, set(), set()
    for tweet in tweets:
        tid = str(tweet.get("id") or "")
        people[tid] = who = mention_facts(tweet, account_id=account_id, handle=handle)
        if opts_out(source_text(tweet)):
            stopped.add(tid)
            if who["recipient"] and store.suppress(who["recipient"], mention_id=tid):
                asking.add(tid)
    gone = {key for key in {who["recipient"] for who in people.values()} if key and store.is_suppressed(key)}
    return people, stopped | {tid for tid, who in people.items() if who["recipient"] in gone}, asking


def _leave_unanswered(
    store: Any, tweets: list[dict[str, Any]], *, before: float, users: dict[str, dict[str, Any]],
    people: dict[str, dict[str, Any]], but_not: set[str], my_handle: str,
) -> list[dict[str, Any]]:
    """Keep the mentions written *before* that time without a draft; a person
    can still ask for one with Retry. Returns their summary rows. Run in a
    worker thread, in one write: a first read can bring 300 of them."""
    from kazma_core.x_api.context import source_text
    from kazma_core.x_api.governance import REASONS

    old = []
    for tweet in tweets:
        tid, written = str(tweet.get("id") or ""), written_at(tweet)
        name = str((users.get(str(tweet.get("author_id") or "")) or {}).get("username") or "").lower()
        if tid and tid not in but_not and written is not None and written < before and name != my_handle:
            old.append((tid, name, source_text(tweet), people[tid]))
    if old:
        store.record_unanswered(old, REASONS["before_start"])
        logger.info("[x-mentions] %d older mention(s) read and not answered", len(old))
    return [{"mention": row[0], "action": "skipped", "reason": REASONS["before_start"]} for row in old]


def _id_key(tweet_id: str) -> tuple[int, str]:
    """Order snowflake ids as numbers (they are longer when newer)."""
    s = str(tweet_id or "").strip()
    return (len(s), s)


def _reached(posts: list[dict[str, Any]], *, more: bool, since: str, until: str, top: str) -> tuple[str, str]:
    """``(low, high)``: every mention from *low* to *high* has now been read.

    X answers newest first, so a read that stopped early (*more*) left the
    older ones unread: *low* is then the oldest post it returned, and the
    cursor itself when it read all the way down. The stretch an earlier poll
    had read (*until*..*top*) is joined to it. When this read did not come
    down to that stretch, everything under *low* counts as unread again: a
    mention read twice is skipped as handled, one left out is lost.
    """
    ids = sorted((str(post["id"]) for post in posts if post.get("id")), key=_id_key)
    low = ids[0] if more and ids else since
    high = ids[-1] if ids else since
    if until and _id_key(low) <= _id_key(top):
        low, high = min(low, until, key=_id_key), max(high, top, key=_id_key)
    return max(low, since, key=_id_key), max(high, since, key=_id_key)


async def _read_mentions(
    client: Any, uid: str, *, since_id: str, until: str = "",
) -> tuple[list[dict[str, Any]], dict[str, Any], int, bool]:
    """One poll's reads: posts, includes, pages, and whether older ones are left.

    Up to three pages. The cursor is the time the last handled mention was
    minted (see _snowflake_start_time), never its id. One read per page.
    With *until*, the poll before stopped early and this one goes on below it.
    """
    start_time = _snowflake_start_time(since_id) if since_id else ""
    reader = getattr(client, "read_mention_pages", None)
    if reader is None:
        window = {"start_time": start_time} if start_time else {}
        tweets, includes = await client.get_mentions(uid, **window)
        return tweets, includes, 1, False
    if not until:
        tweets, includes, pages = await reader(uid, start_time=start_time, max_results=100)
        return tweets, includes, pages, bool(includes.pop("_kazma_more", False))
    older = {"start_time": start_time, "end_time": _snowflake_start_time(until, later_s=1), "to_the_end": True}
    tweets, includes, pages = await reader(uid, max_results=100, **older)
    more = bool(includes.pop("_kazma_more", False))
    if more and not any(_id_key(str(t.get("id") or "")) < _id_key(until) for t in tweets):
        # Three full pages from the one second already read. X keeps 800
        # mentions, so eight pages pass it: the poller cannot stay stuck here.
        tweets, includes, again = await reader(uid, max_results=100, max_pages=8, **older)
        pages += again
        more = bool(includes.pop("_kazma_more", False))
    return tweets, includes, pages, more


def _index_users(includes: dict[str, Any]) -> dict[str, dict[str, Any]]:
    users = includes.get("users")
    if not isinstance(users, list):
        return {}
    return {str(u.get("id")): u for u in users if isinstance(u, dict) and u.get("id")}


def _parent_id(tweet: dict[str, Any]) -> str:
    """The tweet this mention replies to, or "" if it is a standalone post."""
    return _ref_id(tweet, "replied_to")


def _ref_id(tweet: dict[str, Any], typ: str) -> str:
    refs = tweet.get("referenced_tweets")
    if not isinstance(refs, list):
        return ""
    for ref in refs:
        if isinstance(ref, dict) and ref.get("type") == typ:
            return str(ref.get("id") or "")
    return ""


def _index_tweets(includes: dict[str, Any]) -> dict[str, dict[str, Any]]:
    tweets = includes.get("tweets")
    if not isinstance(tweets, list):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for t in tweets:
        if isinstance(t, dict) and t.get("id"):
            out[str(t["id"])] = t
    return out


def _tweet_id_from_post(tweet: dict[str, Any], text: str) -> str:
    """Numeric status id of an x.com link pasted in a mention, without a fetch.

    X wraps every link in a t.co redirect and reports where it points in the
    post's own ``entities`` (``expanded_url``, also under ``note_tweet`` for a
    long post). This used to follow the redirect with a raw ``httpx.get``
    before any other check (audit 2026-10-26 AUD-002): anyone mentioning the
    account chose a URL the server fetched -- no public-address check, no
    body cap, no total deadline -- and a slow one stalled the poller.
    """
    from kazma_core.x_api.reply import parse_tweet_url

    tid, _handle = parse_tweet_url(text)
    if tid:
        return tid
    sources: list[Any] = [tweet.get("entities")]
    note = tweet.get("note_tweet")
    if isinstance(note, dict):
        sources.append(note.get("entities"))
    for ents in sources:
        urls = ents.get("urls") if isinstance(ents, dict) else None
        for entry in urls if isinstance(urls, list) else ():
            if not isinstance(entry, dict):
                continue
            for key in ("expanded_url", "unwound_url"):
                tid, _handle = parse_tweet_url(str(entry.get(key) or ""))
                if tid:
                    return tid
    return ""


async def _walk_off_ours(
    client: Any,
    tweet: dict[str, Any],
    includes: dict[str, Any],
    my_user_id: str,
    *,
    hops: int = 8,
    seen: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Climb replied_to / quoted until the post is not ours.

    Deep-thread follow-ups sit under Kazma's last reply, so the immediate
    parent is us. One extra hop after leaving our tweets prefers the
    original (SpaceX/NVIDIA/…) over the operator's previous @mention.
    ``seen`` collects the posts this walk already read, for the transcript.
    """
    from kazma_core.x_api.client import XApiError

    def _keep(post: Any) -> None:
        if seen is not None and isinstance(post, dict) and post.get("id"):
            seen.append(dict(post))

    current = dict(tweet or {})
    inc = dict(includes or {})
    my = str(my_user_id or "")
    _keep(current)
    for _ in range(max(1, hops)):
        _keep(current)
        author = str(current.get("author_id") or "")
        if author and my and author != my:
            up = _ref_id(current, "quoted") or _ref_id(current, "replied_to")
            if up:
                bundled = _index_tweets(inc).get(up)
                nxt, ninc = bundled, inc
                if nxt is None:
                    try:
                        nxt, ninc = await client.get_tweet(up)
                    except XApiError:
                        nxt = None
                if nxt and str(nxt.get("author_id") or "") != my:
                    _keep(nxt)
                    return dict(nxt), dict(ninc or inc)
            return current, inc
        up = _ref_id(current, "quoted") or _ref_id(current, "replied_to")
        if not up:
            return current, inc
        bundled = _index_tweets(inc).get(up)
        if bundled is not None:
            current = bundled
            continue
        try:
            current, inc = await client.get_tweet(up)
        except XApiError:
            return current, inc
    return current, inc


def _followers(user: dict[str, Any] | None) -> int | None:
    if not isinstance(user, dict):
        return None
    metrics = user.get("public_metrics")
    if isinstance(metrics, dict) and "followers_count" in metrics:
        try:
            return int(metrics["followers_count"])
        except (TypeError, ValueError):
            return None
    return None


async def poll_once(cfg: Any = None, *, ignore_cursor: bool = False) -> list[dict[str, Any]]:
    """One poll cycle. Returns a summary row per mention considered.

    Separated from the loop so tests, ``/x poll``, and the Conversations
    Refresh button can drive a single cycle without a running task.

    ``ignore_cursor`` (operator Refresh): do not pass ``since_id``, and
    return the quiet wait to the configured interval. A deleted mention
    as cursor makes X's mentions endpoint return
    ``result_count: 0`` forever, which is what made a brand-new @KazmaAI
    mention invisible after hard-refresh. Already-handled ids are still
    skipped via the store.
    """
    from kazma_core.x_api.client import XApiError, XClient
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.reply import handle_summon
    from kazma_core.x_api.reply_store import get_reply_store
    from kazma_core.x_api.stance import get_reply_config

    if ignore_cursor:
        _reset_quiet_interval()
    cfg = cfg or await asyncio.to_thread(get_reply_config)
    xcfg = await asyncio.to_thread(get_x_config)
    if not xcfg.can_post():
        logger.debug("[x-mentions] X connector cannot post — not polling")
        return []

    client = XClient(xcfg.credentials)
    store = await asyncio.to_thread(get_reply_store)

    global _identity, _identity_key
    from kazma_core.x_api.account_binding import credential_revision, record_account
    from kazma_core.x_api.ownership import x_tenant_id

    # With no tenant bound the tenant rule is a settings read (audit 2026-10-26 AUD-111).
    identity_key = await asyncio.to_thread(x_tenant_id) + ":" + credential_revision(xcfg.credentials)
    if _identity is None or _identity_key != identity_key:
        try:
            me = await client.verify_credentials()
            if not me.get("id"):
                return []
            # Only a fresh verification owns the audience and its timestamp.
            uid = await asyncio.to_thread(record_account, xcfg.credentials, me)
            my_handle = str(me.get("username") or "").lower()
            _identity = (uid, my_handle)
            _identity_key = identity_key
        except XApiError as exc:
            logger.warning("[x-mentions] identity lookup failed: %s", exc)
            return []
    else:
        uid, my_handle = _identity
        if getattr(xcfg, "account_id", "") == uid and getattr(xcfg, "verified_username", ""):
            my_handle = xcfg.verified_username.lower()

    stored_since = await asyncio.to_thread(store.get_since_id, account_id=uid)
    since_id = "" if ignore_cursor else stored_since
    until, top = await asyncio.to_thread(store.unread_mentions, account_id=uid)
    place = (stored_since, until, top)
    going_on = bool(until) and not ignore_cursor
    pages = 0
    try:
        tweets, includes, pages, more = await _read_mentions(
            client, uid, since_id=since_id, until=until if going_on else "")
        low, high = _reached(tweets, more=more, since=stored_since, until=until, top=top)
        if since_id:
            # start_time is inclusive and second-grained: drop the boundary
            # mention and anything older in the same second.
            tweets = [t for t in tweets if _id_key(str(t.get("id") or "")) > _id_key(since_id)]
        if going_on:
            tweets = [t for t in tweets if _id_key(str(t.get("id") or "")) < _id_key(until)]
    except XApiError as exc:
        _remember_pages(pages)
        if exc.status in (401, 403):
            logger.error(
                "[x-mentions] HTTP %d reading mentions. Check X account access, "
                "app permissions and endpoint entitlement. Poller will keep "
                "retrying; disable it with connectors.x.reply.enabled=false.",
                exc.status,
            )
        raise
    _remember_pages(pages)
    await _read_usage(client)

    async def _save_place() -> None:
        """The cursor moves only over mentions that were read. A poll that ran
        beside this one and got further keeps its place."""
        if _id_key(low) > _id_key(stored_since):
            logger.info("[x-mentions] more mentions than one poll reads; the next poll goes on below %s", low)
            await asyncio.to_thread(store.move_mentions, account_id=uid, was=place, to=(stored_since, low, high))
        elif until or high != stored_since:
            await asyncio.to_thread(store.move_mentions, account_id=uid, was=place, to=(high, "", ""))

    # With no cursor yet, this poll and the next ones work down all the
    # mentions X still has. Old ones are read for withdrawals, not answered.
    answers_from = 0.0
    if not stored_since:
        answers_from = await asyncio.to_thread(store.first_read_at, account_id=uid) - _FIRST_READ_ANSWERS_S
    # Mentions nobody has read yet may hold a withdrawal, so nothing is
    # published without a person while some are left.
    unread = going_on or _id_key(low) > _id_key(stored_since)
    if unread and not until:
        # Said before any draft is made: an approval waits for the rest too
        # (consent.reading_hold). Until this poll ends, all of it counts as
        # unread, so one that dies here is read again.
        above = str(int(high) + 1)
        if await asyncio.to_thread(store.move_mentions, account_id=uid, was=place, to=(stored_since, above, above)):
            place = (stored_since, above, above)
    if not ignore_cursor:
        _note_quiet_poll(found_new=bool(tweets) or unread)
    if not tweets:
        if not ignore_cursor:  # an empty Refresh read nothing
            await _save_place()
        # The commonest state, and it was invisible. "Polled, nothing new" and
        # "never polled" are different problems with the same silence.
        logger.debug(
            "[x-mentions] polled — no new mentions since %s",  # routine: plan G1
            since_id or stored_since or "(start)",
        )
        return []

    users = _index_users(includes)
    results: list[dict[str, Any]] = []

    from kazma_core.x_api.context import source_text
    from kazma_core.x_api.governance import REASONS
    from kazma_core.x_api.stance import MODE_AUTO, MODE_DRAFT

    facts_by_id, stopped, asking = await asyncio.to_thread(
        _read_people, store, tweets, account_id=uid, handle=my_handle)
    read = len(tweets)
    if answers_from:
        results = await asyncio.to_thread(
            _leave_unanswered, store, tweets, before=answers_from, users=users, people=facts_by_id,
            but_not=stopped, my_handle=my_handle)
        aside = {row["mention"] for row in results}
        tweets = [t for t in tweets if str(t.get("id") or "") not in aside]

    from kazma_core.x_api.consent import engages
    from kazma_core.x_api.owner_override import active_override

    override = await asyncio.to_thread(active_override) is not None

    # Oldest first, so a partial failure leaves the cursor at the last
    # mention actually processed rather than skipping the rest of the batch.
    for tweet in sorted(tweets, key=lambda t: str(t.get("id") or "")):
        tid = str(tweet.get("id") or "")
        if not tid:
            continue

        text = source_text(tweet)
        facts = facts_by_id[tid]
        author = users.get(str(tweet.get("author_id") or ""))
        summoner = str((author or {}).get("username") or "").lower()

        async def _skip(reason: str, *, persist: bool = True) -> None:
            # Logged AND stored. A skip that only lived in the log made
            # "I mentioned it and nothing happened" unanswerable from
            # Conversations, which is the surface that exists to answer it.
            logger.info("[x-mentions] %s skipped: %s", tid, reason)
            results.append({"mention": tid, "action": "skipped", "reason": reason})
            if not persist:
                return
            kept = REASONS["opt_out"] if tid in asking else reason
            if await asyncio.to_thread(store.seen, tid):
                return
            claimed = await asyncio.to_thread(
                lambda: store.claim(
                    summon_id=tid, parent_id="",
                    target_handle="", summoner=summoner,
                    parent_text="", summon_text=text, recipient=facts,
                )
            )
            if claimed:
                await asyncio.to_thread(store.mark_skipped, tid, kept)

        if summoner and summoner == my_handle:
            await _skip("own tweet", persist=False)
            continue
        if tid in stopped:
            # The mention that asks is kept, so the person who looks at it can
            # tell what was read as a request to stop, and undo a mistake.
            await _skip("recipient opted out", persist=tid in asking)
            continue
        if cfg.trigger and cfg.trigger not in text.lower():
            await _skip("trigger phrase absent")
            continue
        # With the owner's override, a stranger's question under Kazma's own
        # post is a summon too; a comment there is not.
        asks_us = cfg.is_trusted_summoner(summoner) or (override and engages(text, my_handle, reply=True))

        replied_id = _parent_id(tweet)
        quoted_id = _ref_id(tweet, "quoted")
        url_id = "" if quoted_id else _tweet_id_from_post(tweet, text)
        # React to a quote or a pasted status URL, not to our own tweet
        # the mention happens to sit under. Live 2026-09-19: quoting Ali's
        # JSON post in a reply to Kazma was skipped as "own post" and the
        # quoted text was never read.
        source_id = quoted_id or url_id or replied_id
        if await asyncio.to_thread(store.seen, tid):
            await _skip("already handled", persist=False)
            continue

        parent_text = text
        parent_handle = summoner
        target_followers = None
        p_author: dict[str, Any] | None = author if isinstance(author, dict) else None
        included = _index_tweets(includes)
        parent = None
        p_includes = includes
        packed = None
        chain: list[dict[str, Any]] = []

        from kazma_core.x_api.conversation_pack import local_context, search_pack

        conversation_id = str(tweet.get("conversation_id") or "")
        found = await search_pack(
            client, mention=tweet, includes=includes, my_user_id=uid, conversation_id=conversation_id,
        )
        if found is not None:
            parent_text = found.parent_text or text
            parent_handle = found.parent_handle or summoner
            parent_id = found.parent_id or tid
            target_followers = found.followers
            if isinstance(found.author, dict):
                p_author = found.author
            packed = found.context
            source_id = "" if parent_id == tid else parent_id
            if (
                parent_handle == my_handle
                and replied_id
                and not quoted_id
                and not url_id
                and not asks_us
            ):
                await _skip(
                    "reply to our own post — only @mentions summon, "
                    "not thread replies"
                )
                continue
        elif source_id:
            parent = included.get(source_id)
            p_includes = includes
            if parent is None:
                try:
                    parent, p_includes = await client.get_tweet(source_id)
                except XApiError as exc:
                    await _skip(f"parent unreadable: {exc}")
                    continue
            parent_text = source_text(parent or {}) or text
            p_users = _index_users(p_includes)
            p_author = p_users.get(str((parent or {}).get("author_id") or ""))
            parent_handle = str((p_author or {}).get("username") or summoner).lower()
            own_thread = (
                parent_handle == my_handle
                and source_id == replied_id
                and not quoted_id
                and not url_id
            )
            if isinstance(parent, dict):
                chain.append(dict(parent))
            if own_thread:
                # Live 2026-09-19: @KazmaAI How would you assess it vs Whisper
                # sat under our last reply and was skipped. Trusted follow-ups
                # (and #Open strangers) must keep talking; walk up to the
                # original post so the draft is not about our own tweet.
                parent, p_includes = await _walk_off_ours(
                    client, parent or {}, p_includes, uid, seen=chain,
                )
                parent_text = source_text(parent or {}) or text
                p_users = _index_users(p_includes)
                p_author = p_users.get(str((parent or {}).get("author_id") or ""))
                parent_handle = str(
                    (p_author or {}).get("username") or summoner
                ).lower()
                source_id = str((parent or {}).get("id") or source_id)
                still_ours = parent_handle == my_handle
                if still_ours and not asks_us:
                    await _skip(
                        "reply to our own post — only @mentions summon, "
                        "not thread replies"
                    )
                    continue
            target_followers = _followers(p_author)
            parent_id = source_id
        else:
            parent_id = tid

        conversation_id = str(tweet.get("conversation_id") or "")
        from kazma_core.x_api.thread_policy import thread_authority

        opened, closed, trusted_parent = await thread_authority(
            cfg, store, conversation_id=conversation_id, parent_text=parent_text,
            parent_handle=parent_handle, summon_text=text, summoner=summoner,
            parent_authorized=bool(p_author) and parent_handle == my_handle,
        )
        if not cfg.is_summoner(
            summoner,
            parent_text=parent_text,
            summon_text=text,
            conversation_closed=closed,
            conversation_open=opened,
            parent_trusted=trusted_parent,
        ):
            await _skip(
                f"@{summoner} not a trusted summoner (thread closed or no open marker)"
            )
            continue

        from kazma_core.x_api.context import ContextSnapshot

        if packed is not None:
            context = packed
        else:
            source_post = parent if source_id else tweet
            source_includes = _index_tweets(p_includes) if source_id else included
            context = ContextSnapshot.from_x(source_post or {}, parent_handle if p_author else "", source_includes)
            chain.append(dict(tweet))
            context = local_context(
                context, posts=chain, includes=p_includes if source_id else includes,
                my_user_id=uid, conversation_id=conversation_id, target_id=str(parent_id),
            )
        result = await handle_summon(
            summon_id=tid,
            parent_id=parent_id,
            parent_text=parent_text,
            parent_handle=parent_handle,
            summoner=summoner,
            target_followers=target_followers,
            cfg=cfg,
            # The mention carries the emoji that dials the tone.
            summon_text=text,
            conversation_id=conversation_id,
            parent_authorized=trusted_parent,
            recipient_facts=facts,
            context=context,
            force_mode=MODE_DRAFT if unread and cfg.mode == MODE_AUTO else "",
        )
        row = result.to_dict()
        row["mention"] = tid
        results.append(row)
        if unread:
            await asyncio.to_thread(store.still_reading, account_id=uid)

        if result.action == "awaiting_approval":
            _notify_draft(result, parent_handle=parent_handle, summoner=summoner)

    await _save_place()

    acted = [r for r in results if r.get("action") not in ("skipped", None)]
    logger.info(
        "[x-mentions] cycle done: %d mention(s), %d acted on, %d skipped, "
        "read up to %s",
        read, len(acted), len(results) - len(acted), high,
    )
    return results


async def read_the_rest(cfg: Any = None) -> bool:
    """Read the mentions earlier polls left unread, one poll after another
    (X keeps 800). Whether all of them are read now. A person asks for this
    when polling stopped half way (``POST /api/x/reply/read-rest``)."""
    from kazma_core.x_api.config import get_x_config
    from kazma_core.x_api.reply_store import get_reply_store

    store = await asyncio.to_thread(get_reply_store)
    account = (await asyncio.to_thread(get_x_config)).account_id
    for _ in range(_REST_POLLS):
        if not account or await asyncio.to_thread(store.unread_for, account_id=account) is None:
            return bool(account)
        await poll_once(cfg=cfg)
    return await asyncio.to_thread(store.unread_for, account_id=account) is None


def _notify_draft(result: Any, *, parent_handle: str, summoner: str) -> None:
    """The held-record transaction already enqueued the full revision notice.

    The scheduled background cadence drains notices even with reply polling off.
    """
    logger.debug("[x-mentions] durable review notice queued for %s", result.summon_id)
