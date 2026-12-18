"""Cloudflare Access's signed pass, checked by Kazma itself.

An install behind Cloudflare Access gets a signed token with every request
that passed Cloudflare's own sign-in: the header :data:`HEADER`, a JWT that
names the person's email. This module says whether such a token is real, and
whose it is. **It signs nobody in**: ``kazma_ui.member_gate`` compares it with
the account a session already names, and an invitation with the address it was
made for. The admin's sign-in never asks it.

The switch is one install setting (:data:`SETTINGS_KEY`, off by default): the
team's address and the application's audience tag, saved from People by a
signed-in admin only. A key under ``security.`` is refused to the agent's
tools, to every generic settings save and to a settings restore
(``settings_scope.install_writer_refusal``, ``settings_restore``). Off, no
header is read and no key is asked for.

What a pass must be (:func:`passed_as`), each from the saved setting and
never from the token:

* the one header, once; the plain email header Cloudflare also sends, and its
  cookie, are read nowhere -- any program on this machine can write them;
* RS256, and nothing else: no ``none``, no HMAC keyed with the public key;
* signed by a key of the team's own set (:data:`CERTS_PATH` at the team's
  address), fetched like the OpenID module's keys (``pinned_request``: https,
  a checked public address, no redirect);
* issued by exactly the team's address, for exactly this application (its
  audience tag), and neither run out nor not yet valid, give or take
  :data:`LEEWAY_S`;
* a person's: it names an email. A service token's pass names none.

The keys are kept in memory, read at the start (:func:`warm`) and by a thread
of their own, never by a request. They are read again every
:data:`KEYS_FRESH_S`, and at once for a key id not among them -- Cloudflare
changes them -- but never more than once in :data:`REFETCH_MIN_S`, whatever
arrives. Only a member's own request may wait for a read, for a moment and a
few at a time (:func:`_key_of`). With the team
out of reach, kept keys go on for :data:`KEYS_KEPT_S`; after that, or with
none, :class:`KeysUnavailable`: a member is refused, and the admin is told
once (``spaces.access_keys_unreadable``) and once when they can be read again.

Blocking: call it off the event loop.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = ["HEADER", "SETTINGS_KEY", "AccessConfig", "BadAccessSetting", "KeysUnavailable", "Pass", "PassRefused",
           "Report", "checked_setting", "config", "passed_as", "read_keys_now", "drain", "report", "save", "state", "warm"]

logger = logging.getLogger(__name__)

#: The one header a pass is read from.
HEADER = "Cf-Access-Jwt-Assertion"
#: ``{"on": bool, "team": "<name>.cloudflareaccess.com", "audience": "<tag>"}``.
SETTINGS_KEY = "security.cloudflare_access"
#: Every team's address ends so.
TEAM_SUFFIX = ".cloudflareaccess.com"
#: Where a team publishes its keys.
CERTS_PATH = "/cdn-cgi/access/certs"
#: How far this machine's clock may be from Cloudflare's.
LEEWAY_S = 60
#: How old the kept keys may be before they are read again.
KEYS_FRESH_S = 6 * 3600.0
#: How long kept keys go on while the team cannot be reached.
KEYS_KEPT_S = 24 * 3600.0
#: The least time between two reads of the keys.
REFETCH_MIN_S = 60.0
#: How long one read may take.
_FETCH_TIMEOUT_S = 8.0
#: How long a member's request waits for a read in progress, and how many may
#: wait at once: the rest are refused at once, to try again.
_WAIT_S = 3.0
_MAX_WAITING = 4
_MAX_KEYS_BYTES = 128 * 1024
#: A pass is about a kilobyte; more is no pass.
_MAX_PASS_CHARS = 8192
#: An RSA key shorter than this is not Cloudflare's.
_MIN_KEY_BITS = 2048


class BadAccessSetting(ValueError):
    """A team address or an audience tag Kazma does not take. ``code`` is
    stable for the page."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class PassRefused(Exception):
    """No pass, or one that is not a person's for this application. ``code``:
    ``pass_missing`` or ``pass_invalid``; why is logged, never answered."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class KeysUnavailable(RuntimeError):
    """The team's keys cannot be read, so no pass can be checked."""


