"""What a setting may hold: one check for every way a value is written.

``PUT /api/settings/single``, ``PUT /api/settings`` and a settings restore
(:mod:`kazma_core.settings_restore`) all ask :func:`validate_setting`. The
checks lived in the single-setting route only, so the Settings page's batch
save and a restored backup could write what that route refuses: an unknown
server-status event switches that message off at the next boot without a
word, and a retention the sweep cannot read falls back to its default
(2026-10-01).

A rule normalizes the value or raises :class:`SettingRejected` with what the
setting may hold; the message is the caller's answer (a 400, or a line in the
restore preview).
"""

from __future__ import annotations

import functools
from collections.abc import Callable
from pathlib import Path
from typing import Any

__all__ = ["SettingRejected", "base_key", "import_leaves", "validate_import_rows", "validate_setting"]


class SettingRejected(ValueError):
    """A value the setting cannot hold; the message says what it may hold."""


def base_key(key: str) -> str:
    """``tenant.<id>.<key>`` is ``<key>`` for its tenant
    (:func:`kazma_core.tenant_isolation.tenant_key` writes that shape)."""
    parts = key.split(".")
    if len(parts) > 2 and parts[0] == "tenant":
        return ".".join(parts[2:])
    return key


def _x_jobs(value: Any) -> dict[str, Any]:
    from kazma_core.x_api.jobs import Jobs

    try:
        return Jobs.model_validate(value).model_dump()
    except ValueError:
        raise SettingRejected("Invalid X job authority.") from None


def _x_editorial(value: Any) -> dict[str, Any]:
    from kazma_core.x_api.editorial import Register

    try:
        return Register.model_validate(value).model_dump()
    except ValueError:
        raise SettingRejected("Invalid X editorial approvals.") from None


def _x_governance(value: Any) -> dict[str, Any]:
    from kazma_core.x_api.governance import Policy

    try:
        return Policy.model_validate(value).model_dump()
    except ValueError:
        raise SettingRejected("Invalid X publishing controls.") from None


def _x_entitlements(value: Any) -> Any:
    """The entitlement probe record. The probe is the writer; a settings
    save of another shape is refused."""
    from kazma_core.x_api.entitlement import normalize_entitlements

    try:
        return normalize_entitlements(value)
    except ValueError as exc:
        raise SettingRejected(str(exc)) from None


def _x_capabilities(value: Any) -> Any:
    """The media and note-write record. A probe is the writer; another
    shape is refused so a restore cannot invent ``allowed``."""
    from kazma_core.x_api.capabilities import normalize_capabilities

    try:
        return normalize_capabilities(value)
    except ValueError as exc:
        raise SettingRejected(str(exc)) from None


def _timezone(value: Any) -> Any:
    # A cron timezone the scheduler cannot resolve falls back to UTC with only
    # a warn-once, so a typo would silently become "always UTC".
    from zoneinfo import ZoneInfo

    name = str(value or "").strip()
    if not name:
        return ""  # an explicit clear: the UTC default
    try:
        ZoneInfo(name)
    except (ValueError, KeyError, OSError):  # ZoneInfoNotFoundError is a KeyError
        raise SettingRejected(
            f"Invalid timezone {name!r} — use an IANA name "
            "(e.g. 'Asia/Kuwait', 'Europe/London', 'UTC')."
        ) from None
    return name


def _task_retention(value: Any) -> Any:
    # Decides what the 15-minute sweep deletes: a value it cannot read is
    # refused here rather than quietly replaced by the default there.
    from kazma_core.swarm.task_store import MAX_TASK_RETENTION_DAYS, parse_task_retention_days

    days = parse_task_retention_days(value)
    if days is None:
        raise SettingRejected(
            "Swarm task retention must be a whole number of days "
            f"from 0 (keep every task) to {MAX_TASK_RETENTION_DAYS}."
        )
    return days


def _checkpoint_retention(value: Any) -> Any:
    from kazma_core.checkpoint_retention import MAX_RETENTION_DAYS, parse_retention_days

    days = parse_retention_days(value)
    if days is None:
        raise SettingRejected(
            "Step history retention must be a whole number of days "
            f"from 0 (keep every step) to {MAX_RETENTION_DAYS}."
        )
    return days


def _turn_timeout(value: Any) -> Any:
    # The limit every surface applies to a running turn (agent/turn_budget.py);
    # a value it cannot read would be ignored there with only a warning.
    from kazma_core.agent.turn_budget import MAX_TURN_TIMEOUT_SECONDS, parse_turn_timeout

    seconds = parse_turn_timeout(value)
    if seconds is None:
        raise SettingRejected(
            "The turn time limit is a whole number of seconds "
            f"from 0 (no limit) to {MAX_TURN_TIMEOUT_SECONDS}."
        )
    return seconds


