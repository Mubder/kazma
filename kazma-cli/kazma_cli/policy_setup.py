"""``kazma setup policy``: the install's workspace roots and its strict
container profile.

Both are security settings (``security.workspace_roots`` and
``security.execution.container_required``,
:mod:`kazma_core.safety.deployment_policy`). Since 2 Dec 2026 no generic
settings save writes a ``security.*`` key, in any mode (the review of the
Low-integrity trial: a request that reached Kazma's API could turn a
protection off; with Spaces on they were refused already). The operator sets
them here, on the machine, through the one check every write of them passes
(``settings_validation.validate_setting``: existing absolute folders; on a
public install the container profile stays on).

* ``kazma setup policy``: shows both.
* ``--workspace-root FOLDER`` (repeat it for more): the roots workspaces must
  be inside, replacing the saved list.
* ``--container-required on|off``: code and documents only in containers.

Both changes are saved together or not at all. The server reads them within
its settings cache's time (15 s).
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

__all__ = ["add_policy_parser", "run"]

_ON_OFF = {"on": True, "off": False}


def add_policy_parser(sub) -> None:
    parser = sub.add_parser("policy", help="the install's workspace roots and its strict container profile "
                                           "(security settings that no Settings save writes)")
    parser.add_argument("--workspace-root", action="append", metavar="FOLDER", dest="workspace_roots",
                        help="an existing absolute folder every workspace must be inside; repeat it for "
                             "more (replaces the saved list)")
    parser.add_argument("--container-required", choices=sorted(_ON_OFF),
                        help="on: code and documents run only in containers")


def _say(text: str = "") -> None:
    print(text, flush=True)


def _show() -> int:
    from kazma_core.safety.deployment_policy import (
        CONTAINER_REQUIRED_KEY,
        WORKSPACE_ROOTS_KEY,
        configured_workspace_roots,
        container_required,
        policy_read_failures,
    )

    try:
        roots = configured_workspace_roots()
        required = container_required()
    except policy_read_failures() as exc:
        _say(f"The policies could not be read ({type(exc).__name__}). Until they can, Kazma refuses "
             "what they would decide.")
        return 1
    _say(f"{WORKSPACE_ROOTS_KEY}: " + (", ".join(str(root) for root in roots) if roots else "not set"))
    _say(f"{CONTAINER_REQUIRED_KEY}: {'on' if required else 'off'}")
    return 0


def run(options) -> int:
    """Check each change with ``validate_setting``, save them together,
    then show both policies. 2 when a value is refused (nothing saved), 1
    when the store cannot be written or read."""
    from kazma_core.config_store import get_config_store
    from kazma_core.safety.deployment_policy import (
        CONTAINER_REQUIRED_KEY,
        WORKSPACE_ROOTS_KEY,
        policy_read_failures,
    )
    from kazma_core.settings_validation import SettingRejected, validate_setting

    asked: list[tuple[str, object]] = []
    if options.workspace_roots:
        asked.append((WORKSPACE_ROOTS_KEY, list(options.workspace_roots)))
    if options.container_required:
        asked.append((CONTAINER_REQUIRED_KEY, _ON_OFF[options.container_required]))
    items: list[tuple[str, object, str]] = []
    for key, value in asked:
        try:
            checked, category = validate_setting(key, value)
        except SettingRejected as exc:
            _say(f"Nothing was saved: {key} cannot be {value!r}: {exc}")
            return 2
        items.append((key, checked, category or "security"))
    if items:
        try:
            saved = get_config_store().batch_set(items)
        except policy_read_failures() as exc:
            _say(f"Nothing was saved: the settings store could not be written ({type(exc).__name__}).")
            return 1
        if saved != len(items):
            from kazma_core.english_count import count_noun

            _say(f"The settings store saved {saved} of {count_noun(len(items), 'change')}; read them below.")
            _show()
            return 1
        logger.info("[policy] saved %s", ", ".join(key for key, _value, _category in items))
        _say("Saved. Kazma's server reads it within 15 seconds.")
    return _show()
