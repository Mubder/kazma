"""Apply a surgical edit to a workspace file (Aider/Morph-style).

Prefer this over ``file_write`` for edits to existing files: the model
sends a unique ``old_string`` (or a unified diff) instead of rewriting
the whole file. HITL-gated like ``file_write``.

Two input shapes (one required):

* Search-replace: ``old_string`` + ``new_string`` (optional ``replace_all``).
* Unified diff: ``patch`` starting with ``---`` / ``+++`` / ``@@``, or a
  Morph-style ``*** Begin Patch`` block.
"""

from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import Annotated, TypedDict

from kazma_core.tools.text_newlines import in_newline_style, newline_of, read_exact
from kazma_core.workspace.binding import resolve_tool_path
from kazma_core.workspace.path_policy import check_path_access, denied_message
from kazma_core.agent.tool_refusal import KnownEffectError, RefusedBeforeEffect, effect_unknown

__all__ = [
    "PatchError",
    "PatchItem",
    "MAX_PATCH_SET",
    "apply_search_replace",
    "apply_unified_diff",
    "file_apply_patch",
    "file_apply_patch_set",
]

MAX_PATCH_SET = 20


class PatchItem(TypedDict, total=False):
    """One edit of a patch set: an exact replacement (old_string -> new_string)
    or a unified diff (patch)."""

    path: Annotated[str, "the file; may be omitted when the call's own path names it"]
    old_string: Annotated[str, "the exact text to replace"]
    new_string: Annotated[str, "the text that replaces it"]
    replace_all: Annotated[bool, "replace every occurrence of old_string (default: exactly one)"]
    patch: Annotated[str, "a unified diff, in place of old_string/new_string"]


class PatchError(ValueError):
    """The patch did not apply cleanly."""


def apply_search_replace(
    original: str,
    old: str,
    new: str,
    *,
    replace_all: bool = False,
) -> str:
    """Replace ``old`` with ``new`` in ``original``. Raises :class:`PatchError`."""
    if old == new:
        raise PatchError("old_string and new_string are identical — nothing to change")
    nl = newline_of(original)
    src = original.replace("\r\n", "\n")
    needle = (old or "").replace("\r\n", "\n")
    repl = (new or "").replace("\r\n", "\n")
    if not needle:
        raise PatchError("old_string is empty — use file_write to create a new file")
    count = src.count(needle)
    if count == 0:
        preview = src[:240].replace("\n", "\\n")
        raise PatchError(
            "old_string was not found in the file. Include more unique context. "
            f"File starts: {preview!r}"
        )
    if count > 1 and not replace_all:
        raise PatchError(
            f"old_string matched {count} times. Add more surrounding context "
            "so the match is unique, or set replace_all=true."
        )
    out = src.replace(needle, repl) if replace_all else src.replace(needle, repl, 1)
    return out.replace("\n", nl) if nl == "\r\n" else out


def _hunk_to_pair(hunk_lines: list[str]) -> tuple[str, str]:
    old_lines: list[str] = []
    new_lines: list[str] = []
    for raw in hunk_lines:
        if raw.startswith("\\"):  # "\ No newline at end of file"
            continue
        if raw.startswith("-"):
            old_lines.append(raw[1:])
        elif raw.startswith("+"):
            new_lines.append(raw[1:])
        elif raw.startswith(" "):
            old_lines.append(raw[1:])
            new_lines.append(raw[1:])
        elif raw.startswith("@@"):
            continue
        else:
            old_lines.append(raw)
            new_lines.append(raw)
    return "\n".join(old_lines), "\n".join(new_lines)


def _iter_hunks(patch: str) -> list[tuple[str, str]]:
    """Yield (old, new) pairs from a unified diff or Morph Begin Patch block."""
    text = (patch or "").replace("\r\n", "\n")
    if "*** Begin Patch" in text or "*** Update File:" in text or "*** Add File:" in text:
        text = _morph_to_unified(text)
    hunks: list[tuple[str, str]] = []
    current: list[str] = []
    in_hunk = False
    for line in text.split("\n"):
        if line.startswith("@@"):
            if in_hunk and current:
                hunks.append(_hunk_to_pair(current))
            current = []
            in_hunk = True
            continue
        # Header-like payloads (++counter, --option) are ordinary hunk lines.
        if in_hunk:
            if line.startswith("diff ") or line.startswith("index "):
                if current:
                    hunks.append(_hunk_to_pair(current))
                    current = []
                in_hunk = False
                continue
            current.append(line)
    if current:
        hunks.append(_hunk_to_pair(current))
    return [(o, n) for o, n in hunks if o or n]