def _turn_token_budget(value: Any) -> Any:
    # What a chat turn may spend (agent/turn_token_budget.py); a value it
    # cannot read would leave the default in force with only a warning.
    from kazma_core.agent.turn_token_budget import MAX_TURN_TOKEN_BUDGET, parse_turn_token_budget

    tokens = parse_turn_token_budget(value)
    if tokens is None:
        raise SettingRejected(
            "The turn token budget is a whole number of tokens "
            f"from 0 (no limit) to {MAX_TURN_TOKEN_BUDGET}."
        )
    return tokens


def _daily_cost_limit(value: Any) -> Any:
    from kazma_core.agent.turn_token_budget import MAX_DAILY_COST_LIMIT_USD, parse_daily_cost_limit

    usd = parse_daily_cost_limit(value)
    if usd is None:
        raise SettingRejected(
            "The daily cost limit is an amount in US dollars "
            f"from 0 (no limit) to {int(MAX_DAILY_COST_LIMIT_USD)}."
        )
    return usd


#: How many models the owner may price (a list a person keeps by hand).
MAX_OWNER_PRICES = 500


def _model_details(value: Any) -> dict[str, dict[str, Any]]:
    """``models.details``, whole: at most :data:`MAX_OWNER_PRICES` models,
    each entry valid (:func:`model_details_entries`)."""
    entries = model_details_entries(value)
    if len(entries) > MAX_OWNER_PRICES:
        raise SettingRejected(f"At most {MAX_OWNER_PRICES} models can have details.")
    return entries


def model_details_entries(value: Any) -> dict[str, dict[str, Any]]:
    """``models.details``' entries, each checked: the owner's details for a model
    (kazma_core.model_details, providers stage 3): a context window and an
    output limit in tokens (1,024 to 100 million), whether it sees images,
    whether it uses tools, and its price per million tokens -- input and
    output together, each from 0 to ``MAX_PRICE_PER_1M`` US dollars, and a
    cached-input price if you like (2026-12-05: the price's own setting,
    ``models.prices``, is retired into this one). Refused whole, never saved
    with an entry dropped."""
    import json

    from kazma_core.model_details import PRICE_FIELDS, parse_overrides
    from kazma_core.model_prices import MAX_PRICE_PER_1M

    if isinstance(value, str):
        try:
            value = json.loads(value) if value.strip() else {}
        except ValueError as exc:
            raise SettingRejected("Model details must be a list of models and what is known about each.") from exc
    if not isinstance(value, dict):
        raise SettingRejected("Model details must be a list of models and what is known about each.")
    if len(value) > 4 * MAX_OWNER_PRICES:
        raise SettingRejected(f"At most {MAX_OWNER_PRICES} models can have details.")
    parsed = parse_overrides(value)
    out: dict[str, dict[str, Any]] = {}
    for name, entry in value.items():
        key = str(name or "").strip().lower()
        given = {k for k, v in (entry or {}).items() if v not in (None, "")} if isinstance(entry, dict) else {None}
        kept = set((parsed.get(key) or {}).keys())
        unknown = given - {"context_window", "max_output", "vision", "tools", *PRICE_FIELDS}
        too_small = any(
            isinstance((entry or {}).get(f), (int, float)) and not isinstance((entry or {}).get(f), bool)
            and 0 < float(entry[f]) < 1024 for f in ("context_window", "max_output"))
        if not key or len(key) > 200 or unknown or given != kept or too_small:
            raise SettingRejected(
                "Each model needs a name and only these, each valid: a context window and an output limit "
                "(1,024 to 100,000,000 tokens), vision and tools (true or false), and a price: input and "
                f"output together (and, if you like, cached input), each from 0 to {int(MAX_PRICE_PER_1M)} "
                f"US dollars per million tokens ({str(name)[:80]!r} has not)."
            )
        if key in parsed:
            out[key] = parsed[key]
    return out


def _retired_model_prices(value: Any) -> Any:
    """``models.prices``: retired on 2026-12-05. A model's price is set in
    Model details (``models.details``), beside the rest of what is known
    about it; the two cards disagreed. Boot and a restore move an old value
    in (kazma_core.model_details.fold_retired_prices); a write is refused,
    never stored where nothing reads it."""
    raise SettingRejected(
        "A model's price is set in Model details now (Settings -> Providers & Connectors -> Models), "
        "with the rest of what is known about the model."
    )


def _lifecycle_events(value: Any) -> Any:
    # Only events Kazma sends: a name it does not know would switch that
    # message off at the next boot without a word.
    from kazma_core.lifecycle_notifier import EVENT_NAMES, parse_lifecycle_events

    known, unknown = parse_lifecycle_events(value)
    if unknown or not isinstance(value, (list, str)):
        raise SettingRejected(
            "Server status messages are a list of: "
            f"{', '.join(EVENT_NAMES)}"
            + (f" (not {', '.join(unknown)})." if unknown else ".")
        )
    return known


