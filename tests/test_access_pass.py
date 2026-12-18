"""Cloudflare Access's signed pass, checked by Kazma: what a pass must be,
and whom it lets through. No test asks Cloudflare: the team's keys come from
a stand-in of the pinned request, with a key made here.

* **The pass**: the one header, RS256 with a key of the team's set, the
  team's issuer, this application's audience, in time, and a person's.
* **The keys**: fetched pinned, kept, fetched again for an unknown id at most
  once a minute; with none, members are refused and the admin is told once.
  A slow read holds a few members for a moment, and nobody else at all.
* **The door**: a member's session answers only with a pass that names their
  account's email, on pages, routes and sockets, and what is open ends with
  the pass. It signs nobody in, at the sign-in or at the join; it opens the
  invitation it names when the link's token was lost on the way.
* **Who is never asked**: the admin, with no pass at all; the webhooks and
  the health path, which prove themselves otherwise; an install with the
  check off, where nothing is read.

Negative controls: each bad pass beside the good one it differs from by one
thing; the comparison taken out; the check off.
"""

from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
from types import SimpleNamespace
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from kazma_core.config_store import get_config_store
from kazma_core.security import cloudflare_access as access
from kazma_core.security import pinned_request, second_factor
from kazma_core.spaces import identity, invitations, people, scope
from kazma_core.spaces.scope import OWNER_ACCOUNT_ID
from kazma_ui import member_gate
from kazma_ui.routes_direct import auth as login_routes
from starlette.datastructures import Headers

from tests._secured_app import SECRET, secured_app

pytestmark = pytest.mark.real_sign_in

OWNER = {"X-Kazma-Secret": SECRET}
PASSWORD = "a-long-enough-password"
TEAM = "kazma-test.cloudflareaccess.com"
AUDIENCE = "ab" * 32
SARA, OMAR = "sara@example.com", "omar@example.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwk(key: Any, kid: str) -> dict[str, Any]:
    made = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    return {**made, "kid": kid, "alg": "RS256", "use": "sig"}


class Team:
    """The team's key set, standing in for Cloudflare's answer."""

    def __init__(self) -> None:
        self.keys: Any = [_jwk(KEY, "k1")]
        self.asked: list[str] = []
        self.fails: BaseException | None = None
        self.status = 200
        self.takes = 0.0
        #: A read held until the test sets it: it ends when the test says,
        #: whatever a loaded runner does to the clock.
        self.hold: threading.Event | None = None

    async def __call__(self, method: str, url: str, **_kw: Any) -> httpx.Response:
        self.asked.append(f"{method} {url}")
        if self.takes:
            await asyncio.sleep(self.takes)
        if self.hold is not None:
            await asyncio.to_thread(self.hold.wait, 30)
        if self.fails is not None:
            raise self.fails
        return httpx.Response(self.status, json={"keys": self.keys})


def _pass(email: Any = SARA, *, key: Any = KEY, kid: str = "k1", alg: str = "RS256", **claims: Any) -> str:
    now = int(time.time())
    body = {"aud": [AUDIENCE], "email": email, "exp": now + 3600, "iat": now, "nbf": now,
            "iss": f"https://{TEAM}", "type": "app", "sub": "u1", "country": "KW", **claims}
    return jwt.encode({k: v for k, v in body.items() if v is not None}, key, algorithm=alg, headers={"kid": kid})


def _through(token: str) -> dict[str, str]:
    return {access.HEADER: token}


@pytest.fixture
def told(monkeypatch):
    from kazma_core.observability import ops_alerts

    seen: list[str] = []
    monkeypatch.setattr(ops_alerts, "alert", lambda key, title, detail="", **kw: seen.append(key))
    return seen


@pytest.fixture
def team(monkeypatch):
    access._forget_keys()
    member_gate._NOTED.clear()
    made = Team()
    monkeypatch.setattr(pinned_request, "pinned_request", made)
    yield made
    made.takes = 0.0
    if made.hold is not None:
        made.hold.set()
    _read_over()  # no read outlives its stand-in
    access._forget_keys()
    get_config_store().delete(access.SETTINGS_KEY)


def _until(done: Any, seconds: float = 10.0) -> None:
    end = time.perf_counter() + seconds
    while not done():
        assert time.perf_counter() < end, "it never came"
        time.sleep(0.01)


CFG = access.AccessConfig(TEAM, AUDIENCE)


def _passed(headers: Headers) -> access.Pass:
    """As a member's own request asks: with a moment's wait for the keys."""
    return access.passed_as(headers, CFG, wait=True)


def _read_over() -> None:
    assert access.drain(10.0), "a read of the keys never ended"


# ── The pass ──────────────────────────────────────────────────────────────


def test_a_right_pass_says_whose_it_is(team) -> None:
    passed = _passed(Headers(_through(_pass("Sara@Example.com"))))
    assert passed.email == SARA and 3500 < passed.until - time.time() < 3700
    assert team.asked == [f"GET https://{TEAM}/cdn-cgi/access/certs"], "the team's own address, once"


def _hmac_with_the_public_key() -> str:
    """The classic confusion: HS256 keyed with the published key. PyJWT will
    not make one, so it is made by hand."""
    import hashlib
    import hmac

    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    published = KEY.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    body = jwt.decode(_pass(), options={"verify_signature": False})
    signed = ".".join(b64(json.dumps(part).encode()) for part in ({"alg": "HS256", "typ": "JWT", "kid": "k1"}, body))
    return f"{signed}.{b64(hmac.new(published, signed.encode(), hashlib.sha256).digest())}"


