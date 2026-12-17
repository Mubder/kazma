"""``kazma doctor`` — answer "what model will actually be used, and will it work?"

Written because that question had no answer short of reading kazma.log.

On 2026-09-16 a Telegram turn failed with Z.AI's
``{"code":"1211","message":"Unknown Model, please check the model code."}``.
Nothing in the product said which model had gone to which endpoint, so the only
route to the cause was grepping the log and finding this three-line sequence:

    Profile provider=deepseek model=deepseek-flash has no usable API key;
    using Z.AI/glm-5.3-flash which has one
    LLMProvider initialized: base_url=https://api.z.ai/... model=glm-5.3-flash
    [Supervisor] live client model=deepseek-flash

Three facts, each individually visible, that nobody could see together. That is
what this command prints.

Read-only: it opens no sockets and writes no settings.
"""

from __future__ import annotations

import json

from kazma_core.diagnostic_scope import read_only_diagnostic
from kazma_core.english_count import count_noun

OK = "ok"
WARN = "warn"
BAD = "bad"
#: Shown, never counted: a check that does not apply here (the cloud profile off).
INFO = "info"

_MARK = {OK: "[ ok ]", WARN: "[warn]", BAD: "[FAIL]", INFO: "[info]"}


def _host(url: str) -> str:
    try:
        from urllib.parse import urlparse

        return urlparse(url).hostname or url
    except ValueError:
        return url


def _line(status: str, label: str, detail: str = "") -> tuple[str, str]:
    """One row of the report. A provider's address can carry a user and
    password, and the report printed it whole (``endpoint: ...``, the URL the
    registry would use): every row passes ``mask_urls_in_text`` (2026-11-14,
    CodeQL py/clear-text-logging-sensitive-data)."""
    from kazma_core.security.url_credentials import mask_urls_in_text

    text = f"{_MARK[status]} {label}" + (f"\n         {detail}" if detail else "")
    return status, mask_urls_in_text(text)


def _diagnose_vault_pointer(ptr: str) -> str:
    """Say why a ``vault://`` pointer resolved to nothing, by asking the vault.

    Three different failures look identical from ConfigStore, which returns
    the default for all of them: the vault is off, the row is missing, or the
    row exists but this caller cannot see its scope.
    """
    name = ptr[len("vault://"):]
    from kazma_core.security.vault import get_vault

    vault = get_vault()
    if vault is None:
        return (
            f"the key is stored as {ptr} but the vault is DISABLED here "
            "(KAZMA_VAULT_KEY is not set), so the pointer resolves to nothing. "
            "Set KAZMA_VAULT_KEY in this install's .env and restart."
        )
    rows = vault.describe_secret(name)
    if not rows:
        return (
            f"the key is stored as {ptr} but this install's vault has NO row "
            "under that name — the secret was written into a different "
            "install's vault. Re-enter the key here (Settings -> Providers)."
        )
    scopes = ", ".join(sorted(str(r.get("tenant_id") or "global") for r in rows))
    if any(r.get("decrypts") is False for r in rows):
        return (
            f"the key is stored as {ptr} and the row EXISTS (scope: {scopes}) "
            "but will not decrypt with this install's KAZMA_VAULT_KEY — the "
            "vault key changed since it was written. Re-enter the key here "
            "(Settings -> Providers)."
        )
    return (
        f"the key is stored as {ptr}; the row exists and decrypts (scope: "
        f"{scopes}) yet the registry still read nothing. That is a Kazma bug, "
        "not a misconfiguration — please report it with this output."
    )