def _cron_bound(key: str) -> Callable[[Any], Any]:
    """A whole number in the scheduler setting's range (kazma_core.cron.settings)."""
    def normalize(value: Any) -> Any:
        from kazma_core.cron.settings import SETTING_BOUNDS

        _default, low, high = SETTING_BOUNDS[key]
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError):
            number = None
        if number is None or not low <= number <= high:
            raise SettingRejected(f"{key} is a whole number from {low} to {high}.")
        return number

    return normalize


#: Where Kazma's alerts go (``ops_alerts._ops_channels``; Settings -> Alerts).
ALERT_ROUTES = ("telegram", "telegram-group", "discord", "slack")


def _alert_routes(value: Any) -> Any:
    # A name no route answers to would route alerts nowhere without a word.
    # Kept as written (a comma list or a list): ops_alerts reads both.
    if isinstance(value, str):
        names = [p.strip().lower() for p in value.split(",") if p.strip()]
    elif isinstance(value, (list, tuple)):
        names = [str(p).strip().lower() for p in value if str(p).strip()]
    else:
        raise SettingRejected("Alert routes are a list of: " + ", ".join(ALERT_ROUTES) + ".")
    unknown = [n for n in names if n not in ALERT_ROUTES]
    if unknown:
        raise SettingRejected("Alert routes are a list of: " + ", ".join(ALERT_ROUTES)
                              + f" (not {', '.join(unknown)}).")
    names = list(dict.fromkeys(names))
    return ",".join(names) if isinstance(value, str) else names


def _telegram_chat(value: Any) -> Any:
    # The guard's pager (Settings -> Alerts): a chat id (a group's starts -100)
    # or a public @name. A typo here is a pager that pages nobody.
    import re

    text = str(value if value is not None else "").strip()
    if not text:
        return ""  # unset: the guard falls back to swarm.group_chat_id
    if re.fullmatch(r"-?\d{1,20}", text) or re.fullmatch(r"@[A-Za-z][A-Za-z0-9_]{4,31}", text):
        return text
    raise SettingRejected("A Telegram chat is a number (like 123456789, or -100... for a group) "
                          "or a public @name.")


def _alerts_bot_choice(value: Any) -> Any:
    # Which bot sends Kazma's alerts (ops_alerts.ALERTS_BOT_KEY).
    from kazma_core.observability.ops_alerts import ALERTS_BOT_CHOICES

    text = str(value if value is not None else "").strip() or "chat_bot"
    if text not in ALERTS_BOT_CHOICES:
        raise SettingRejected("The bot that sends alerts is one of: " + ", ".join(ALERTS_BOT_CHOICES) + ".")
    return text


def _telegram_bot_token(value: Any) -> Any:
    # A Telegram bot token, as BotFather gives it: digits, a colon, 35 more.
    # A token that is not one is an alerts bot that never sends.
    import re

    from kazma_core.config_store import is_masked_secret_placeholder

    text = str(value if value is not None else "").strip()
    if not text:
        return ""
    if is_masked_secret_placeholder(text):
        raise SettingRejected("Paste the bot's token itself, not the stars that hide a saved one.")
    if not re.fullmatch(r"\d{5,15}:[A-Za-z0-9_-]{30,64}", text):
        raise SettingRejected("A Telegram bot token looks like 123456789:AA... (BotFather gives it).")
    return text


def _email_address(value: Any) -> Any:
    # Kazma Watch's email recipient (Settings -> Alerts, sent to the observer).
    from kazma_core.observability.outside_watch import valid_email

    text = str(value if value is not None else "").strip()
    if not text:
        return ""
    if not valid_email(text):
        raise SettingRejected("An email address looks like name@example.com.")
    return text


def _report_url(value: Any) -> Any:
    # Where problem reports go (kazma_core.support.problem_report): an https
    # address, or empty (reports are only saved on this machine).
    text = str(value if value is not None else "").strip()
    if not text:
        return ""
    if not text.startswith("https://") or len(text) > 300 or any(c.isspace() for c in text):
        raise SettingRejected("The inbox is an https:// address (or empty: reports are only saved here).")
    return text


def _filtered_stream_off(value: Any) -> bool:
    """The filtered stream stays off. A true value is refused."""
    if value is False or value is None:
        return False
    text = str(value).strip().lower()
    if text in ("false", "0", "off", "no", ""):
        return False
    raise SettingRejected("Filtered stream stays off.")


def _x_owner_override(_value: Any) -> Any:
    """The owner's override of the X release qualification is never written
    as a setting: only its switch (``PUT /api/x/reply/owner-override``, the
    admin's) writes it, after its confirmation (``x_api.owner_override``)."""
    raise SettingRejected("The X owner override is changed only with its switch in Settings → X, "
                          "by the administrator.")


def _strict_bool(value: Any) -> Any:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("true", "1", "on", "yes"):
        return True
    if text in ("false", "0", "off", "no", ""):
        return False
    raise SettingRejected("This setting is on or off (true or false).")


