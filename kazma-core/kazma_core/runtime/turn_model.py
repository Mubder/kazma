"""Per-turn model pin — does not mutate the process-wide ModelRegistry.

Chat mouths send ``model`` on each SSE/WS turn. That used to call
``ensure_active_model``, which rewrote ``registry.active_model`` (and the
bound agent LLM) for every concurrent season. Two seasons on different
models would clobber each other.

Pin a ContextVar instead. ``ModelRegistry.get_client()`` and the supervisor
honor it as a one-off override; Settings / ``switch_active_model`` remain
the only process-wide switch.

Beside the pin, the model that ANSWERED the turn's latest call
(:func:`bind_answered_model`): the tool worker binds the state's
``last_model`` -- the name the provider returned, which the reply's footer
shows -- for the tools it runs, so a tool that tells the turn which model it
is on (:mod:`kazma_core.runtime.running_model`) names the model whose call
asked for it, never the install's default.
"""

from __future__ import annotations

from contextvars import ContextVar, Token

__all__ = [
    "answered_turn_model",
    "bind_answered_model",
    "current_turn_model",
    "pin_turn_model",
    "reset_answered_model",
    "reset_turn_model",
]

_turn_model: ContextVar[str | None] = ContextVar("kazma_turn_model", default=None)
_answered_model: ContextVar[str | None] = ContextVar("kazma_turn_answered_model", default=None)


def current_turn_model() -> str | None:
    """Return the model pinned for this async task, or None."""
    try:
        raw = _turn_model.get()
    except LookupError:
        return None
    clean = (raw or "").strip()
    return clean or None


def pin_turn_model(model: str | None):
    """Sync pin for SSE/WS turns. Returns a reset token or None."""
    clean = (model or "").strip()
    if not clean:
        return None
    return _turn_model.set(clean)


def reset_turn_model(token) -> None:
    if token is None:
        return
    try:
        _turn_model.reset(token)
    except Exception:
        pass


def answered_turn_model() -> str | None:
    """The model that answered this turn's latest call, as the provider named
    it (the footer's model), or None outside a tool the worker runs."""
    clean = (_answered_model.get() or "").strip()
    return clean or None


def bind_answered_model(model: str | None) -> Token[str | None]:
    """Bind *model* (the state's ``last_model``) for the tools about to run.
    Always returns a token, so the caller resets what it bound: an empty
    value binds None and hides an outer binding."""
    clean = str(model or "").strip()
    return _answered_model.set(clean or None)


def reset_answered_model(token: Token[str | None] | None) -> None:
    """Undo :func:`bind_answered_model`. A token from another context (a
    tool batch the graph moved to another task) is the caller's to keep."""
    if token is None:
        return
    try:
        _answered_model.reset(token)
    except ValueError:  # made in another context: that context ends with it
        pass