@dataclass(frozen=True)
class AccessConfig:
    """The team's address and the application's audience tag."""

    team: str
    audience: str

    @property
    def issuer(self) -> str:
        return f"https://{self.team}"


@dataclass(frozen=True)
class Pass:
    """A checked pass: whose it is, and until when (a wall-clock time)."""

    email: str
    until: float


# ── The setting ─────────────────────────────────────────────────────────


def _checked_team(raw: object) -> str:
    """A team's address: ``name``, ``name.cloudflareaccess.com`` or that as
    an https address. One label before the suffix, so no other host's keys
    are ever asked for."""
    typed = str(raw or "").strip()
    text = typed.lower().removeprefix("https://").rstrip("/")
    name = text.removesuffix(TEAM_SUFFIX)
    if not (typed.isascii() and 0 < len(name) <= 63 and all(ch.isalnum() or ch == "-" for ch in name)
            and not name.startswith("-") and not name.endswith("-")):
        raise BadAccessSetting("bad_team")
    return name + TEAM_SUFFIX


def _checked_audience(raw: object) -> str:
    text = str(raw or "").strip().lower()
    if len(text) != 64 or not all(ch in "0123456789abcdef" for ch in text):
        raise BadAccessSetting("bad_audience")
    return text


def checked_setting(raw: Mapping[str, Any]) -> AccessConfig:
    """*raw* as the setting keeps it. Raises :class:`BadAccessSetting`."""
    return AccessConfig(_checked_team(raw.get("team")), _checked_audience(raw.get("audience")))


def _store() -> Any:
    from kazma_core.config_store import get_config_store

    return get_config_store()


def _saved() -> dict[str, Any]:
    held = _store().get(SETTINGS_KEY, None)
    return dict(held) if isinstance(held, dict) else {}


def config() -> AccessConfig | None:
    """The setting while it is on, else None. One that is on and cannot be
    used (edited outside Kazma) is :class:`KeysUnavailable`, never off. A
    settings store that cannot answer raises as it does."""
    held = _saved()
    if held.get("on") is not True:
        return None
    try:
        return checked_setting(held)
    except BadAccessSetting:
        logger.warning("[access] the saved team address or audience tag is not usable")
        raise KeysUnavailable("the saved Cloudflare Access setting is not usable") from None


def save(on: bool, team: object, audience: object) -> None:
    """Keep the setting. Turned on, both are needed and checked
    (:class:`BadAccessSetting`); turned off, which nothing refuses, what is
    usable of them is kept for the next time. The caller is a signed-in admin
    (``sign_in_api``)."""
    try:
        kept = checked_setting({"team": team, "audience": audience})
        value = {"on": bool(on), "team": kept.team, "audience": kept.audience}
    except BadAccessSetting:
        if on:
            raise
        value = {"on": False, "team": "", "audience": ""}
    _store().set(SETTINGS_KEY, value, category="auth")  # raises when it is not kept
    _forget_keys(but=value["team"] if on else "")
    logger.warning("[access] the check of Cloudflare's pass was turned %s", "on" if on else "off")


# ── The team's keys ─────────────────────────────────────────────────────


@dataclass
class _Held:
    """What this process knows of one team's keys. Times are monotonic, but
    for ``read_wall``, which is shown."""

    keys: dict[str, Any] = field(default_factory=dict)
    read_at: float | None = None
    read_wall: float = 0.0
    tried_at: float | None = None
    problem: str = ""
    told: bool = False
    #: A request, or the start of an install that checks passes, needed them
    #: (not only an admin or ``kazma doctor`` asking whether they can be read).
    needed: bool = False
    reading: threading.Event | None = None


_lock = threading.Lock()
_held: dict[str, _Held] = {}
_waiting = threading.BoundedSemaphore(_MAX_WAITING)
#: Every read still running, kept apart from what is known of its team: a
#: team forgotten while it is read (:func:`_forget_keys`) still has its read
#: waited for (:func:`drain`).
_reads: set[threading.Thread] = set()