def switch_is_on(value: Any) -> bool:
    """A stored switch as its reader means it: the text ``"false"`` is off
    (``bool("false")`` is True), and a value that is no switch is off."""
    try:
        return bool(_strict_bool(value))
    except SettingRejected:
        return False


def _tenant_mode(value: Any) -> Any:
    # Retired (Spaces S1-09): memory is kept per space, and a space is how
    # memory is kept apart. An install that stored per_platform or per_user
    # before keeps it until its owner saves `shared` here (memory.config
    # .legacy_tenant_mode); nothing can choose one of them again.
    mode = str(value or "").strip().lower()
    if mode != "shared":
        raise SettingRejected(
            "Memory is kept per space now. The per-platform and per-user modes are retired: "
            "only 'shared' can be saved.")
    return mode


def _ocr_engine(value: Any) -> Any:
    # An engine the document policy cannot read would make every document
    # job refuse to run (an invalid stored policy fails closed).
    from kazma_core.documents.config import OCR_ENGINES, ocr_engine_choice

    try:
        return ocr_engine_choice(value)
    except ValueError:
        raise SettingRejected(f"The OCR engine is one of: {', '.join(OCR_ENGINES)}.") from None


def _embedding_key_env(value: Any) -> str:
    """A variable's name, and not one of Kazma's own (FA-126): the embedder
    sends that variable's value to the embedding endpoint."""
    from kazma_core.memory.embedder import API_KEY_ENV_KEY, embedding_key_env_allowed

    name = str(value or "").strip()
    if name and not embedding_key_env_allowed(name):
        raise SettingRejected(
            f"{API_KEY_ENV_KEY} must name the variable that holds the embedding key, "
            "not one of Kazma's own KAZMA_ variables."
        )
    return name


#: The languages Kazma's prompts and interface catalog are written in
#: (``kazma_ui.i18n.SUPPORTED_LANGUAGES``, held equal by a test).
AGENT_LANGUAGES = frozenset({"ar", "en"})


def _task_budget_validator(key: str):
    """Validate an ``agent.task_budget.<preset>.<field>`` value."""
    from kazma_core.agent.task_runtime_config import parse_budget_value

    def _validate(value: Any) -> int | float:
        try:
            return parse_budget_value(key, value)
        except ValueError as exc:
            raise SettingRejected(str(exc)) from None

    return _validate


def _agent_language(value: Any) -> str:
    """``agent.language``: a language Kazma speaks (2026-11, FA-251: "xx" was
    stored, Settings showed it, and the prompt fell back to English)."""
    text = str(value or "").strip().lower()
    if text not in AGENT_LANGUAGES:
        raise SettingRejected(f"agent.language must be one of {sorted(AGENT_LANGUAGES)}")
    return text


def _chat_reasoning(value: Any) -> str:
    """``agent.chat_reasoning``: one of the levels the chat's model calls send
    (``agent/chat_reasoning.LEVELS``; 2026-11, roadmap theme 7)."""
    from kazma_core.agent.chat_reasoning import LEVELS, parse_level

    level = parse_level(value)
    if level is None:
        raise SettingRejected(f"agent.chat_reasoning must be one of {list(LEVELS)}")
    return level


def _show_thinking(value: Any) -> bool:
    """``agent.show_thinking``: on or off (``agent/show_thinking.py``; the
    owner's request of 2026-11-25)."""
    from kazma_core.agent.show_thinking import parse_show

    shown = parse_show(value)
    if shown is None:
        raise SettingRejected("agent.show_thinking is on or off (true or false).")
    return shown


def _container_engine(value: Any) -> str:
    """``containers.engine``: ``kazma`` (Kazma's own engine), ``desktop``
    (Docker Desktop) or ``""`` (no choice: the docker CLI's current context).
    A choice whose engine this machine does not have is refused, never
    stored to be ignored (2026-11-12, ``kazma_core/container_engine.py``)."""
    from kazma_core.docker_cli import ENGINE_CHOICES, engine_installed

    text = str(value if value is not None else "").strip().lower()
    if text not in ("", *ENGINE_CHOICES):
        raise SettingRejected(f"containers.engine must be one of {['', *ENGINE_CHOICES]}")
    if text and not engine_installed(text):
        raise SettingRejected(
            "Kazma's container engine is not set up on this machine (kazma setup engine)"
            if text == "kazma" else "Docker Desktop is not set up on this machine")
    return text


def _knowledge_pages(value: Any) -> int:
    from kazma_core.stores.knowledge_ingest import KB_PAGE_CEILING

    if type(value) is not int or not 1 <= value <= KB_PAGE_CEILING:
        raise SettingRejected(f"knowledge.max_pages must be an integer from 1 to {KB_PAGE_CEILING}")
    return value


def _max_iterations(value: Any) -> int:
    """``agent.max_iterations``: the range the runtime clamps to (FA-251:
    -7 and 999999 were stored, and the turn silently used 5 or 100)."""
    number = _shipped_type_value("agent.max_iterations", value, int)
    if not 5 <= number <= 100:
        raise SettingRejected("agent.max_iterations must be 5-100")
    return number