def _morph_to_unified(text: str) -> str:
    """Turn Morph/Codex ``*** Begin Patch`` into @@ hunks we already parse."""
    out: list[str] = []
    in_file = False
    for line in text.replace("\r\n", "\n").split("\n"):
        if line.startswith("*** End Patch"):
            in_file = False
            continue
        if line.startswith("*** Update File:") or line.startswith("*** Add File:"):
            in_file = True
            out.append("@@")
            continue
        if line.startswith("***"):
            continue
        if in_file:
            out.append(line)
    return "\n".join(out)


def apply_unified_diff(original: str, patch: str) -> str:
    """Apply unified-diff (or Morph) hunks in order. Raises :class:`PatchError`."""
    if any(line.startswith("@@ -") for line in patch.splitlines()):
        from kazma_core.ide.hunks import apply_numbered_patch
        from kazma_core.ide.service import _said

        try:
            updated = apply_numbered_patch(original.replace("\r\n", "\n"), patch.replace("\r\n", "\n"))
        except ValueError as exc:
            raise PatchError(_said("ide.patch_mismatch")) from exc
        return in_newline_style(updated, newline_of(original))

    hunks = _iter_hunks(patch)
    if not hunks:
        raise PatchError("patch contained no hunks")
    # Work in LF and put the file's own line endings back at the end: the
    # add-file branch below joins with "\n", which mixed endings into a CRLF
    # file.
    nl = newline_of(original)
    current = original.replace("\r\n", "\n")
    original = current
    for old, new in hunks:
        if not old and new:
            # Add-file style hunk: append (or fill empty file).
            if current.strip():
                current = current.rstrip("\n") + "\n" + new
                if not current.endswith("\n") and original.endswith("\n"):
                    current += "\n"
            else:
                current = new if new.endswith("\n") else new + "\n"
            continue
        current = apply_search_replace(current, old, new, replace_all=False)
    return in_newline_style(current, nl)


async def file_apply_patch(
    path: str,
    old_string: str = "",
    new_string: str = "",
    patch: str = "",
    replace_all: bool = False,
) -> str:
    """Apply a surgical edit to ``path``. Workspace + path-policy gated.

    The workspace lookup, the access check (store reads) and the file's read
    and write all ran on the event loop until 2026-10-02: in a worker thread,
    which carries the turn's context.
    """
    return await asyncio.to_thread(
        _file_apply_patch_sync, path, old_string, new_string, patch, replace_all,
    )


def _file_apply_patch_sync(
    path: str,
    old_string: str,
    new_string: str,
    patch: str,
    replace_all: bool,
) -> str:
    # Every refusal below until the write is made before anything changed:
    # RefusedBeforeEffect, an ordinary failed call the model can correct.
    # Returned as strings, the registry marked them "effects unknown" and
    # the turn failed on the commonest patch mistake, an old_string that
    # does not match (audit 2026-10-26 AUD-008).
    if not path or not path.strip():
        raise RefusedBeforeEffect("Error: No path provided.")

    p = resolve_tool_path(path)
    access = check_path_access(p, "write")
    if not access.allowed:
        raise RefusedBeforeEffect(denied_message(path, "write", result=access))

    patch_text = (patch or "").strip()
    old = old_string or ""
    new = new_string or ""
    if not patch_text and not old and not new:
        raise RefusedBeforeEffect(
            "Error: Provide old_string+new_string or a unified diff in patch."
        )

    existed = p.is_file()
    if not existed:
        if patch_text or old:
            raise RefusedBeforeEffect(
                f"Error: File not found: {path}. Use file_write to create it, then patch."
            )
        # empty old_string + new_string on a missing file → create
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(new, encoding="utf-8")
        except OSError as exc:
            return effect_unknown(f"Error: Could not create {path} — {exc}")
        _touch_index(p)
        return f"Created {path} ({len(new.encode('utf-8'))} bytes) via file_apply_patch"

    try:
        # Exact text: newline translation on read is what kept the CRLF
        # handling in apply_search_replace from ever seeing a CRLF file.
        original = read_exact(p)
    except OSError as exc:
        raise RefusedBeforeEffect(f"Error: Could not read {path} — {exc}") from exc
    except UnicodeDecodeError:
        raise RefusedBeforeEffect(
            f"Error: {path} is not UTF-8 text; file_apply_patch edits text files only."
        ) from None

    try:
        if patch_text:
            updated = apply_unified_diff(original, patch_text)
        else:
            updated = apply_search_replace(
                original, old, new, replace_all=bool(replace_all)
            )
    except PatchError as exc:
        raise RefusedBeforeEffect(f"Error: {exc}") from exc

    if updated == original:
        return f"No changes applied to {path}"

    try:
        p.write_text(updated, encoding="utf-8", newline="")
    except OSError as exc:
        return effect_unknown(f"Error: Could not write {path} — {exc}")

    old_lines = original.count("\n") + (1 if original and not original.endswith("\n") else 0)
    new_lines = updated.count("\n") + (1 if updated and not updated.endswith("\n") else 0)
    delta = new_lines - old_lines
    sign = f"+{delta}" if delta >= 0 else str(delta)
    _touch_index(p)
    return (
        f"Patched {path} ({old_lines} → {new_lines} lines, {sign}). "
        "Prefer this tool over file_write for further edits."
    )