def _forget_keys(*, but: str = "") -> None:
    """Drop what is known of every team's keys but *but*'s."""
    with _lock:
        for team in [one for one in _held if one != but]:
            del _held[team]


def _parsed_keys(document: Any) -> dict[str, Any]:
    """The RSA public keys of a key set, by id. Raises ``ValueError`` for
    what is no key set or holds no usable key."""
    import jwt

    listed = document.get("keys") if isinstance(document, dict) else None
    if not isinstance(listed, list):
        raise ValueError("not a key set")
    keys: dict[str, Any] = {}
    for entry in listed[:20]:
        if not isinstance(entry, dict) or entry.get("kty") != "RSA" or entry.get("alg", "RS256") != "RS256":
            continue
        kid = entry.get("kid")
        if not isinstance(kid, str) or not kid:
            continue
        try:
            key = jwt.PyJWK.from_dict(entry, algorithm="RS256").key
        except (jwt.exceptions.PyJWTError, ValueError, TypeError):
            continue
        # A private key has no business here, and a short one is not theirs.
        if hasattr(key, "private_numbers") or getattr(key, "key_size", 0) < _MIN_KEY_BITS:
            continue
        keys[kid] = key
    if not keys:
        raise ValueError("a key set with no usable key")
    return keys


def _fetch(cfg: AccessConfig) -> dict[str, Any]:
    """Read the team's keys now. Raises what the request or the document
    does."""
    from kazma_core.eventloop import run_coroutine_sync
    from kazma_core.security.pinned_request import pinned_request

    answer = run_coroutine_sync(
        pinned_request("GET", cfg.issuer + CERTS_PATH, timeout=_FETCH_TIMEOUT_S, max_bytes=_MAX_KEYS_BYTES),
        name="kazma-access-keys")
    if answer.status_code != 200:
        raise ValueError(f"HTTP {answer.status_code}")
    return _parsed_keys(answer.json())


def _read(cfg: AccessConfig) -> None:
    """One read of the keys, on its own thread (:func:`_begin_read`). With
    none kept, a read that failed is told to the admin, once."""
    import httpx

    from kazma_core.web_acquire.result import AcquisitionError

    keys: dict[str, Any] = {}
    problem = ""
    try:
        keys = _fetch(cfg)
    except (httpx.HTTPError, AcquisitionError, OSError, ValueError, RuntimeError) as exc:
        from kazma_core.observability.send_retry import failure_kind

        problem = failure_kind(exc)
        logger.warning("[access] Cloudflare's keys could not be read: %s", problem)
    finally:
        with _lock:
            held = _held.setdefault(cfg.team, _Held())
            if keys:
                held.keys, held.read_at, held.read_wall = keys, time.monotonic(), time.time()
            held.problem = "" if keys else (problem or "stopped")
            recovered = bool(keys) and held.told
            lost = held.needed and not held.told and not _usable(held, time.monotonic())
            held.told = (held.told or lost) and not recovered
        if recovered:
            _say("spaces.access_keys_readable", "Cloudflare's keys can be read again",
                 "Members can use Kazma again.", severity="info")
        if lost:
            _say("spaces.access_keys_unreadable", "Cloudflare's keys cannot be read",
                 "Kazma checks Cloudflare's pass on every member's request and cannot read the keys it is checked "
                 "with, so members are refused. You sign in as always. Settings, People shows the check.",
                 severity="error")
        with _lock:
            held = _held.setdefault(cfg.team, _Held())
            waiting, held.reading = held.reading, None
            _reads.discard(threading.current_thread())
        if waiting is not None:
            waiting.set()


def _say(key: str, title: str, detail: str, *, severity: str) -> None:
    from kazma_core.observability.ops_alerts import alert  # never raises

    alert(key, title, detail, severity=severity)