def _offsite_keep(value: Any) -> int:
    """``backups.offsite.keep``: a whole number, 0 keeps every offsite copy.

    Refused rather than read as the default (the reader's forgiving rule,
    :func:`kazma_core.backup.universal.offsite_keep`, is for a row already
    stored): a form that sends -1 or "seven" must hear it was not saved."""
    from kazma_core.backup.universal import OFFSITE_KEEP_KEY

    number = _shipped_type_value(OFFSITE_KEEP_KEY, value, int)
    if number < 0:
        raise SettingRejected(f"{OFFSITE_KEEP_KEY} must be 0 (keep every copy) or more")
    return number


def _folder_keep(value: Any) -> int:
    """``backups.folder.keep``: a whole number, 0 keeps every copy in the
    backup folder (``backup.folder_copy``); refused, never read as the
    default, so a form that sends -1 hears it was not saved."""
    from kazma_core.backup.folder_copy import KEEP_KEY

    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise SettingRejected(f"{KEEP_KEY} must be a whole number") from None
    if isinstance(value, bool) or number < 0:
        raise SettingRejected(f"{KEEP_KEY} must be 0 (keep every copy) or more")
    return number


def _folder_path(value: Any) -> str:
    """``backups.folder.path``: empty (no folder), or a folder
    ``folder_copy.path_problem`` finds nothing wrong with. Every code it
    answers refuses the save: a code without its own sentence here is refused
    with the code (2026-11-21: the save named two codes and kept a path the
    Test refused with any other)."""
    from kazma_core.backup.folder_copy import PATH_KEY, path_problem

    text = str(value or "").strip()
    if not text:
        return ""
    problem = path_problem(text)
    if problem is None:
        return text
    reasons = {
        "relative": "must be a full path (a drive or a share), not a relative one",
        "device": "must be a folder (a drive letter or \\\\server\\share), not a device path",
        "inside_data": "must not be inside Kazma's data folder: it would not survive that disk",
    }
    raise SettingRejected(f"{PATH_KEY} {reasons.get(problem, f'cannot be used ({problem})')}")


def _projects_folder(value: Any) -> str:
    """``workspace.home``: empty (the default, ``~/kazma-workspace``), or a
    folder ``projects_folder.path_problem`` finds nothing wrong with: never
    inside Kazma's own install, never holding it, never its data folder
    (2026-12-01: the live workspace was the install folder, and Kazma edited
    its own running code). The refusal is said with its reason."""
    from kazma_core.workspace.projects_folder import SETTING_KEY, path_problem, problem_words

    text = str(value or "").strip()
    if not text:
        return ""
    problem = path_problem(text)
    if problem is None:
        return str(Path(text).expanduser().resolve())
    raise SettingRejected(f"{SETTING_KEY} cannot be {text}: {problem_words(problem)}")


def _nav_menus(value: Any) -> dict[str, Any]:
    """Every account's side menu (``kazma_ui.nav_menu``, the owner's request
    of 2026-11-19): ``{account id: layout}``, each layout in the menu's own
    shape (its groups, the items it names, Settings never hidden)."""
    try:
        from kazma_ui.nav_menu import LayoutRejected, normalize_menus
    except ImportError:
        raise SettingRejected("The side menu is the web interface's: it is not installed here.") from None
    try:
        return normalize_menus(value)
    except LayoutRejected as exc:
        raise SettingRejected(str(exc)) from None


def shipped_values() -> dict[str, Any]:
    """Every setting ``kazma.yaml`` ships, dotted key -> value (blocking: a
    parse cached by the files' version)."""
    from kazma_core.config_loader import install_yaml_section
    from kazma_core.config_store import shipped_settings

    return {key: value for key, value, _category in shipped_settings(install_yaml_section())}


_TRUE = frozenset({"true", "1", "yes", "on"})
_FALSE = frozenset({"false", "0", "no", "off"})


def _shipped_type_value(key: str, value: Any, kind: type) -> Any:
    """*value* as the type ``kazma.yaml`` ships *key* with: a switch, a whole
    number or a number, from the value itself or its text (a form sends
    "30"). Anything else is refused (FA-251: a key with no rule took any
    value on every path)."""
    if kind is bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in (0, 1):
            return bool(value)
        text = str(value).strip().lower() if isinstance(value, str) else None
        if text in _TRUE:
            return True
        if text in _FALSE:
            return False
        raise SettingRejected(f"{key} is a switch: true or false")
    if isinstance(value, bool):
        raise SettingRejected(f"{key} is a number, not a switch")
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip()):
        try:
            number = float(str(value).strip()) if isinstance(value, str) else float(value)
        except ValueError:
            raise SettingRejected(f"{key} is a number") from None
        if kind is int:
            if not number.is_integer():
                raise SettingRejected(f"{key} is a whole number")
            return int(number)
        return number
    raise SettingRejected(f"{key} is a number")