def _shared_store_lines(cs: object) -> list[tuple[str, str]]:
    """Name every other install recently booted against this Postgres store.

    The 2026-09-16 outage was two installs on one settings store, and this
    command gave different answers on the two boxes without saying why.
    Read-only: the server records boots (``check_shared_store_peers``); this
    only reads them, and never mints an install id.
    """
    from kazma_core.db import shared_store_peers as ssp

    try:
        me = ssp.install_id(create=False)
        peers: list[ssp.InstallRecord] = ssp.recent_peers(cs, me)
        _known, unknown = ssp.split_acknowledged(cs, peers)
    except ssp.store_errors() as exc:
        return [_line(WARN, "could not read which installs share this store", str(exc)[:160])]
    if not peers:
        return [_line(OK, "no other install has booted against this store recently")]
    if not unknown:
        return [_line(OK, f"shared with {len(peers)} acknowledged install(s)",
                      "; ".join(p.describe() for p in peers))]
    return [_line(
        WARN, f"this settings store is ALSO used by {len(unknown)} other install(s)",
        "; ".join(p.describe() for p in unknown)
        + f". Settings and vault:// pointers written by one are read by all. "
        f"Replicas on purpose: list their ids under {ssp.ACK_KEY}.",
    )]


def collect() -> list[tuple[str, str]]:
    """Return [(status, rendered_line)] — the whole report, no printing.

    Runs as a read-only diagnostic: the module docstring's promise that this
    command "writes no settings" is enforced at the stores, not trusted. It
    asks the registry to build a client, and the registry's own paths can
    write -- a lazy secret migration on read, a provider health stamp.
    """
    with read_only_diagnostic("kazma doctor"):
        return _collect()