def _tampered() -> str:
    """Omar's claims under the signature of Sara's pass."""
    head, _body, sign = _pass(SARA).split(".")
    return f"{head}.{_pass(OMAR).split('.')[1]}.{sign}"


BAD = {
    "forged: another key under the team's key id": lambda: _pass(key=OTHER_KEY),
    "forged: a key id the team has not": lambda: _pass(key=OTHER_KEY, kid="k9"),
    "tampered": _tampered,
    "run out": lambda: _pass(exp=int(time.time()) - 120),
    "not yet valid": lambda: _pass(nbf=int(time.time()) + 300),
    "another application's": lambda: _pass(aud=["cd" * 32]),
    "no audience": lambda: _pass(aud=None),
    "another team's": lambda: _pass(iss="https://other.cloudflareaccess.com"),
    "another issuer that ends alike": lambda: _pass(iss=f"https://evil-{TEAM}"),
    "no issuer": lambda: _pass(iss=None),
    "no end": lambda: _pass(exp=None),
    "signed with HS256 and the public key": _hmac_with_the_public_key,
    "signed with HS256 and a secret": lambda: _pass(key="s" * 32, alg="HS256"),
    "not signed": lambda: _pass(key=None, alg="none"),
    "another algorithm of the right key": lambda: _pass(alg="RS512"),
    "a service token's": lambda: _pass(email=None, common_name="0123.access", sub=""),
    "a service token's that also names an email": lambda: _pass(common_name="0123.access"),
    "a team session's": lambda: _pass(type="org"),
    "no email": lambda: _pass(email=None),
    "an email that is no address": lambda: _pass(email="sara"),
    "two emails": lambda: _pass(email=[SARA, OMAR]),
    "no token at all": lambda: "not-a-token",
    "too long": lambda: _pass(pad="x" * 9000),
}


@pytest.mark.parametrize("what", BAD)
def test_a_bad_pass_is_no_pass(team, what: str) -> None:
    with pytest.raises(access.PassRefused) as refused:
        _passed(Headers(_through(BAD[what]())))
    assert refused.value.code == "pass_invalid"
    assert _passed(Headers(_through(_pass()))).email == SARA, "the control: the same pass, right"


def test_a_clock_a_little_off_is_allowed_for(team) -> None:
    for claims in ({"exp": int(time.time()) - 30}, {"nbf": int(time.time()) + 30, "iat": int(time.time()) + 30}):
        assert _passed(Headers(_through(_pass(**claims)))).email == SARA


@pytest.mark.parametrize("headers", [
    {}, {"Cf-Access-Authenticated-User-Email": SARA}, {"Cookie": f"CF_Authorization={_pass()}"},
    {access.HEADER: ""}, {"Cf-Access-Token": _pass()}, {"Authorization": f"Bearer {_pass()}"}],
    ids=["none", "the plain email header", "the cookie", "empty", "another header", "a bearer token"])
def test_only_the_signed_header_is_read(team, headers: dict[str, str]) -> None:
    with pytest.raises(access.PassRefused) as refused:
        _passed(Headers(headers))
    assert refused.value.code == "pass_missing" and not team.asked


def test_two_passes_are_none(team) -> None:
    raw = [(access.HEADER.lower().encode(), _pass(who).encode()) for who in (SARA, OMAR)]
    with pytest.raises(access.PassRefused):
        _passed(Headers(raw=raw))


# ── The setting ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(("typed", "kept"), [
    ("kazma-test", TEAM), (TEAM.upper(), TEAM), (f"https://{TEAM}/", TEAM)])
def test_the_teams_address_is_kept_one_way(typed: str, kept: str) -> None:
    made = access.checked_setting({"team": typed, "audience": f" {AUDIENCE.upper()} "})
    assert made == access.AccessConfig(kept, AUDIENCE)


@pytest.mark.parametrize("typed", [
    "", "evil.example.com", "a.b.cloudflareaccess.com", "http://x.cloudflareaccess.com", "x.cloudflareaccess.com/y",
    "x@y.cloudflareaccess.com", "-x", "127.0.0.1", "x.cloudflareaccess.com.evil.example"])
def test_no_other_hosts_keys_are_ever_asked_for(typed: str) -> None:
    with pytest.raises(access.BadAccessSetting) as refused:
        access.checked_setting({"team": typed, "audience": AUDIENCE})
    assert refused.value.code == "bad_team"


def test_the_agents_tools_and_generic_writers_cannot_change_it() -> None:
    from kazma_core.safety.protected_config import is_protected_config_key
    from kazma_core.settings_restore import CREDENTIAL, classify
    from kazma_core.settings_scope import INSTALL, _scope_of_key, install_writer_refusal

    key = access.SETTINGS_KEY
    assert is_protected_config_key(key), "config_save may write it"
    assert install_writer_refusal(key) and classify(key) == CREDENTIAL and _scope_of_key(key) == INSTALL
    assert not is_protected_config_key("ui.title"), "the control: a plain setting"


def test_one_that_is_on_and_unusable_is_never_off(team, monkeypatch) -> None:
    monkeypatch.setattr(scope, "_enforced", True)
    get_config_store().set(access.SETTINGS_KEY, {"on": True, "team": "evil.example.com", "audience": AUDIENCE})
    assert member_gate.asked(Headers(_through(_pass()))).code == "pass_unavailable"
    assert not team.asked
    access.save(False, "evil.example.com", AUDIENCE)
    assert member_gate.asked(Headers({})).on is False, "nothing refuses turning it off"