def _shipped_type_rule(name: str) -> Callable[[Any], Any] | None:
    """The type rule of a number or switch ``kazma.yaml`` ships, or None."""
    shipped = shipped_values().get(name)
    kind = (bool if isinstance(shipped, bool) else int if isinstance(shipped, int)
            else float if isinstance(shipped, float) else None)
    if kind is None:
        return None

    def check(value: Any) -> Any:
        if value is None or value == "":
            return value  # unset: the runtime's default
        return _shipped_type_value(name, value, kind)

    return check


@functools.cache
def _rules() -> dict[str, tuple[Callable[[Any], Any], str | None]]:
    """key -> (normalize, category the key is stored under or None).

    Built on first use: the key names are the owning modules' own constants,
    and importing those modules here at import time would load the swarm
    package for every settings read."""
    from kazma_core.agent.chat_reasoning import CHAT_REASONING_KEY
    from kazma_core.agent.show_thinking import SHOW_THINKING_KEY
    from kazma_core.agent.task_runtime_config import (
        APPROVAL_WAIT_HOURS_KEY,
        BUDGET_KEYS,
        TASK_RUNTIME_ENABLED_KEY,
        parse_approval_wait_hours,
    )
    from kazma_core.agent.turn_budget import TURN_TIMEOUT_KEY
    from kazma_core.agent.turn_token_budget import DAILY_COST_LIMIT_KEY, TURN_TOKEN_BUDGET_KEY
    from kazma_core.backup.encrypted_cloud import ENABLED_KEY as ENCRYPTED_CLOUD_KEY
    from kazma_core.backup.restic_repo import PASSWORD_OFFSITE_ACK_KEY
    from kazma_core.backup.folder_copy import ENABLED_KEY as FOLDER_ENABLED_KEY
    from kazma_core.backup.folder_copy import KEEP_KEY as FOLDER_KEEP_KEY
    from kazma_core.backup.folder_copy import PATH_KEY as FOLDER_PATH_KEY
    from kazma_core.backup.universal import OFFSITE_KEEP_KEY
    from kazma_core.checkpoint_retention import RETENTION_KEY
    from kazma_core.cron.settings import FIRE_WITHOUT_HITL_KEY, SETTING_BOUNDS
    from kazma_core.docker_cli import ENGINE_KEY
    from kazma_core.x_api.capabilities import CAPABILITIES_KEY
    from kazma_core.x_api.editorial import EDITORIAL_KEY
    from kazma_core.x_api.jobs import JOBS_KEY
    from kazma_core.x_api.owner_override import OVERRIDE_KEY as X_OWNER_OVERRIDE_KEY
    from kazma_core.x_api.filtered_stream import FILTERED_STREAM_KEY
    from kazma_core.x_api.governance import CONTROL_KEY
    from kazma_core.documents.config import OCR_ENGINE_KEY
    from kazma_core.lifecycle_notifier import EVENTS_KEY
    from kazma_core.memory.config import RELEARN_EMPTIED_FACTS_KEY, TENANT_MODE_KEY
    from kazma_core.stores.knowledge_ingest import KB_MAX_PAGES_KEY
    from kazma_core.memory.embedder import API_KEY_ENV_KEY
    from kazma_core.model_details import OVERRIDES_KEY as MODEL_DETAILS_KEY
    from kazma_core.model_details import RETIRED_PRICES_KEY
    from kazma_core.observability.ops_alerts import (
        ALERTS_BOT_CHAT_KEY,
        ALERTS_BOT_KEY,
        ALERTS_BOT_TOKEN_KEY,
        NOTICES_TO_CHATS_KEY,
    )
    from kazma_core.observability.outside_watch import EMAIL_TO_KEY
    from kazma_core.runs.runbooks import RUNBOOKS_KEY, validate_runbooks
    from kazma_core.safety.install_edits import INSTALL_EDITS_KEY
    from kazma_core.security.low_integrity import TOOL_INTEGRITY_KEY
    from kazma_core.a2a_protocol import ENABLED_KEY as A2A_ENABLED_KEY
    from kazma_core.support.problem_report import REPORT_URL_KEY
    from kazma_core.workspace.projects_folder import SETTING_KEY as PROJECTS_FOLDER_KEY
    from kazma_core.swarm.task_store import TASK_RETENTION_KEY

    return {
        "connectors.x.entitlements": (_x_entitlements, "connectors"),
        CAPABILITIES_KEY: (_x_capabilities, "connectors"),
        CONTROL_KEY: (_x_governance, "connectors"),
        EDITORIAL_KEY: (_x_editorial, "connectors"),
        JOBS_KEY: (_x_jobs, "connectors"),
        # Written only by its own switch, never as a setting (x_api.owner_override).
        X_OWNER_OVERRIDE_KEY: (_x_owner_override, "connectors"),
        FILTERED_STREAM_KEY: (_filtered_stream_off, "connectors"),
        API_KEY_ENV_KEY: (_embedding_key_env, "embedding"),
        OCR_ENGINE_KEY: (_ocr_engine, "documents"),
        "cron.timezone": (_timezone, None),
        # The scheduler's bounds (Scheduled audit SCH-E06, E14, S05).
        **{key: (_cron_bound(key), None) for key in SETTING_BOUNDS},
        FIRE_WITHOUT_HITL_KEY: (_strict_bool, None),
        INSTALL_EDITS_KEY: (_strict_bool, "safety"),
        # Tools at Windows' Low integrity level (security.low_integrity).
        TOOL_INTEGRITY_KEY: (_strict_bool, "security"),
        TENANT_MODE_KEY: (_tenant_mode, "memory"),
        RELEARN_EMPTIED_FACTS_KEY: (_strict_bool, "memory"),
        TASK_RETENTION_KEY: (_task_retention, "swarm"),
        KB_MAX_PAGES_KEY: (_knowledge_pages, "knowledge"),
        RETENTION_KEY: (_checkpoint_retention, "system"),
        TURN_TIMEOUT_KEY: (_turn_timeout, "agent"),
        TURN_TOKEN_BUDGET_KEY: (_turn_token_budget, "agent"),
        DAILY_COST_LIMIT_KEY: (_daily_cost_limit, "agent"),
        CHAT_REASONING_KEY: (_chat_reasoning, "agent"),
        SHOW_THINKING_KEY: (_show_thinking, "agent"),
        TASK_RUNTIME_ENABLED_KEY: (_strict_bool, "agent"),
        APPROVAL_WAIT_HOURS_KEY: (parse_approval_wait_hours, "agent"),
        **{key: (_task_budget_validator(key), "agent") for key in BUDGET_KEYS},
        ENGINE_KEY: (_container_engine, "containers"),
        EVENTS_KEY: (_lifecycle_events, "notifications"),
        # Settings -> Alerts (the unified alerts plan, Stage 3).
        "notifications.ops.channels": (_alert_routes, "notifications"),
        NOTICES_TO_CHATS_KEY: (_strict_bool, "notifications"),
        EMAIL_TO_KEY: (_email_address, "notifications"),
        "guard.telegram.chat_id": (_telegram_chat, "guard"),
        # The group the "Telegram (group)" route sends Kazma's alerts to
        # (ops_alerts.ALERTS_GROUP_KEY).
        "notifications.ops.telegram_group_chat": (_telegram_chat, "notifications"),
        # The separate alerts bot (ops_alerts.ALERTS_BOT_*): which bot sends,
        # its token (a secret: the vault) and its chat.
        ALERTS_BOT_KEY: (_alerts_bot_choice, "notifications"),
        ALERTS_BOT_TOKEN_KEY: (_telegram_bot_token, "notifications"),
        ALERTS_BOT_CHAT_KEY: (_telegram_chat, "notifications"),
        RUNBOOKS_KEY: (validate_runbooks, None),
        "agent.language": (_agent_language, "agent"),
        "agent.max_iterations": (_max_iterations, "agent"),
        RETIRED_PRICES_KEY: (_retired_model_prices, "models"),
        MODEL_DETAILS_KEY: (_model_details, "models"),
        OFFSITE_KEEP_KEY: (_offsite_keep, "backups"),
        # The backup folder on this computer (backup.folder_copy).
        FOLDER_ENABLED_KEY: (_strict_bool, "backups"),
        FOLDER_PATH_KEY: (_folder_path, "backups"),
        FOLDER_KEEP_KEY: (_folder_keep, "backups"),
        # The encrypted cloud copy (backup.encrypted_cloud): a yes or no; the
        # route refuses switching it on without a bucket, restic or a passphrase.
        ENCRYPTED_CLOUD_KEY: (_strict_bool, "backups"),
        # The owner's answer that the backup passphrase is kept off this machine.
        PASSWORD_OFFSITE_ACK_KEY: (_strict_bool, "backups"),
        REPORT_URL_KEY: (_report_url, "support"),
        A2A_ENABLED_KEY: (_strict_bool, "a2a"),
        # Kazma's projects folder (workspace.projects_folder).
        PROJECTS_FOLDER_KEY: (_projects_folder, "workspace"),
        # Each account's side menu (kazma_ui.nav_menu.NAV_MENU_KEY).
        "ui.nav_menu": (_nav_menus, "ui"),
    }