def _collect() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []

    try:
        from kazma_core.config_store import get_config_store
        from kazma_core.model_registry_store import load_providers
        from kazma_core.runtime.live_llm import coerce_api_key, key_is_usable, url_is_cloud
    except Exception as exc:  # noqa: BLE001
        return [_line(BAD, "could not import kazma_core", str(exc))]

    cs = get_config_store()

    # ── which store is actually live ────────────────────────────────────
    try:
        from kazma_core.db.backend import is_postgres

        backend = "postgres" if is_postgres() else "sqlite"
    except Exception:  # noqa: BLE001
        backend = "unknown"
    out.append(_line(
        OK, f"config store: {backend}",
        "a leftover kazma-data/settings.db is NOT read when postgres is live"
        if backend == "postgres" else "",
    ))
    if backend == "postgres":
        out.extend(_shared_store_lines(cs))

    # ── the model that will actually be used ────────────────────────────
    model = str(cs.get("registry.active_model") or cs.get("registry.active_chat_model") or "")
    pname = str(cs.get("registry.active_provider") or "")
    if not model or not pname:
        out.append(_line(BAD, "no active model/provider configured",
                         "Settings -> Models, pick a provider and a model"))
        return out

    provs = [p for p in load_providers(cs) if isinstance(p, dict)]
    prov = next((p for p in provs if str(p.get("name")) == pname), None)
    if prov is None:
        enabled = [str(p.get("name")) for p in provs
                   if str(p.get("enabled")).lower() == "true"]
        out.append(_line(BAD, f"active provider {pname!r} has no entry",
                         f"enabled providers: {enabled}"))
        return out

    base = str(prov.get("base_url") or "")
    out.append(_line(OK, f"configured: {model!r} via {pname!r}", f"endpoint: {base}"))

    # ── what the registry will ACTUALLY build ───────────────────────────
    #
    # Ask, do not re-derive. The registry resolves the key per model PROFILE
    # (_resolve_provider_config), not from the provider row, so an independent
    # re-implementation here drifts from it — and a doctor that disagrees with
    # the thing it is diagnosing is worse than no doctor. The first draft of
    # this command did exactly that: it reported "has a usable key" for the
    # provider whose profile the registry had already rejected.
    eff_url, eff_model = base, model
    try:
        from kazma_core.model_registry import get_model_registry

        client = get_model_registry().get_client(model)
        cfg = getattr(client, "config", None)
        eff_url = str(getattr(cfg, "base_url", "") or base)
        eff_model = str(getattr(cfg, "model", "") or model)
    except Exception as exc:  # noqa: BLE001
        out.append(_line(WARN, "could not ask the registry what it would use", str(exc)[:160]))

    substituted = _host(eff_url) != _host(base)
    if substituted:
        out.append(_line(
            BAD, f"the registry SUBSTITUTES {_host(eff_url)} for {_host(base)}",
            f"it will send {eff_model!r} to {eff_url}. This happens when the "
            f"configured provider has no usable API key — the registry quietly "
            f"switches to one that does. Fix the key for {pname!r} in "
            f"Settings -> Providers.",
        ))
    elif eff_model != model:
        out.append(_line(
            WARN, f"the registry resolves the model to {eff_model!r}, not {model!r}"))
    else:
        out.append(_line(OK, "the registry resolves to the configured pair"))

    # ── the key, and WHY it is unusable ─────────────────────────────────
    key = coerce_api_key(prov.get("api_key"))
    if url_is_cloud(base) and not key_is_usable(key):
        # Distinguish "never set" from "set, but this machine cannot open the
        # vault holding it". They need opposite fixes and look identical
        # otherwise: ConfigStore returns the default when a vault:// pointer
        # fails to decrypt, so the secret's absence is indistinguishable from
        # its being unreadable.
        #
        # "Unreadable" has more than one cause and they need opposite fixes,
        # so ask the vault which one it is instead of asserting. The first
        # draft asserted: it told the operator the secret lived in another
        # install's vault. It was in THIS vault, under tenant "default",
        # decrypting perfectly — invisible only because the caller had no
        # tenant context (2026-09-16, the 1211 incident). Confident wrong
        # advice cost more than a vague right answer would have.
        detail = (
            "the registry will silently substitute a provider that has one. "
            "Settings -> Providers, set a real key."
        )
        try:
            from kazma_core.model_registry_store import load_providers_unresolved

            raw = next(
                (p for p in load_providers_unresolved(cs)
                 if isinstance(p, dict) and str(p.get("name")) == pname),
                {},
            )
            ptr = str(raw.get("api_key") or "")
            if ptr.startswith("vault://"):
                detail = _diagnose_vault_pointer(ptr)
        except Exception:  # noqa: BLE001 — diagnosis must not fail the report
            pass
        out.append(_line(BAD, f"{pname!r} has NO USABLE API KEY", detail))
    else:
        out.append(_line(OK, f"{pname!r} has a usable key on its provider row"))

    # The pair that will actually go on the wire is the one worth checking.
    model, base = eff_model, eff_url

    # ── does this provider actually offer this model ────────────────────
    disc = cs.get("registry.discovered_models")
    if isinstance(disc, str):
        try:
            disc = json.loads(disc or "{}")
        except Exception:  # noqa: BLE001
            disc = {}
    _cat_owner = next((str(p.get("name")) for p in provs
                      if _host(str(p.get("base_url") or "")) == _host(base)), pname)
    catalog = list((disc or {}).get(_cat_owner, []) or [])
    if not catalog:
        out.append(_line(
            WARN, f"no discovered models for {_cat_owner!r}",
            "Settings -> Models -> Discover. Without a catalog Kazma cannot "
            "tell a good model id from a bad one, and the spelling guard is a "
            "no-op.",
        ))
    elif model in catalog:
        # Name the provider that actually OWNS this endpoint, not the
        # configured one — after a substitution they differ, and printing
        # "'deepseek' offers 'glm-5.3-flash'" is nonsense that undermines the
        # whole report.
        out.append(_line(OK, f"{_cat_owner!r} offers {model!r}",
                         f"{count_noun(len(catalog), 'model')} known"))
    else:
        bare = model.split("/", 1)[1] if "/" in model else None
        if bare and bare in catalog:
            out.append(_line(
                BAD, f"{model!r} is an aggregator spelling for this endpoint",
                f"{_host(base)} serves {bare!r} — set the active model to that, "
                f"or switch to the provider that uses {model!r}",
            ))
        else:
            near = [m for m in catalog if model.split("/")[-1][:4] in m][:6]
            out.append(_line(
                BAD, f"{_cat_owner!r} does not offer {model!r}",
                f"closest: {near or catalog[:6]}",
            ))

    # ── duplicate endpoints: 'which provider am I on?' ──────────────────
    by_host: dict[str, list[str]] = {}
    for p in provs:
        u = str(p.get("base_url") or "")
        if u and str(p.get("enabled")).lower() == "true":
            by_host.setdefault(_host(u), []).append(str(p.get("name")))
    dupes = {h: n for h, n in by_host.items() if len(n) > 1}
    if dupes:
        out.append(_line(
            WARN, "two enabled providers share one endpoint",
            "; ".join(f"{h}: {names}" for h, names in dupes.items())
            + " — ambiguous which one a turn resolves to",
        ))

    return out