# ── The keys ──────────────────────────────────────────────────────────────


def _clock(monkeypatch) -> dict[str, float]:
    real, moved = time.monotonic, {"by": 0.0}
    stand_in = SimpleNamespace(monotonic=lambda: real() + moved["by"], time=time.time)
    monkeypatch.setattr(access, "time", stand_in)
    return moved


def test_the_keys_are_kept_and_an_unknown_id_asks_again_once_a_minute(team, monkeypatch) -> None:
    moved = _clock(monkeypatch)
    for _ in range(5):
        _passed(Headers(_through(_pass())))
    assert len(team.asked) == 1, "the keys are asked for with every request"
    # Cloudflare changes its key: the new id is found once a read is due.
    team.keys = [_jwk(OTHER_KEY, "k2"), _jwk(KEY, "k1")]
    fresh = _through(_pass(key=OTHER_KEY, kid="k2"))
    for _ in range(5):
        with pytest.raises(access.PassRefused):
            _passed(Headers(fresh))
    assert len(team.asked) == 1, "made-up key ids ask Cloudflare as often as they like"
    moved["by"] = access.REFETCH_MIN_S + 1
    assert _passed(Headers(fresh)).email == SARA
    assert _passed(Headers(_through(_pass()))).email == SARA, "the old one goes on while it is listed"
    assert len(team.asked) == 2
    # One that is taken off the list stops at the next read.
    team.keys = [_jwk(OTHER_KEY, "k2")]
    moved["by"] += access.KEYS_FRESH_S
    _passed(Headers(_through(_pass())))  # starts the read that is due
    _read_over()
    with pytest.raises(access.PassRefused):
        _passed(Headers(_through(_pass())))


def test_kept_keys_outlast_a_short_outage_and_not_a_long_one(team, told, monkeypatch) -> None:
    moved = _clock(monkeypatch)
    right = Headers(_through(_pass(exp=int(time.time()) + 9 * 86400)))
    _passed(right)
    team.fails = httpx.ConnectError("no route")
    moved["by"] = access.KEYS_FRESH_S + 1
    assert _passed(right).email == SARA
    _read_over()
    assert not told, "told while members are answered"
    moved["by"] = access.KEYS_KEPT_S + 1
    for _ in range(3):
        with pytest.raises(access.KeysUnavailable):
            _passed(right)
        moved["by"] += access.REFETCH_MIN_S + 1
    assert told == ["spaces.access_keys_unreadable"], "the admin is told once"
    team.fails = None
    assert _passed(right).email == SARA
    assert told == ["spaces.access_keys_unreadable", "spaces.access_keys_readable"]


def test_many_requests_at_once_read_the_keys_once(team) -> None:
    from concurrent.futures import ThreadPoolExecutor

    token = Headers(_through(_pass()))
    with ThreadPoolExecutor(4) as pool:
        seen = list(pool.map(lambda _n: _passed(token).email, range(12)))
    assert seen == [SARA] * 12 and len(team.asked) == 1


@pytest.mark.parametrize("answer", ["redirect", "not a key set", "no key", "a short key", "a private key", "an EC key"])
def test_an_answer_that_is_no_key_set_gives_no_key(team, told, answer: str) -> None:
    short = rsa.generate_private_key(public_exponent=65537, key_size=1024)
    private = {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY)), "kid": "k1", "alg": "RS256"}
    if answer == "redirect":
        team.status = 302
    team.keys = {"not a key set": "x", "no key": [], "a short key": [_jwk(short, "k1")], "a private key": [private],
                 "an EC key": [{"kty": "EC", "kid": "k1", "crv": "P-256", "x": "AA", "y": "AA"}]}.get(answer, team.keys)
    with pytest.raises(access.KeysUnavailable):
        _passed(Headers(_through(_pass())))
    assert told == ["spaces.access_keys_unreadable"]


# ── The door, through the real app ────────────────────────────────────────


@pytest.fixture
def app(monkeypatch, team):
    from kazma_ui import rate_limit

    rate_limit.clear()
    built = secured_app(monkeypatch)
    monkeypatch.setattr(scope, "_enforced", True)
    people.create_person("sara", PASSWORD, by=OWNER_ACCOUNT_ID, email=SARA)
    people.create_person("omar", PASSWORD, by=OWNER_ACCOUNT_ID, email=OMAR)
    people.create_person("dana", PASSWORD, by=OWNER_ACCOUNT_ID)  # joined before emails
    try:
        yield built
    finally:
        store = get_config_store()
        for key in (identity.REGISTRY_KEY, second_factor.STEPS_KEY, second_factor.ON_KEY, second_factor.PAUSES_KEY,
                    invitations.INVITATIONS_KEY, login_routes.KNOWN_ADDRESSES_KEY, people.LAST_SIGN_IN_KEY,
                    people.CAME_THROUGH_KEY):
            store.delete(key)
        from kazma_core.security.vault import reset_posture_cache

        reset_posture_cache()


def _turn_on(*, read: bool = True) -> None:
    """As People does: the keys are read, then the check is on."""
    if read:
        assert access.read_keys_now(CFG) == ""
    access.save(True, TEAM, AUDIENCE)


def _client(app: Any, address: str = "203.0.113.5") -> TestClient:
    return TestClient(app, base_url="http://kazma.example", client=(address, 40000), follow_redirects=False)


def _sign_in(client: TestClient, name: str, headers: dict[str, str] | None = None, password: str = PASSWORD) -> Any:
    return client.post("/api/auth/login", json={"username": name, "password": password}, headers=headers or {})