def _nearby_tests(paths: list[str]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for raw in paths:
        try:
            d = resolve_tool_path(raw).parent
        except OSError:
            continue
        if not d.is_dir():
            continue
        for pat in ("test_*.py", "*_test.py"):
            for hit in d.glob(pat):
                key = str(hit)
                if key not in seen:
                    seen.add(key)
                    found.append(key)
    return found


def _run_pytest(test_files: list[str], cwd: Path) -> str:
    import subprocess
    import tempfile

    from kazma_core.safety.install_guard_boot import guarded_pytest_command
    from kazma_core.security.child_env import tool_child_env
    from kazma_core.security.process_budget import OutputLimitExceeded, run_bounded

    # With the install guard in its process (the tests are code nobody
    # reviewed: a write into the install, a process or a native call is
    # refused as it happens), held to the workspace and out of the install's
    # configuration and conftest.py: from the default workspace inside
    # Kazma's checkout, or one that is the install's folder, pytest would
    # take the install's pyproject.toml, write its cache there and load its
    # conftest.py (safety/install_guard_boot, safety/install_edits).
    with tempfile.TemporaryDirectory(prefix="kazma_patch_tests_") as scratch:
        try:
            guarded = guarded_pytest_command(cwd, test_files, scratch=scratch,
                                             tool="file_apply_patch_set")
        except OSError as exc:
            return f"TESTS ERROR: {exc}"
        cmd = [*guarded, "-q", "--tb=line", *test_files]
        try:
            proc = run_bounded(
                cmd,
                cwd=str(cwd),
                # The workspace's tests are code nobody reviewed; they get the
                # server's environment without its secrets.
                env=tool_child_env(),
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return "TESTS TIMEOUT (90s)"
        except OutputLimitExceeded:
            return "TESTS ERROR: output budget exceeded"
        except OSError as exc:
            return f"TESTS ERROR: {exc}"
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    if proc.returncode == 0:
        return "TESTS PASSED\n" + out[-2000:]
    return "TESTS FAILED\n" + out[-4000:]


async def file_apply_patch_set(
    patches: list[dict] | None = None,
    verify: bool = True,
    path: str = "",
) -> str:
    """Apply several surgical edits under one HITL card. Rolls back on failure.

    When ``verify`` is true (default), runs nearby pytest files after a
    successful apply so the coding loop is apply → tests, not a plan note.
    Test failure does **not** restore the checkpoint — the model must patch again.
    """
    # *path*: the file of every patch that names none. The model passed one
    # file once beside its patches; the card read "?" for each, and the set
    # was refused only after the user approved it (live 2026-10-20).
    items = [
        {**p, "path": p.get("path") or path} if isinstance(p, dict) and path else p
        for p in (patches or [])
    ]
    if not items:
        raise RefusedBeforeEffect("Error: patches is empty.")
    if len(items) > MAX_PATCH_SET:
        raise RefusedBeforeEffect(f"Error: at most {MAX_PATCH_SET} patches per set (got {len(items)}).")

    paths = [str(p.get("path") or "") for p in items]
    if any(not p.strip() for p in paths):
        raise RefusedBeforeEffect("Error: every patch needs a path.")

    from kazma_core.ide.file_checkpoints import create_checkpoint

    before = await asyncio.to_thread(_file_states, paths)
    try:
        checkpoint_id = await asyncio.to_thread(create_checkpoint, paths, reason="file_apply_patch_set")
    except Exception as exc:
        raise RefusedBeforeEffect(
            f"Error: could not checkpoint before the patch set ({exc}); no file was changed."
        ) from exc

    lines: list[str] = []
    for n, item in enumerate(items, 1):
        where = f"patch {n} of {len(items)} ({item.get('path')})"
        try:
            msg = await file_apply_patch(
                str(item.get("path") or ""),
                old_string=str(item.get("old_string") or ""),
                new_string=str(item.get("new_string") or ""),
                patch=str(item.get("patch") or ""),
                replace_all=bool(item.get("replace_all")),
            )
        except RefusedBeforeEffect as exc:
            return await _roll_back(checkpoint_id, before, f"{where} did not apply: {_reason(exc.content())}")
        except Exception as exc:
            return await _roll_back(checkpoint_id, before, f"{where} failed: {exc}")
        if str(msg).startswith("Error:"):
            return await _roll_back(checkpoint_id, before, f"{where} failed: {_reason(str(msg))}")
        lines.append(str(msg))
    summary = "\n".join(lines) + f"\ncheckpoint={checkpoint_id}"
    if not verify:
        return summary + "\nverify=skipped"
    tests = await asyncio.to_thread(_nearby_tests, paths)
    if not tests:
        return summary + "\nverify: no test_*.py next to patched files"

    from kazma_core.workspace.binding import resolve_active_root

    cwd = await asyncio.to_thread(resolve_active_root)
    result = await asyncio.to_thread(_run_pytest, tests, cwd)
    return summary + "\n" + result


def _reason(message: str) -> str:
    return message[len("Error:"):].strip() if message.startswith("Error:") else message


def _file_states(paths: list[str]) -> dict[str, str | None]:
    """Each file's SHA-256 now, by the path its patches name (None: no file;
    "unreadable" for a file this call may not read or could not)."""
    states: dict[str, str | None] = {}
    for raw in dict.fromkeys(paths):
        try:
            p = resolve_tool_path(raw)
            if not check_path_access(p, "read").allowed:
                states[raw] = "unreadable"
            elif not p.is_file():
                states[raw] = None
            else:
                states[raw] = hashlib.sha256(p.read_bytes()).hexdigest()
        except (OSError, ValueError):
            states[raw] = "unreadable"
    return states


async def _roll_back(checkpoint_id: str, before: dict[str, str | None], failure: str) -> str:
    """A patch of the set failed: put every file back from the checkpoint.

    When every file is then as it was before the set -- the usual case, a
    hunk whose old_string matched nothing -- the call changed nothing, and
    that is an ordinary error the model corrects (KnownEffectError). Live
    2026-10-31, a 19-patch set on a research paper had one letter that did
    not occur; the checkpoint put the paper back, but the returned error read
    "effects unknown, must not be repeated" and the turn failed. Only a file
    the restore did not bring back leaves the outcome unknown.
    """
    from kazma_core.ide.file_checkpoints import restore_checkpoint

    problem = ""
    try:
        await asyncio.to_thread(restore_checkpoint, checkpoint_id)
    except Exception as exc:
        problem = f"; restoring checkpoint {checkpoint_id} failed: {exc}"
    after = await asyncio.to_thread(_file_states, list(before))
    if after == before and "unreadable" not in before.values():
        raise KnownEffectError(
            f"Error: {failure}. No file was changed: the patches before it were "
            f"undone (checkpoint {checkpoint_id}). Fix or drop that patch and call again."
        )
    changed = sorted(path for path in before if after.get(path) != before[path]) or sorted(before)
    return effect_unknown(
        f"Error: {failure}{problem}. These files may not be as they were before the set: "
        f"{', '.join(changed)}. Read them before changing anything else."
    )


def _touch_index(path: Path) -> None:
    try:
        from kazma_core.code_index.indexer import notify_file_changed

        notify_file_changed(path)
    except Exception:
        pass