def _system_rows(states=None) -> list[tuple[str, str]]:
    """Every system dependency (resilience plan K2): OCR with Arabic and
    English, LibreOffice, ClamAV and its daily refresh, the Arabic fonts,
    Docker. A missing one names the command that installs it. Read-only."""
    from kazma_core import postgres_service as pgs
    from kazma_core.system_deps import LABELS, check_all

    out: list[tuple[str, str]] = []
    for state in states if states is not None else check_all(pgs.detect_platform()):
        if state.ok is False:
            out.append(_line(WARN, f"{LABELS[state.name]}: {state.detail}", "install: kazma setup system"))
        elif state.missing:
            # It works, with something setup still sets up: ClamAV without its
            # daemon scans every upload the slow way.
            out.append(_line(WARN, f"{LABELS[state.name]}: {state.detail}", "finish it: kazma setup system"))
        elif state.ok:
            out.append(_line(OK, f"{LABELS[state.name]}: {state.detail}"))
        else:
            out.append(_line(WARN, f"{LABELS[state.name]}: {state.detail}"))
    return out


def _database_service_rows() -> list[tuple[str, str]]:
    """The database's OS service (resilience plan A1), when ``kazma setup
    postgres`` set one up: installed, running, starting at boot, restarting on
    failure, answering, and its WAL archive current. Each failure names the
    command that fixes it. Read-only."""
    from kazma_core import postgres_service as pgs

    rec = pgs.read_record().get("postgres") or {}
    if not rec:
        return []
    out: list[tuple[str, str]] = []
    state = pgs.service_state(rec.get("os", ""), rec.get("service", ""), int(rec.get("port") or 5432))
    fix = "kazma setup postgres"
    port = rec.get("port")
    checks = (
        ("installed", "is installed", "is not installed", WARN),
        ("running", "is running", "is NOT RUNNING", BAD),
        ("at_boot", "starts at boot", "does not start at boot", WARN),
        ("restarts", "restarts when it fails", "does not restart when it fails", WARN),
        ("answers", f"answers on port {port}", f"does NOT ANSWER on port {port}", BAD),
    )
    for key, good, bad, level in checks:
        if state.get(key):
            out.append(_line(OK, f"the database service {good}"))
        else:
            out.append(_line(level, f"the database service {bad}", f"repair: {fix}"))
    if rec.get("wal_archive_dir"):
        from kazma_core.backup import wal_archive
        from kazma_core.db.backend import get_database_url

        dsn = get_database_url() or ""
        archive = wal_archive.archive_dir_for(rec)
        try:
            import psycopg
        except ImportError:
            problem = "could not be read (no Postgres driver)"
        else:
            try:
                problem = wal_archive.archive_problem(
                    wal_archive.archiver_status(dsn), archive_dir=archive)
            except (psycopg.Error, OSError, ValueError) as exc:
                problem = f"could not be read ({type(exc).__name__})"
        out.append(_line(WARN if problem else OK,
                         "the WAL archive " + (problem or "is current"),
                         f"repair: {fix}" if problem else ""))
    from kazma_core import postgres_upgrade as pgu

    major = int(rec.get("major") or 0)
    if pgu.journal():
        out.append(_line(BAD, f"an upgrade to PostgreSQL {pgu.journal().get('to')} did not finish",
                         "kazma setup postgres --upgrade (it picks up or undoes it)"))
    elif major and major < pgs.PG_MAJOR:
        out.append(_line(OK, f"the database runs PostgreSQL {major}; {pgs.PG_MAJOR} is current",
                         "kazma setup postgres --upgrade moves it (the old server is kept, stopped)"))
    return out


def _cloudflare_pass_rows() -> list[tuple[str, str]]:
    """Cloudflare Access's signed pass (``security.cloudflare_access``):
    whether Kazma checks it on members' requests, and, where it does, whether
    the keys it is checked with can be read from here, now: the one
    connection doctor opens. Off is information."""
    from kazma_core.security import cloudflare_access

    try:
        found = cloudflare_access.report()
    except (RuntimeError, OSError):  # the settings store away: its own row says so
        return [_line(WARN, "whether Cloudflare's pass is checked could not be read", "")]
    return [_line((OK if found.on else INFO) if found.good else BAD, found.says, found.fix)]