def _member(app: Any, name: str = "sara") -> TestClient:
    """*name*, signed in before the check was turned on."""
    client = _client(app, "192.0.2.50")
    assert _sign_in(client, name).status_code == 200
    return client


ROUTES = ("/api/account/notices", "/api/auth/me", "/api/chat/sessions", "/api/account/second-factor")


def test_a_member_is_answered_only_with_a_pass_that_names_them(app, team) -> None:
    sara = _member(app)
    _turn_on()
    for path in ROUTES:
        assert sara.get(path, headers=_through(_pass(SARA))).status_code == 200, path
        for headers, code in ((_through(_pass(OMAR)), "pass_other_person"), ({}, "pass_missing"),
                              ({"Cf-Access-Authenticated-User-Email": SARA}, "pass_missing"),
                              (_through(_pass(SARA, key=OTHER_KEY)), "pass_invalid"),
                              (_through(_pass("not-invited@example.com")), "pass_other_person")):
            answer = sara.get(path, headers=headers)
            assert answer.status_code == 403 and answer.json().get("code") == code, (path, code, answer.text)
    page = sara.get("/chat", headers={"Accept": "text/html", **_through(_pass(OMAR))})
    assert page.status_code == 403 and 'data-code="pass_other_person"' in page.text
    assert sara.get("/chat", headers={"Accept": "text/html", **_through(_pass(SARA))}).status_code == 200
    # An open route answers anyone; the session is nobody's there.
    assert sara.get("/api/auth/status", headers=_through(_pass(OMAR))).json()["authenticated"] is False
    assert sara.get("/api/auth/status", headers=_through(_pass(SARA))).json()["authenticated"] is True
    assert sara.post("/api/auth/logout").status_code == 200


def test_negative_control_without_the_comparison_any_pass_will_do(app, team, monkeypatch) -> None:
    monkeypatch.setattr(member_gate, "_refused_by", lambda pass_, account: pass_.code)
    with pytest.raises(AssertionError, match="pass_other_person"):
        test_a_member_is_answered_only_with_a_pass_that_names_them(app, team)


def test_one_with_no_email_is_refused_until_the_admin_sets_it(app, team) -> None:
    dana = _member(app, "dana")
    _turn_on()
    through = _through(_pass("dana@example.com"))
    assert dana.get("/api/account/notices", headers=through).json()["code"] == "pass_no_email"
    person = next(a["id"] for a in identity.list_accounts() if a["name"] == "dana")
    admin = _client(app)
    assert admin.post("/api/auth/login", json={"secret": SECRET}).status_code == 200
    put = admin.put(f"/api/people/{person}/email", json={"email": "dana@example.com"})
    assert put.status_code == 200, put.text
    assert dana.get("/api/account/notices", headers=through).status_code == 200
    account = identity.read_registry()["accounts"][person]
    assert account["email_proved_at"], "the pass proved the email the admin typed"
    listed = next(p for p in admin.get("/api/people", headers=OWNER).json()["people"] if p["id"] == person)
    assert listed["came_through"]["email"] == "d***@example.com" and "dana@example.com" not in json.dumps(listed)
    mine = dana.get("/api/account/second-factor", headers=through).json()
    assert mine["came_through"] == "d***@example.com"
    people.delete_person(person, by=OWNER_ACCOUNT_ID)
    assert person not in (get_config_store().get(people.CAME_THROUGH_KEY) or {})


def _outages() -> list[BaseException]:
    from kazma_core.security.ssrf import SSRFError
    from kazma_core.web_acquire.result import AcquisitionError, FetchErrorCode

    return [httpx.ConnectError("down"), TimeoutError(), SSRFError("private"),
            AcquisitionError(FetchErrorCode.TIMEOUT, "no DNS")]


@pytest.mark.parametrize("outage", _outages(), ids=lambda exc: type(exc).__name__)
def test_with_no_keys_a_member_is_refused_and_the_admin_is_not(app, team, told, outage) -> None:
    sara = _member(app)
    _turn_on(read=False)
    team.fails = outage
    answer = sara.get("/api/account/notices", headers=_through(_pass(SARA)))
    assert answer.status_code == 503 and answer.json()["code"] == "pass_unavailable"
    admin = _client(app)
    assert admin.post("/api/auth/login", json={"secret": SECRET}).status_code == 200
    assert admin.get("/api/people").status_code == 200
    assert told.count("spaces.access_keys_unreadable") == 1


def test_the_admin_is_never_asked_for_a_pass(app, team) -> None:
    """With no pass at all, and with somebody else's: the session, the
    install's secret. Nothing is even fetched."""
    _turn_on()
    for headers in ({}, _through("not-a-token"), _through(_pass(SARA, key=OTHER_KEY))):
        admin = _client(app)
        assert admin.post("/api/auth/login", json={"secret": SECRET}, headers=headers).status_code == 200, headers
        assert admin.get("/api/people", headers=headers).status_code == 200
        assert admin.get("/chat", headers={"Accept": "text/html", **headers}).status_code == 200
        assert admin.get("/api/auth/status", headers=headers).json()["authenticated"] is True
        program = _client(app, "127.0.0.1")
        assert program.get("/api/people", headers={**OWNER, **headers}).status_code == 200


def test_a_pass_signs_nobody_in(app, team) -> None:
    _turn_on()
    visitor = _client(app)
    for who in (SARA, "owner@example.com"):
        assert visitor.get("/api/auth/me", headers=_through(_pass(who))).status_code == 401
        assert visitor.get("/api/people", headers=_through(_pass(who))).status_code == 401
    assert "kazma-session" not in visitor.cookies