def _import_leaf_keys() -> set[str]:
    """Settings whose values cannot be reconstructed from child rows.
    A new validation rule is a leaf unless it validates a mapping."""
    from kazma_core.runs.runbooks import validate_runbooks
    from kazma_core.safety.deployment_policy import (
        CONTAINER_REQUIRED_KEY, DOCUMENT_WORKER_ISOLATION_KEY, WORKSPACE_ROOTS_KEY,
    )

    mappings = {_x_entitlements, _x_capabilities, _x_governance, _x_editorial, _x_jobs,
                _model_details, _nav_menus, validate_runbooks}
    rules = _rules()
    leaves = {name for name, (check, _) in rules.items() if check not in mappings}
    leaves.update((CONTAINER_REQUIRED_KEY, DOCUMENT_WORKER_ISOLATION_KEY, WORKSPACE_ROOTS_KEY))
    leaves.update(name for name, value in shipped_values().items()
                  if name not in rules and isinstance(value, (str, int, float)))
    return leaves


def import_leaves(data: Any) -> list[tuple[str, Any, str]]:
    """Flatten YAML sections, stopping at declared values even for an
    empty mapping. A dotted key supplied directly is checked at write time."""
    leaves = _import_leaf_keys()
    items = []

    def flatten(section, prefix):
        for key, value in section.items():
            full = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(value, dict) and base_key(full) not in leaves:
                flatten(value, full)
            else:
                items.append((full, value, prefix.split(".")[0] if prefix else "general"))

    if isinstance(data, dict):
        flatten(data, "")
    return items