def _usable(held: _Held, now: float) -> bool:
    return bool(held.keys) and held.read_at is not None and now - held.read_at < KEYS_KEPT_S


def _begin_read(cfg: AccessConfig, held: _Held) -> None:
    """Start reading *cfg*'s keys on a thread of its own, the one read at a
    time. :data:`_lock` is held."""
    held.tried_at = time.monotonic()
    held.reading = threading.Event()
    thread = threading.Thread(target=_read, args=(cfg,), name="kazma-access-keys", daemon=True)
    _reads.add(thread)
    try:
        thread.start()
    except RuntimeError:  # no thread to be had: as a read that failed
        _reads.discard(thread)
        logger.warning("[access] Cloudflare's keys could not be read: no thread", exc_info=True)
        held.problem, held.reading = "no thread", None


def _kept_key(cfg: AccessConfig, kid: str) -> tuple[Any, threading.Event | None, bool]:
    """``(the kept key of *kid*, the read in progress, whether any key is
    kept)``. A read is started when one is due: for a key id not among them,
    or for keys grown old, at most once in :data:`REFETCH_MIN_S`."""
    now = time.monotonic()
    with _lock:
        held = _held.setdefault(cfg.team, _Held())
        held.needed = True
        usable = _usable(held, now)
        key = held.keys.get(kid) if usable else None
        fresh = held.read_at is not None and now - held.read_at < KEYS_FRESH_S
        due = held.tried_at is None or now - held.tried_at >= REFETCH_MIN_S
        if held.reading is None and due and (key is None or not fresh):
            _begin_read(cfg, held)
        return key, held.reading, usable


def _key_of(cfg: AccessConfig, kid: str, *, wait: bool) -> Any:
    """The team's key *kid*. Raises :class:`KeysUnavailable` with nothing to
    check with yet, :class:`PassRefused` for an id the team has no key of.

    No request reads the keys itself. With *wait*, one that has no key yet
    waits for the read in progress, at most :data:`_WAIT_S` and at most
    :data:`_MAX_WAITING` of them at a time; every other is answered at once,
    so a slow Cloudflare, or a flood of made-up ids, holds no worker the rest
    of Kazma needs."""
    key, reading, usable = _kept_key(cfg, kid)
    if key is None and reading is not None and wait and _waiting.acquire(blocking=False):
        try:
            reading.wait(_WAIT_S)
        finally:
            _waiting.release()
        key, reading, usable = _kept_key(cfg, kid)
    if key is not None:
        return key
    if usable and reading is None:
        raise PassRefused("pass_invalid")
    raise KeysUnavailable("Cloudflare's keys are not read")


def drain(timeout: float = _FETCH_TIMEOUT_S + 2.0) -> bool:
    """Wait for every read in progress to end: True when none is left. For a
    stop, and for tests whose stand-in of Cloudflare goes away after them."""
    with _lock:
        threads = list(_reads)
    end = time.monotonic() + timeout
    for thread in threads:
        thread.join(max(0.0, end - time.monotonic()))
    return not any(thread.is_alive() for thread in threads)


def warm() -> None:
    """Start reading the keys when the check is on, so the first member after
    a start finds them. Returns at once. Blocking (settings)."""
    cfg = config()
    if cfg is not None:
        _kept_key(cfg, "")


# ── The pass ────────────────────────────────────────────────────────────


def _token_in(headers: Any) -> str:
    """The pass *headers* carry. Two of them are none: which one another
    reader took is not known."""
    getlist = getattr(headers, "getlist", None)
    found = getlist(HEADER) if callable(getlist) else [v for k, v in headers.items() if k.lower() == HEADER.lower()]
    if not found or not str(found[0]).strip():
        raise PassRefused("pass_missing")
    if len(found) > 1:
        raise PassRefused("pass_invalid")
    return str(found[0]).strip()