def test_a_socket_is_checked_at_its_handshake(app, team) -> None:
    from starlette.websockets import WebSocketDisconnect

    sara = _member(app)
    _turn_on()
    cookies = "; ".join(f"{c.name}={c.value}" for c in sara.cookies.jar)
    base = {"cookie": cookies, "origin": "http://testserver"}
    for headers, reason in (({}, "pass_missing"), (_through(_pass(OMAR)), "pass_other_person")):
        with pytest.raises(WebSocketDisconnect) as closed:
            with sara.websocket_connect("/ws/dashboard", headers={**base, **headers}) as ws:
                ws.receive_text()
        assert closed.value.reason == reason
    with sara.websocket_connect("/ws/dashboard", headers={**base, **_through(_pass(SARA))}) as ws:
        assert json.loads(ws.receive_text())["type"] == "connected"


def test_what_is_open_ends_with_its_pass() -> None:
    """A socket is closed, and a stream ends, when the pass they were opened
    with runs out; with no pass asked for they stay."""
    from kazma_ui import live_connections as live

    closed: list[str] = []

    async def socket_closes(until: float) -> list[str]:
        closed.clear()

        async def close(code: int, reason: str) -> None:
            closed.append(reason)

        with live.socket_watched("p1", "s1", SimpleNamespace(close=close), until=until):
            await asyncio.sleep(0.3)
        return list(closed)

    async def frames() -> Any:
        while True:
            yield "x"
            await asyncio.sleep(0.02)

    async def stream_ends(until: float) -> bool:
        async def read() -> None:
            async for _frame in live.ends_with_access(frames(), what="test"):
                pass

        with live.access_until(until):
            try:
                await asyncio.wait_for(read(), timeout=0.5)
                return True
            except TimeoutError:
                return False

    assert asyncio.run(socket_closes(time.time() + 0.1)) == ["pass_ended"]
    assert asyncio.run(socket_closes(0.0)) == [] == asyncio.run(socket_closes(time.time() + 60))
    assert asyncio.run(stream_ends(time.time() + 0.1)) is True
    assert asyncio.run(stream_ends(0.0)) is False and asyncio.run(stream_ends(time.time() + 60)) is False


# ── Signing in and joining ────────────────────────────────────────────────


def test_a_right_password_under_another_pass_answers_as_a_wrong_one(app, team) -> None:
    """Someone on Cloudflare's list who learned Sara's password: refused, and
    not told that it was right."""
    _turn_on()

    def answer(client: TestClient, password: str, headers: dict[str, str]) -> tuple[int, Any]:
        got = _sign_in(client, "sara", headers, password)
        assert "kazma-session" not in got.cookies
        return got.status_code, got.json()

    for n, headers in enumerate((_through(_pass(OMAR)), {}, _through(_pass(SARA, key=OTHER_KEY)))):
        right, wrong = (_client(app, f"198.51.{n}.{i}") for i in (1, 2))
        assert answer(right, PASSWORD, headers) == answer(wrong, "not-the-password", headers)
        assert answer(right, PASSWORD, headers)[0] == 401
    ok = _client(app, "198.51.9.1")
    assert _sign_in(ok, SARA, _through(_pass(SARA))).status_code == 200
    assert "s***@example.com" in _client(app).get("/login", headers=_through(_pass(SARA))).text
    assert 'data-code="pass_missing"' in _client(app).get("/login").text


def test_a_refused_pass_counts_as_a_failure(app, team) -> None:
    _turn_on()
    client = _client(app, "198.51.100.9")
    seen = [_sign_in(client, "sara", _through(_pass(OMAR))).status_code for _ in range(11)]
    assert seen == [401] * 10 + [429], "guesses under another pass are not counted"


def _accept(app: Any, token: str, headers: dict[str, str], name: str = "huda") -> Any:
    return _client(app, "192.0.2.80").post(
        "/api/invitations/accept", json={"token": token, "name": name, "password": PASSWORD}, headers=headers)


def test_a_link_opened_with_someone_elses_pass_makes_no_account(app, team) -> None:
    _turn_on()
    token = invitations.create(by=OWNER_ACCOUNT_ID, email="huda@example.com")["token"]
    before = set(identity.read_registry()["accounts"])
    guest = _client(app, "192.0.2.81")
    for headers, code in ((_through(_pass(OMAR)), "pass_other_person"), ({}, "pass_missing"),
                          (_through(_pass("huda@example.com", exp=int(time.time()) - 600)), "pass_invalid"),
                          ({"Cf-Access-Authenticated-User-Email": "huda@example.com"}, "pass_missing")):
        looked = guest.post("/api/invitations/lookup", json={"token": token}, headers=headers)
        tried = _accept(app, token, headers)
        assert set(identity.read_registry()["accounts"]) == before, "an account was made"
        assert looked.status_code == tried.status_code == 403, (looked.text, tried.text)
        assert looked.json()["error"] == tried.json()["error"] == code
        assert "huda@example.com" not in looked.text + tried.text
    right = _through(_pass("Huda@example.com"))
    looked = guest.post("/api/invitations/lookup", json={"token": token}, headers=right)
    assert looked.json()["email"] == "h***@example.com"
    made = _accept(app, token, right)
    assert made.status_code == 200 and "kazma-session" not in made.cookies, "the pass signed somebody in"
    huda = next(a for a in identity.read_registry()["accounts"].values() if a.get("name") == "huda")
    assert huda["email"] == "huda@example.com" and huda["email_proved_at"]