def _invalid_mapping(key: str, value: Any, leaves: set[str], longest: int) -> str | None:
    """Report the declared setting, retaining any tenant prefix.
    Bound the search by our keys even for deeply dotted input."""
    name = base_key(key)
    if isinstance(value, dict) and name in leaves:
        return key
    prefix = name[:longest + 1]
    while "." in prefix:
        prefix = prefix.rpartition(".")[0]
        if prefix in leaves:
            return key.removesuffix(name) + prefix
    return None


def validate_import_rows(items: list[tuple[str, Any, str]], refused: Callable[[str], object]):
    """Apply the Settings rules before the single import write. Retain
    migration rows of other classes intact and never report their values."""
    from kazma_core.settings_restore import SETTING, classify

    accepted = []
    leaves = _import_leaf_keys()
    longest = max(map(len, leaves), default=0)
    for key, value, category in items:
        if classify(key) == SETTING:
            parent = _invalid_mapping(key, value, leaves, longest)
            if parent is not None:
                refused(parent)
                continue
            try:
                value, _ = validate_setting(key, value)
            except SettingRejected:
                refused(key)
                continue
        accepted.append((key, value, category))
    return accepted


def validate_setting(key: str, value: Any) -> tuple[Any, str | None]:
    """``(value to store, category to store it under or None)``.

    Raises :class:`SettingRejected` for a value the setting cannot hold. A
    key with no rule passes unchanged."""
    from kazma_core.safety.deployment_policy import (
        CONTAINER_REQUIRED_KEY,
        DOCUMENT_WORKER_ISOLATION_KEY,
        WORKSPACE_ROOTS_KEY,
        normalize_container_required,
        normalize_document_worker_isolation,
        normalize_workspace_roots,
    )

    name = base_key(key)
    from kazma_core.x_api.owner_override import OVERRIDE_KEY as X_OWNER_OVERRIDE_KEY

    # Its fields too: a row under the key is read back as part of it.
    if name.startswith(X_OWNER_OVERRIDE_KEY + "."):
        _x_owner_override(value)
    try:
        if name == WORKSPACE_ROOTS_KEY:
            return normalize_workspace_roots(value), "security"
        if name == CONTAINER_REQUIRED_KEY:
            required = normalize_container_required(value)
            # The cloud profile (Spaces S4-08): code runs only in containers
            # on a public install, and no write turns that off while it is on.
            from kazma_core.security.cloud_profile import container_requirement_refusal

            refused = container_requirement_refusal(required)
            if refused:
                raise ValueError(refused)
            return required, "security"
        if name == DOCUMENT_WORKER_ISOLATION_KEY:
            return normalize_document_worker_isolation(value), "security"
        # A parent mapping save or backup restore must enforce the same rules.
        if name in ("security", "security.execution") and isinstance(value, dict):
            return {child: validate_setting(name + "." + child, item)[0]
                    for child, item in value.items()}, "security"
        if name == "knowledge" and isinstance(value, dict) and "max_pages" in value:
            return {**value, "max_pages": _knowledge_pages(value["max_pages"])}, "knowledge"
        if name == "memory" and isinstance(value, dict) and "tenant_mode" in value:
            return {**value, "tenant_mode": _tenant_mode(value["tenant_mode"])}, "memory"
        if name == "documents.ocr" and isinstance(value, dict) and "engine" in value:
            return {**value, "engine": _ocr_engine(value["engine"])}, "documents"
        if (name == "documents" and isinstance(value, dict) and isinstance(value.get("ocr"), dict)
                and "engine" in value["ocr"]):
            ocr = {**value["ocr"], "engine": _ocr_engine(value["ocr"]["engine"])}
            return {**value, "ocr": ocr}, "documents"
    except ValueError as exc:
        raise SettingRejected(str(exc)) from None
    rule = _rules().get(name)
    if rule is None:
        typed = _shipped_type_rule(name)
        return (value if typed is None else typed(value)), None
    normalize, category = rule
    return normalize(value), category