def _second_lock_rows() -> list[tuple[str, str]]:
    """Spaces' second lock on Postgres (S4-01): whether it is asked for
    (``KAZMA_PG_ROW_SECURITY``), whether its role exists and every Kazma
    table holds its rule, read from the catalog; then whether the running
    Kazma armed it (:func:`_second_lock_running`). Not asked for, shown and
    never counted. Asked for, what keeps the next start from arming it --
    Spaces off, a missing role or rule -- is a warning (step 6). Read-only."""
    from kazma_core.db.backend import get_database_url, is_postgres

    url = get_database_url() or ""
    if not url or not is_postgres():
        return []
    from kazma_core.db import second_lock
    from kazma_core.spaces import identity

    try:
        on = identity.enforcement_enabled()
    except identity.IdentityUnavailable:
        on = None
    state = {True: "Spaces is on", False: "Spaces is off", None: "the Spaces switch could not be read"}[on]
    running = _second_lock_running(url)
    if not second_lock.wanted():
        return [*_second_lock_found(url, state, f"the second lock is not asked for ({second_lock.SWITCH} is not "
                                                "set here)"), running]
    title = f"the second lock is asked for ({second_lock.SWITCH}=1): it arms at Kazma's next start"
    if on is not True:
        return [_line(WARN, title, f"{state}: it arms only once Spaces is on (kazma spaces migrate --switch-on)"),
                running]
    return [*_second_lock_found(url, state, title), running]


#: Doctor's indent for a row's further lines (``_line``'s).
_MORE = "\n         "


def _second_lock_running(url: str) -> tuple[str, str]:
    """Whether the running Kazma armed the second lock, in English and
    Arabic (the catalog's words): read from the record the server keeps
    (``second_lock.running_kazma``) -- the file and nothing else, never
    the database. Armed and whole as kept, ok; not asked for here and not
    armed, or nothing to read, shown only; otherwise a warning with why
    (the People page's sentence for the same code)."""
    from datetime import UTC, datetime

    from kazma_core.db import second_lock
    from kazma_ui.i18n import TRANSLATIONS, t

    try:
        running = second_lock.running_kazma(url)
    except (OSError, ValueError):
        running, why = second_lock.Running(None, "", 0.0), "settings.second_lock_now.unreadable"
    else:
        why = f"settings.people_pre_why.{running.reason}" if running.reason else ""
    when = f"{datetime.fromtimestamp(running.at, UTC):%Y-%m-%d %H:%M} UTC" if running.at else ""
    if running.armed:
        title = "settings.second_lock_now.armed_missing" if running.reason else "settings.second_lock_now.armed"
    elif running.armed is False:
        title = "settings.second_lock_now.not_armed"
    else:
        title = "settings.second_lock_now.unknown"
    quiet = (running.armed is None or running.reason == second_lock.OFF) and not second_lock.wanted()
    status = OK if running.armed and not running.reason else INFO if quiet else WARN
    said = [t(why, "en")] if why in TRANSLATIONS else []
    said += [t(title, "ar", when=when), *([t(why, "ar")] if why in TRANSLATIONS else [])]
    return _line(status, t(title, "en", when=when), _MORE.join(said))