def test_negative_control_with_the_check_off_a_forwarded_link_makes_an_account(app, team) -> None:
    """What the check adds: without it whoever opens the link first joins."""
    monkey = pytest.MonkeyPatch()
    with monkey.context() as patch:
        patch.setattr("tests.test_access_pass._turn_on", lambda: None)
        with pytest.raises(AssertionError, match="an account was made"):
            test_a_link_opened_with_someone_elses_pass_makes_no_account(app, team)


def test_a_link_with_no_email_keeps_the_passes(app, team) -> None:
    _turn_on()
    token = invitations.create(by=OWNER_ACCOUNT_ID)["token"]
    assert _accept(app, token, {}).json()["error"] == "pass_missing"
    assert _accept(app, token, _through(_pass(OMAR))).json()["error"] == "email_taken", "Omar has an account"
    assert _accept(app, token, _through(_pass("huda@example.com"))).status_code == 200
    huda = next(a for a in identity.read_registry()["accounts"].values() if a.get("name") == "huda")
    assert huda["email"] == "huda@example.com"


def test_a_pass_opens_its_own_invitation_when_the_link_lost_its_token(app, team) -> None:
    """Cloudflare's sign-in comes between the click and the page, and drops
    what follows the link's '#'. The pass proves the mailbox better than the
    token did; every other rule stays."""
    _turn_on()
    made = invitations.create(by=OWNER_ACCOUNT_ID, email="huda@example.com", name="Huda")
    guest = _client(app, "192.0.2.82")

    def looked(email: str | None, token: str = "") -> tuple[int, dict[str, Any]]:
        got = guest.post("/api/invitations/lookup", json={"token": token},
                         headers=_through(_pass(email)) if email else {})
        return got.status_code, got.json()

    assert looked("Huda@example.com") == (200, {"ok": True, "name": "Huda", "email": "h***@example.com", "language": "en"})
    # Nobody else's pass, no pass, and no invitation for them: the link again.
    again = {"ok": False, "error": "open_link_again"}
    assert looked(OMAR) == looked(None) == looked("nobody@example.com") == (400, again)
    assert _accept(app, "", _through(_pass(OMAR))).json() == again
    # A token that was read is judged as a token.
    assert looked("huda@example.com", "not-a-token")[1]["error"] == "invitation_closed"
    joined = _accept(app, "", _through(_pass("huda@example.com")))
    assert joined.status_code == 200 and joined.json()["second_factor"] is True, joined.text
    huda = next(a for a in identity.read_registry()["accounts"].values() if a.get("name") == "huda")
    assert huda["email"] == "huda@example.com" and huda["email_proved_at"]
    assert looked("huda@example.com") == (400, again), "it opened twice"
    assert looked("huda@example.com", made["token"])[1]["error"] == "invitation_closed"


@pytest.mark.parametrize("state", ["revoked", "ran out", "an account has it", "the check off"])
def test_a_pass_opens_only_an_open_invitation(app, team, monkeypatch, state: str) -> None:
    _turn_on()
    made = invitations.create(by=OWNER_ACCOUNT_ID, email="huda@example.com")
    through = _through(_pass("huda@example.com", exp=int(time.time()) + 90 * 86400))
    body = {"token": ""}
    guest = _client(app, "192.0.2.83")
    assert guest.post("/api/invitations/lookup", json=body, headers=through).status_code == 200, "the control"
    if state == "revoked":
        invitations.revoke(made["id"], by=OWNER_ACCOUNT_ID)
    elif state == "ran out":
        real = time.time
        monkeypatch.setattr(invitations, "time", SimpleNamespace(time=lambda: real() + 25 * 3600))
    elif state == "an account has it":
        people.create_person("huda-first", PASSWORD, by=OWNER_ACCOUNT_ID, email="huda@example.com")
    else:
        access.save(False, TEAM, AUDIENCE)
    before = set(identity.read_registry()["accounts"])
    tried = _accept(app, "", through)
    assert tried.status_code in (400, 409) and set(identity.read_registry()["accounts"]) == before, tried.text
    assert tried.json()["error"] == ("email_taken" if state == "an account has it" else "open_link_again")


def test_another_site_cannot_join_in_a_persons_name(app, team) -> None:
    """With no token to guess, the person's own browser could be made to send
    the join from another page, with a password of that page's choosing."""
    _turn_on()
    invitations.create(by=OWNER_ACCOUNT_ID, email="huda@example.com")
    before = set(identity.read_registry()["accounts"])
    for origin in ("https://evil.example", "null"):
        tried = _accept(app, "", {**_through(_pass("huda@example.com")), "Origin": origin})
        assert tried.status_code == 403 and set(identity.read_registry()["accounts"]) == before, origin
    assert _accept(app, "", {**_through(_pass("huda@example.com")), "Origin": "http://kazma.example"}).status_code == 200


# ── Nobody waits on a slow Cloudflare but a few of its own ────────────────


def _timed(call: Any) -> tuple[float, Any]:
    start = time.perf_counter()
    got = call()
    return time.perf_counter() - start, got


