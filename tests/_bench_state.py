"""What a benchmark test can leave behind in the test process, and the
check that no test does (testing-1).

The benchmark scripts hold process-wide state: ``longmemeval_bench.SPEND``
(the run's one spend cap, which ``open_spend_cap`` re-initialises in place),
``bench_spend``'s process guard and request shapers, and httpx's own
transports (the guard and ``keep_tool_rounds`` patch them). A test that
calls a capped command's ``main`` on the real ``SPEND`` left it with a stop,
and a later test's turn harness, whose stand-in reader no cap can hold, was
refused every turn (the batch's pre-push, 2 Dec: three tests of
``test_longmemeval_turn.py`` failed after ``test_bench_spend_fourth_review.py``
and ``test_bench_spend_vertex_key.py`` in one process).

``tests/conftest.py`` reads :func:`snapshot` before each test's setup and
after its teardown (every fixture undone, ``monkeypatch`` included). A
change is a leak: :func:`leaks` names it, :func:`restore` puts the state
back so no later test inherits it, and the test fails. A test that needs
its own cap monkeypatches ``longmemeval_bench.SPEND`` with a fresh
``SpendCap``.
"""

from __future__ import annotations

import sys
from typing import Any

#: A spend cap as a fresh one is (``SpendCap()``): no stop, nothing spent.
_FRESH = {"stop": None, "usd": 0.0, "calls": 0, "reserved": 0.0, "refused": 0, "refused_other": 0, "overruns": 0}


def _spend_state(spend: Any) -> dict[str, Any]:
    return {key: getattr(spend, key, default) for key, default in _FRESH.items()}


def snapshot() -> dict[str, Any]:
    """The process's benchmark state now."""
    import httpx

    lme = sys.modules.get("longmemeval_bench")
    guard = sys.modules.get("bench_spend")
    spend = getattr(lme, "SPEND", None) if lme is not None else None
    return {
        "spend_object": spend,
        "spend": _spend_state(spend) if spend is not None else None,
        "guard_installed": bool(guard is not None and guard._GUARD.get("installed") is not None),
        "shapers": tuple(sorted(getattr(guard, "_SHAPERS", {}) or {})) if guard is not None else (),
        "transports": (httpx.HTTPTransport.handle_request, httpx.AsyncHTTPTransport.handle_async_request),
    }


def leaks(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """What changed between *before* and *after* (none when nothing did)."""
    out = []
    if after["spend"] is not None:
        expected = before["spend"] if before["spend"] is not None else _FRESH
        if before["spend_object"] is not None and after["spend_object"] is not before["spend_object"]:
            out.append("longmemeval_bench.SPEND was replaced and not put back")
        elif after["spend"] != expected:
            changed = {k: after["spend"][k] for k in after["spend"] if after["spend"][k] != expected.get(k)}
            out.append(f"longmemeval_bench.SPEND was changed ({changed}): monkeypatch it with a fresh SpendCap "
                       "before calling a capped command")
    if after["guard_installed"] and not before["guard_installed"]:
        out.append("bench_spend's process guard was left installed")
    if after["shapers"] != before["shapers"]:
        out.append(f"bench_spend's request shapers changed ({before['shapers']} -> {after['shapers']})")
    if after["transports"] != before["transports"]:
        out.append("httpx's transports were left patched")
    return out


def restore(before: dict[str, Any]) -> None:
    """Put the benchmark state back as *before* was."""
    import httpx

    lme = sys.modules.get("longmemeval_bench")
    guard = sys.modules.get("bench_spend")
    if guard is not None:
        if not before["guard_installed"]:
            guard.unguard_process()
        shapers = getattr(guard, "_SHAPERS", None)
        if isinstance(shapers, dict):
            for name in [n for n in shapers if n not in before["shapers"]]:
                shapers.pop(name, None)
    httpx.HTTPTransport.handle_request, httpx.AsyncHTTPTransport.handle_async_request = (  # type: ignore[method-assign]
        before["transports"])
    if lme is not None:
        if before["spend_object"] is not None:
            lme.SPEND = before["spend_object"]
        spend = lme.SPEND
        state = before["spend"] if before["spend"] is not None else _FRESH
        spend.__init__(state["stop"])
        for key, value in state.items():
            if key != "stop":
                setattr(spend, key, value)
