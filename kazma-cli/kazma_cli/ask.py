"""CLI wrapper for ``kazma ask`` / ``kazma acp``."""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

from kazma_core.cli.ask import (
    apply_repl_line,
    ask_help_text,
    parse_ask_argv,
    run_acp_stdio,
    run_ask,
)


def _hitl_decide_tty(payload: dict[str, Any], *, stdin_consumed: bool) -> dict[str, Any]:
    """TTY y/N (or a = allow this tool for this chat). Not a TTY / stdin
    already consumed → deny.

    "a" grants only the tool asked about, for this chat
    (``kazma_core.cli.ask._grant_asked_tools``); it used to be "a=always" and
    turned on YOLO for the whole thread (audit 2026-10-26 AUD-107). An
    always-ask tool (``always_ask``: X writes) is offered y/N only.
    """
    from kazma_core.safety.card_notes import forget_fingerprints, forget_shown, note_lines

    tool = payload.get("tool") or "danger tool"
    msg = str(payload.get("message") or f"Approve {tool}?").strip()
    print(f"\n[HITL] {msg}", file=sys.stderr)
    # The card's notes, as every surface shows them: a forget by text lists
    # every form it forgets, or there are too many to show and it is denied.
    lang = str(payload.get("card_lang") or "")
    for line in note_lines(payload.get("card_notes"), lang):
        print(f"[HITL] {line}", file=sys.stderr)
    shown = forget_shown(payload, lang)
    if forget_fingerprints(payload) and not shown:
        print("[HITL] denied: too many forms to show here; narrow the request.", file=sys.stderr)
        return {"approved": False}
    if stdin_consumed or not sys.stdin.isatty():
        print(
            "[HITL] denied (no TTY). Pass --yolo to allow danger tools.",
            file=sys.stderr,
        )
        return {"approved": False}
    one_time = bool(payload.get("always_ask"))
    choices = "[y/N]" if one_time else f"[y/N/a=allow {tool} for this chat]"
    try:
        print(f"Allow this once? {choices} ", end="", file=sys.stderr, flush=True)
        ans = sys.stdin.readline().strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("", file=sys.stderr)
        return {"approved": False}
    # What it showed of a forget by text's forms (none: no such card).
    seen = {"forget_shown": shown} if shown else {}
    if ans in ("y", "yes"):
        return {"approved": True, **seen}
    if ans in ("a", "always") and not one_time:
        return {"approved": True, "always": True, **seen}
    return {"approved": False}


def _print_tool_line(ev: dict[str, Any]) -> None:
    tool = ev.get("tool") or "tool"
    if ev.get("event") == "tool_start":
        print(f"→ {tool}", file=sys.stderr, flush=True)
        return
    mark = "ok" if ev.get("ok") else "fail"
    print(f"{mark} {tool}", file=sys.stderr, flush=True)


def run(argv: list[str]) -> int:
    """Entry for ``kazma ask`` / ``kazma acp``. Returns process exit code."""
    try:
        opts = parse_ask_argv(argv)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        print(ask_help_text(), file=sys.stderr)
        return 2
    if opts.help:
        print(ask_help_text())
        return 0
    if opts.acp:
        return asyncio.run(run_acp_stdio(yolo=opts.yolo, workspace=opts.workspace, space=opts.space))

    prompt = opts.prompt
    stdin_consumed = False
    if prompt == "-" or (not prompt and not sys.stdin.isatty()):
        prompt = sys.stdin.read()
        opts.prompt = prompt
        stdin_consumed = True
    if not (prompt or "").strip():
        if sys.stdin.isatty():
            return _run_repl(opts)
        print(ask_help_text(), file=sys.stderr)
        return 2

    printed_tokens = False

    def on_event(ev: dict[str, Any]) -> None:
        nonlocal printed_tokens
        if opts.json_out:
            print(json.dumps(ev, ensure_ascii=False), flush=True)
            if ev.get("event") == "token" and ev.get("text"):
                printed_tokens = True
            return
        kind = ev.get("event")
        if kind == "token" and ev.get("text"):
            sys.stdout.write(str(ev["text"]))
            sys.stdout.flush()
            printed_tokens = True
        elif kind in ("tool_start", "tool_end"):
            _print_tool_line(ev)
        elif kind == "plan" and ev.get("text"):
            print(str(ev["text"]), flush=True)
        elif kind == "error" and ev.get("text"):
            print(str(ev["text"]), file=sys.stderr)

    hitl_decide = None
    if not opts.yolo:
        def hitl_decide(payload: dict[str, Any]) -> dict[str, Any]:
            return _hitl_decide_tty(payload, stdin_consumed=stdin_consumed)

    try:
        result = asyncio.run(
            run_ask(
                prompt,
                opts,
                on_event=on_event if opts.stream else None,
                hitl_decide=hitl_decide,
            )
        )
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130

    if opts.json_out and not opts.stream:
        print(
            json.dumps(
                {
                    "ok": result.ok,
                    "text": result.text,
                    "thread_id": result.thread_id,
                    "error": result.error,
                    "plan": result.plan,
                    "yolo": result.yolo,
                },
                ensure_ascii=False,
            )
        )
    elif not opts.json_out:
        if printed_tokens:
            sys.stdout.write("\n")
            sys.stdout.flush()
        elif result.text:
            print(result.text)
        elif result.error:
            print(result.error, file=sys.stderr)
    return 0 if result.ok else 1


def _run_repl(opts: Any) -> int:
    """Multi-turn ask on a TTY. Reuses one thread_id until /new."""
    import uuid as _uuid

    thread_id = (opts.thread_id or "").strip() or f"cli-{_uuid.uuid4()}"
    print(f"kazma ask  thread_id={thread_id}  (/exit /quit /new)", file=sys.stderr)
    opts.thread_id = thread_id
    while True:
        try:
            raw = input("kazma> ")
        except (EOFError, KeyboardInterrupt):
            print("", file=sys.stderr)
            return 0
        thread_id, prompt = apply_repl_line(raw, thread_id)
        opts.thread_id = thread_id
        if prompt is None:
            if raw.strip().lower() == "/new":
                print(f"thread_id={thread_id}", file=sys.stderr)
            continue
        if prompt == "":
            return 0

        def on_event(ev: dict[str, Any]) -> None:
            if opts.json_out:
                print(json.dumps(ev, ensure_ascii=False), flush=True)
                return
            kind = ev.get("event")
            if kind == "token" and ev.get("text"):
                sys.stdout.write(str(ev["text"]))
                sys.stdout.flush()
            elif kind in ("tool_start", "tool_end"):
                _print_tool_line(ev)
            elif kind == "plan" and ev.get("text"):
                print(str(ev["text"]), flush=True)
            elif kind == "error" and ev.get("text"):
                print(str(ev["text"]), file=sys.stderr)

        hitl_decide = None
        if not opts.yolo:
            def hitl_decide(payload: dict[str, Any]) -> dict[str, Any]:
                return _hitl_decide_tty(payload, stdin_consumed=False)

        try:
            result = asyncio.run(
                run_ask(
                    prompt,
                    opts,
                    on_event=on_event if opts.stream else None,
                    hitl_decide=hitl_decide,
                )
            )
        except KeyboardInterrupt:
            print("\nInterrupted.", file=sys.stderr)
            continue
        if not opts.json_out:
            sys.stdout.write("\n")
            sys.stdout.flush()
            if result.error and not result.text:
                print(result.error, file=sys.stderr)
    return 0