def test_the_owner_never_waits_for_cloudflares_keys(app, team) -> None:
    """With the keys out of reach, and a pass on every request: the sign-in
    page, the sign-in, the pages and My account."""
    _turn_on(read=False)
    team.takes = 2.5
    admin = _client(app)
    through = _through(_pass("owner@example.com"))
    steps = [("the sign-in page", lambda: admin.get("/login", headers=through)),
             ("the sign-in", lambda: admin.post("/api/auth/login", json={"secret": SECRET}, headers=through)),
             ("by name and secret", lambda: admin.post(
                 "/api/auth/login", json={"username": "me", "password": SECRET}, headers=through)),
             ("the status", lambda: admin.get("/api/auth/status", headers=through)),
             ("an open route", lambda: admin.get("/static/css/kazma.css", headers=through)),
             ("a page", lambda: admin.get("/chat", headers={"Accept": "text/html", **through})),
             ("My account", lambda: admin.get("/api/account/second-factor", headers=through)),
             ("People", lambda: admin.get("/api/people", headers=through))]
    for what, step in steps:
        access._forget_keys()  # nothing read, nothing tried: each step alone would start a read
        took, got = _timed(step)
        assert got.status_code == 200, (what, got.text[:200])
        assert took < 2.0, f"the owner waited {took:.1f} s for {what}"


def _sara_admitted(token: Headers) -> str:
    """Sara's own request: "answered", or why the door refused it."""
    sara = next(a["id"] for a in identity.list_accounts() if a["name"] == "sara")
    try:
        member_gate.admit(sara, "GET", "/api/account/notices", token)
        return "answered"
    except member_gate.GateRefused as refused:
        return refused.code


def test_a_slow_read_holds_a_few_members_and_no_stranger(app, team, monkeypatch) -> None:
    """Thirty requests at once while the keys are being read: at most a few
    of the members wait, and everybody else is answered while the read goes
    on. The read ends when the test lets it, and a member's wait lasts as
    long: who waited is who is still held, never a time a loaded runner
    stretches (CI, 18 Dec: a stranger "waited" 2 s that nobody had made it
    wait). The wait's own bound is the next test's."""
    from concurrent.futures import ThreadPoolExecutor, wait

    _turn_on(read=False)
    team.hold = threading.Event()
    monkeypatch.setattr(access, "_WAIT_S", 60.0)
    token = Headers(_through(_pass()))
    with ThreadPoolExecutor(30) as pool:
        members = [pool.submit(_sara_admitted, token) for _ in range(20)]
        strangers = [pool.submit(member_gate.asked, token) for _ in range(10)]
        try:
            # A stranger that waited for the read would still be held: it is
            # not let go before the strangers' answers are counted.
            answered, _held = wait(strangers, timeout=30)
            assert len(answered) == 10, "a stranger waited for the read"
            end = time.perf_counter() + 30
            while sum(one.done() for one in members) < 20 - access._MAX_WAITING and time.perf_counter() < end:
                time.sleep(0.01)
            held = [one for one in members if not one.done()]
            assert 0 < len(held) <= access._MAX_WAITING, f"{len(held)} requests waited on one read"
            assert access.state()["keys_read_at"] == 0, "the read still goes on"
        finally:
            team.hold.set()  # every request still held goes on, also after a failure
        codes = [one.result(timeout=30) for one in members]
    assert all(one.result().code == "pass_unavailable" for one in strangers)
    assert set(codes) <= {"answered", "pass_unavailable"}, codes
    assert len(team.asked) == 1


def test_a_member_waits_for_a_slow_read_a_moment_never_all_of_it(app, team) -> None:
    """With the read held, a member's own request is refused by its own
    bound while the read still goes on (a member that waited for all of it
    would be answered once the read ends)."""
    _turn_on(read=False)
    team.hold = threading.Event()
    assert _sara_admitted(Headers(_through(_pass()))) == "pass_unavailable"
    assert access.state()["keys_read_at"] == 0, "a member waited for all of it"
    assert len(team.asked) == 1


def test_a_read_forgotten_while_it_runs_is_still_waited_for(app, team) -> None:
    """A save forgets the team's keys while they are read: the read still
    runs, and the drain waits for it, so it never writes its keys into what
    comes after (CI, 18 Dec: the owner's test forgets them before each step,
    and its reads landed in the next test)."""
    _turn_on(read=False)
    team.hold = threading.Event()
    access.warm()
    _until(lambda: len(team.asked) == 1)
    access._forget_keys()
    # Control: nothing known of the team is left to say a read runs.
    assert access._held == {}
    assert not access.drain(0.2), "a read still running was not waited for"
    team.hold.set()
    assert access.drain(10.0)
    assert not [t for t in threading.enumerate() if t.name == "kazma-access-keys" and t.is_alive()]


def test_made_up_key_ids_hold_nobody(app, team, monkeypatch) -> None:
    """With the keys kept, a flood of ids nobody has starts one read a
    minute, and a right pass is answered meanwhile."""
    _turn_on()
    moved = _clock(monkeypatch)
    moved["by"] = access.REFETCH_MIN_S + 1
    team.takes = 2.5
    for n in range(6):
        took, got = _timed(lambda: member_gate.asked(Headers(_through(_pass(key=OTHER_KEY, kid=f"made-up-{n}")))))
        assert took < 1.0 and got.code, f"a made-up id held a request {took:.1f} s"
    took, got = _timed(lambda: member_gate.asked(Headers(_through(_pass()))))
    assert took < 1.0 and got.email == SARA, "the control: a right pass goes on"
    assert len(team.asked) == 2


def test_the_keys_are_read_at_the_start(app, team) -> None:
    """So the first member after a start finds them."""
    _turn_on(read=False)
    access.warm()
    _until(lambda: access.state()["keys_read_at"] > 0)
    assert member_gate.asked(Headers(_through(_pass()))).email == SARA
    access.save(False, TEAM, AUDIENCE)
    access.warm()
    assert len(team.asked) == 1, "read with the check off"