def passed_as(headers: Any, cfg: AccessConfig, *, wait: bool = False) -> Pass:
    """Whose pass *headers* carry, checked. Raises :class:`PassRefused`, or
    :class:`KeysUnavailable` when nothing can be checked. *wait*: for keys
    being read now (:func:`_key_of`); a member's own request only."""
    import jwt

    from kazma_core.spaces.emails import EmailRefused, checked_email

    token = _token_in(headers)
    try:
        if len(token) > _MAX_PASS_CHARS:
            raise PassRefused("pass_invalid")
        unchecked = jwt.get_unverified_header(token)
        kid = unchecked.get("kid")
        # Only what it is checked with is read before the signature is.
        if unchecked.get("alg") != "RS256" or not isinstance(kid, str) or not 0 < len(kid) <= 200:
            raise PassRefused("pass_invalid")
        claims = jwt.decode(
            token, _key_of(cfg, kid, wait=wait), algorithms=["RS256"], audience=cfg.audience, issuer=cfg.issuer,
            leeway=LEEWAY_S, options={"require": ["exp", "iat", "iss", "aud"]})
        if claims.get("type") not in (None, "app") or claims.get("common_name"):
            # A program's (a service token names itself, and no email).
            raise PassRefused("pass_invalid")
        return Pass(email=checked_email(claims.get("email")), until=float(claims["exp"]) + LEEWAY_S)
    except PassRefused:
        logger.info("[access] a pass was refused")
        raise
    except (jwt.exceptions.PyJWTError, EmailRefused, ValueError, TypeError) as exc:
        # The class says which check it failed; the token is in no log.
        logger.info("[access] a pass was refused: %s", type(exc).__name__)
        raise PassRefused("pass_invalid") from None


# ── What the pages and kazma doctor say ─────────────────────────────────


def read_keys_now(cfg: AccessConfig) -> str:
    """Read the team's keys now, whatever was kept, and wait for it: "" when
    they were, else why not in a few fixed words. For what asks whether they
    *can* be read: the admin's press of "Check the pass", ``kazma doctor``
    and the security report."""
    with _lock:
        held = _held.setdefault(cfg.team, _Held())
        if held.reading is None:
            _begin_read(cfg, held)
        reading = held.reading
    if reading is not None and not reading.wait(_FETCH_TIMEOUT_S + 2.0):
        return "timeout"
    with _lock:
        return _held.setdefault(cfg.team, _Held()).problem


def state() -> dict[str, Any]:
    """The setting and what this process knows of the keys, asking nobody:
    ``on``, ``team``, ``audience``, when the keys were last read
    (``keys_read_at``, 0: never by this process) and why they could not be
    (``problem``). No key and no pass."""
    saved = _saved()
    team = str(saved.get("team") or "")
    with _lock:
        held = _held.get(team)
        read_wall, problem = (held.read_wall, held.problem) if held is not None else (0.0, "")
    return {"on": saved.get("on") is True, "team": team, "audience": str(saved.get("audience") or ""),
            "keys_read_at": read_wall, "problem": problem}


@dataclass(frozen=True)
class Report:
    """What the security report and ``kazma doctor`` say of the check."""

    on: bool
    good: bool
    says: str
    fix: str = ""


def report() -> Report:
    """Whether the check is on and, when it is, whether the keys can be read
    now, from here. Raises what an unreadable settings store does."""
    if _saved().get("on") is not True:
        return Report(False, True, "Kazma does not check Cloudflare's signed pass (off; Settings, People)")
    try:
        cfg = config()
    except KeysUnavailable:
        cfg = None
    if cfg is None:
        return Report(True, False, "the check of Cloudflare's signed pass is on, and its saved team address or "
                                   "audience tag is not usable: members are refused",
                      "Turn it off and on again in Settings, People, with the right values")
    problem = read_keys_now(cfg)
    if problem:
        return Report(True, False, f"the check of Cloudflare's signed pass is on, and the keys of {cfg.team} cannot "
                                   f"be read ({problem}): members are refused once the kept keys run out",
                      "Check this machine's connection and the team address in Settings, People. You sign in as "
                      "always.")
    return Report(True, True, f"Kazma checks Cloudflare's signed pass on every member's request; the keys of "
                              f"{cfg.team} can be read")