def _second_lock_found(url: str, state: str, title: str) -> list[tuple[str, str]]:
    """One line: the role and the rules as the catalog has them."""
    from kazma_core.db import row_security, second_lock

    try:
        import psycopg
    except ImportError:
        return [_line(INFO, title, f"{state}; its rules could not be read (no Postgres driver)")]
    try:
        with read_only_diagnostic("kazma doctor: the second lock"):
            found = row_security.check(url)
    except (psycopg.Error, OSError) as exc:
        return [_line(INFO, title, f"{state}; its rules could not be read ({type(exc).__name__})")]
    # One line while nothing is armed (step 2 review L6): what it would need.
    role = next((f.problem for f in found if f.subject == row_security.SPACE_ROLE and f.blocking), "")
    blocking = [f for f in found if f.blocking]
    rules = (f"{len(blocking)} difference(s) from its rules: python scripts/row_security.py check"
             if blocking else "every Kazma table holds its rule")
    who = f"the role {row_security.SPACE_ROLE}: {role}" if role else f"the role {row_security.SPACE_ROLE} is in place"
    # Asked for, a missing piece keeps the next start from arming: counted.
    status = WARN if second_lock.wanted() and (role or blocking) else INFO
    return [_line(status, title, f"{state}; {who}; {rules}")]


def _cloud_profile_rows() -> list[tuple[str, str]]:
    """The cloud profile (Spaces S4-08): every check a public install must
    pass at boot. With the profile on, a missing piece that refuses the boot
    fails here and one that warns warns; off, each is shown for what a
    public install would need, and counts for nothing."""
    from kazma_core.security.cloud_profile import PROFILE_SWITCH, REFUSE, findings, profile_on

    on = profile_on()
    out = [_line(OK if on else INFO, f"the cloud profile is {'on' if on else 'off'} ({PROFILE_SWITCH})",
                 "" if on else "a public install turns it on; below is what it would ask")]
    with read_only_diagnostic("kazma doctor: the cloud profile"):
        found = findings()
    for f in found:
        if f.ok:
            out.append(_line(OK, f.title, f.detail))
            continue
        status = (BAD if f.severity == REFUSE else WARN) if on else INFO
        what = "Kazma refuses to start" if f.severity == REFUSE else "Kazma warns at boot"
        out.append(_line(status, f"{f.title}: no ({what})", f.detail + "\n         fix: " + f.fix))
    return out


#: How each line of Windows' file check is marked: Smart App Control and a
#: signed alternative in use are information, never a finding; only a
#: feature with no signed alternative is a warning, and it names the feature.
_WINDOWS_MARKS = {"state": INFO, "allowed": OK, "alternative": INFO, "preferred": INFO, "not_needed": OK,
                  "waits": WARN}


def _windows_rows() -> list[tuple[str, str]]:
    """Windows' file check (``kazma_core.windows_trust``): the setting and each
    native part of Kazma's. Empty elsewhere than Windows."""
    from kazma_core.windows_trust import check, lines

    return [_line(_WINDOWS_MARKS[status], text) for status, text in lines(check())]


def report_sections() -> list[tuple[str, list[tuple[str, str]]]]:
    """The sections :func:`run` prints, in that order.

    ``kazma self-check`` reads this rather than a second copy of the health
    checks. A group ``run`` prints only when it has rows is omitted when empty;
    the cloud profile is always present, as ``run`` always prints its heading.
    Windows' file check is in this list, so doctor and self-check both show it.
    """
    sections: list[tuple[str, list[tuple[str, str]]]] = [
        ("Kazma doctor — provider & model resolution", collect()),
        ("System dependencies", _system_rows()),
    ]
    windows = _windows_rows()
    if windows:
        sections.append(("Windows' file check", windows))
    database = _database_service_rows()
    if database:
        sections.append(("The database service", database))
    lock = _second_lock_rows()
    if lock:
        sections.append(("Spaces' second lock (Postgres)", lock))
    sections.append(("Cloudflare's signed pass", _cloudflare_pass_rows()))
    sections.append(("The cloud profile", _cloud_profile_rows()))
    return sections


def run(argv: list[str] | None = None) -> int:
    """Print the report. Exit 1 if anything is broken, 0 otherwise."""
    rows: list[tuple[str, str]] = []
    for title, group in report_sections():
        print(f"\n{title}\n")
        for _status, rendered in group:
            print(rendered)
        rows.extend(group)
    worst = {s for s, _ in rows}
    if BAD in worst:
        print("\nOne or more checks FAILED — the next turn will likely error.")
        print('If you need help: kazma report "what happened" (you see the report before it is sent).\n')
        return 1
    if WARN in worst:
        print("\nUsable, with warnings.\n")
        return 0
    print("\nAll checks passed.\n")
    return 0