# ── What carries no pass, and the check off ───────────────────────────────


def test_what_proves_itself_otherwise_goes_on(app, team) -> None:
    """The webhooks check the platform's own signature or secret, and the
    health path answers no one's data: each answers the same with the check
    on as off."""
    def answers() -> list[tuple[str, int]]:
        client = _client(app)
        return [(path, client.request(method, path, json={} if method == "POST" else None).status_code)
                for method, path in (("POST", "/api/webhooks/whatsapp"), ("GET", "/api/webhooks/whatsapp"),
                                     ("POST", "/api/webhooks/telegram"), ("GET", "/health/live"), ("GET", "/health"),
                                     ("GET", "/login"), ("GET", "/static/css/kazma.css"))]

    off = answers()
    _turn_on(read=False)
    assert answers() == off and not team.asked


def test_with_the_check_off_nothing_is_read(app, team, monkeypatch) -> None:
    monkeypatch.setattr(access, "passed_as", lambda *a: pytest.fail("a pass was read with the check off"))
    sara = _member(app)
    for headers in ({}, _through(_pass(OMAR)), _through("rubbish")):
        assert sara.get("/api/account/notices", headers=headers).status_code == 200
        assert sara.get("/api/auth/status", headers=headers).json()["authenticated"] is True
        assert "came-through" not in _client(app).get("/login", headers=headers).text
    assert not team.asked and not get_config_store().get(people.CAME_THROUGH_KEY)


def test_an_account_store_that_is_away_signs_nobody_out(app, team, monkeypatch) -> None:
    """With Spaces off there is no pass to compare: the sign-in status
    answers from the session, as before there was one."""
    admin = _client(app)
    assert admin.post("/api/auth/login", json={"secret": SECRET}).status_code == 200
    sara = _member(app)
    monkeypatch.setattr(scope, "_enforced", False)

    def away(*_a: Any, **_k: Any) -> Any:
        raise identity.IdentityUnavailable("away")

    monkeypatch.setattr(identity, "read_registry", away)
    for client in (admin, sara):
        assert client.get("/api/auth/status").json()["authenticated"] is True, "signed out by an outage"


def test_the_account_store_is_not_read_for_the_status_with_the_check_off(app, team, monkeypatch) -> None:
    from kazma_ui import space_binding

    sara = _member(app)
    asked: list[Any] = []
    monkeypatch.setattr(member_gate, "pass_refuses", lambda *a: asked.append(a) or False)
    real = space_binding.account_of
    assert sara.get("/api/auth/status").json()["authenticated"] is True and not asked
    _turn_on()
    assert sara.get("/api/auth/status", headers=_through(_pass())).json()["authenticated"] is True
    assert asked and space_binding.account_of is real, "the control: asked with the check on"


def test_only_a_signed_in_admin_turns_it_on_and_only_with_readable_keys(app, team) -> None:
    body = {"on": True, "team": "kazma-test", "audience": AUDIENCE}
    program = _client(app)
    refused = program.post("/api/people/access-check", json=body, headers=OWNER)
    assert refused.status_code == 403 and refused.json()["error"] == "session_only"
    assert _member(app).post("/api/people/access-check", json=body).status_code == 403
    admin = _client(app)
    admin.post("/api/auth/login", json={"secret": SECRET})
    assert admin.post("/api/people/access-check", json={**body, "audience": "x"}).json()["error"] == "bad_audience"
    team.status = 404
    wrong = admin.post("/api/people/access-check", json=body)
    assert wrong.status_code == 409 and wrong.json()["error"] == "keys_unreadable"
    assert access.state()["on"] is False, "a wrong address was turned on"
    team.status = 200
    done = admin.post("/api/people/access-check", json=body)
    assert done.status_code == 200 and done.json()["on"] is True and done.json()["team"] == TEAM, done.text
    assert done.json()["without_email"] == 1 and done.json()["keys_read_at"] > 0
    assert admin.post("/api/people/access-check", json={**body, "on": False}).json()["on"] is False


def test_doctor_and_the_security_report_say_it(app, team, told) -> None:
    from kazma_cli import doctor
    from kazma_core.security.hardening import SecurityHardeningRunner

    def said() -> tuple[bool, str, str, str]:
        check = asyncio.run(SecurityHardeningRunner().check_cloudflare_pass())
        [(status, row)] = doctor._cloudflare_pass_rows()
        return check.passed, check.message, status, row

    passed, message, status, row = said()
    assert passed and "does not check" in message and "does not check" in row and status == doctor.INFO
    assert not team.asked, "asked with the check off"
    _turn_on(read=False)
    passed, message, status, row = said()
    assert passed and "can be read" in message and "can be read" in row and status == doctor.OK
    team.fails = httpx.ConnectError("down")
    passed, message, status, row = said()
    assert not passed and "cannot be read" in message and "cannot be read" in row and status == doctor.BAD


def test_a_settings_store_that_is_away_is_never_the_check_off(monkeypatch) -> None:
    def away(*_a: Any) -> Any:
        raise RuntimeError("the settings store is away")

    monkeypatch.setattr(scope, "_enforced", True)
    monkeypatch.setattr(access, "_store", lambda: SimpleNamespace(get=away))
    assert member_gate.asked(Headers(_through(_pass()))) == member_gate.Asked(on=True, code="pass_unavailable")
