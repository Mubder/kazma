"""Path access grants — session + durable extra roots outside the workspace.

Security model (deny-by-default outside workspace):

* **Workspace root** — always allowed (unchanged).
* **Durable extra roots** — ConfigStore ``workspace.extra_roots`` (Settings /
  deploy config). Each entry: ``{path, mode: read|write, label?}``.
* **Session grants** — ConfigStore ``path_grant.{thread_id}.{id}`` with TTL,
  created after HITL approval of ``request_path_access``.

Never enables global filesystem access; only listed roots. Symlink-aware
containment uses resolved paths + string-prefix backstop.
"""

from __future__ import annotations

import hashlib
import logging
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from kazma_core.workspace.remote_paths import remote_path_reason

__all__ = [
    "AccessMode",
    "PathGrant",
    "clear_session_grants",
    "grant_refusal",
    "grant_session_path",
    "list_durable_roots",
    "list_session_grants",
    "machine_folders_refusal",
    "mode_rank",
    "path_under_root",
    "revoke_session_grant",
    "set_durable_roots",
]

logger = logging.getLogger(__name__)

AccessMode = Literal["read", "write"]

_MODE_RANK = {"read": 1, "write": 2}
_DEFAULT_SESSION_TTL = 60 * 60  # 1 hour


def machine_folders_refusal() -> str | None:
    """Why the machine's folders outside the workspace -- the durable extra
    roots, a folder grant -- are not the bound work's, or None when they are:
    while Spaces is not enforced, and in the owner's own space.

    In every other space the file tools work in that space's own folder and
    nowhere else (``workspace.path_policy``): no extra root or grant opens
    anything there. Until 2026-12 a grant asked there was written all the
    same -- into the owner's install-wide list, where it opened the folder in
    the owner's space -- and the extra roots were listed to whoever had
    Development in a shared space. No I/O (the bound scope)."""
    from kazma_core.spaces.scope import OWNER_SPACE_ID, current_scope, spaces_enforced

    if not spaces_enforced():
        return None
    bound = current_scope()
    if bound is not None and bound.space_id == OWNER_SPACE_ID:
        return None
    return ("folders outside the workspace are the admin's personal space's; in this space "
            "the file tools work in the space's own folder only")


def mode_rank(mode: str) -> int:
    return _MODE_RANK.get((mode or "read").lower(), 0)


def path_under_root(target: Path, root: Path) -> bool:
    """True if *target* is *root* or a descendant (resolved paths)."""
    try:
        t = target.expanduser().resolve()
        r = root.expanduser().resolve()
    except OSError:
        return False
    try:
        t.relative_to(r)
        return True
    except ValueError:
        return False
    except Exception:
        # Windows edge cases — string backstop
        ts, rs = str(t), str(r)
        sep = "\\" if "\\" in rs else "/"
        return ts == rs or ts.startswith(rs.rstrip("/\\") + sep)


@dataclass(frozen=True, slots=True)
class PathGrant:
    """One allowed external root."""

    path: str
    mode: AccessMode
    label: str = ""
    grant_id: str = ""
    scope: str = "session"  # session | durable
    expires_at: float | None = None
    thread_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "mode": self.mode,
            "label": self.label,
            "grant_id": self.grant_id,
            "scope": self.scope,
            "expires_at": self.expires_at,
            "thread_id": self.thread_id,
        }


def _normalize_mode(mode: str) -> AccessMode:
    m = (mode or "read").strip().lower()
    return "write" if m in ("write", "rw", "readwrite", "read_write") else "read"


def _cs():
    from kazma_core.config_store import get_config_store

    return get_config_store()


def list_durable_roots() -> list[PathGrant]:
    """Load durable extra roots from ConfigStore."""
    raw = _cs().get("workspace.extra_roots")
    if not raw:
        return []
    if isinstance(raw, str):
        # Comma-separated paths → read-only
        items = [{"path": p.strip(), "mode": "read"} for p in raw.split(",") if p.strip()]
    elif isinstance(raw, list):
        items = raw
    else:
        return []
    out: list[PathGrant] = []
    for item in items:
        if isinstance(item, str):
            path, mode, label = item, "read", ""
        elif isinstance(item, dict):
            path = str(item.get("path") or "").strip()
            mode = _normalize_mode(str(item.get("mode") or "read"))
            label = str(item.get("label") or "")
        else:
            continue
        if not path:
            continue
        if remote_path_reason(path):
            # Never resolved: that would connect to the host on every
            # path check (2026-11-14). set_durable_roots refuses new ones.
            logger.warning("[path_grants] a network path kept as an extra root is skipped")
            continue
        try:
            resolved = str(Path(path).expanduser().resolve())
        except OSError:
            resolved = path
        out.append(
            PathGrant(
                path=resolved,
                mode=mode,
                label=label,
                grant_id=hashlib.sha256(resolved.encode()).hexdigest()[:12],
                scope="durable",
            )
        )
    return out


def _granted_folder(resolved: Path) -> Path:
    """The folder a grant for *resolved* covers: a file's (or a name with a
    suffix that is not there yet) is its parent, as both writers do."""
    if resolved.is_file() or (not resolved.exists() and resolved.suffix):
        return resolved.parent
    return resolved


def grant_refusal(path: str, mode: str = "read") -> str | None:
    """Why no grant of *mode* may be made for *path*, or None (an empty or
    unreadable path is the tool's to answer).

    A folder inside Kazma's own -- its data folder, its home, another
    space's folder -- is refused to every file tool file by file
    (``store_registry.is_kazma_store``): a grant there opens nothing, and a
    card that offers one asks the owner to approve access to Kazma's own data
    (live 2026-12-06: a ``request_path_access`` card offered read access to
    ``kazma-data``). Asked before the card (``safety.call_preflight``), by
    ``request_path_access`` itself, and by the Settings' extra folders
    (:func:`set_durable_roots`). Blocking (the workspace store, the
    filesystem)."""
    raw = (path or "").strip()
    if not raw or remote_path_reason(raw):
        return None  # nothing to check, or refused on its text before anything resolves it
    # Outside the owner's own space no grant opens anything (2026-12).
    elsewhere = machine_folders_refusal()
    if elsewhere:
        return elsewhere
    from kazma_core.store_registry import in_another_spaces_folder, is_kazma_store, store_refusal
    from kazma_core.workspace.binding import resolve_tool_path

    try:
        resolved = resolve_tool_path(raw)
    except (OSError, ValueError):
        return None
    write = _normalize_mode(mode) == "write"
    for target in dict.fromkeys((resolved, _granted_folder(resolved))):
        if not is_kazma_store(target, write=write):
            continue
        if in_another_spaces_folder(target):
            return store_refusal(target, door="a folder grant")
        return (
            f"{target} is in Kazma's own folders (its data, backups and secrets): no file tool "
            "opens anything there, so no grant is made and none is asked for. Nothing in it is "
            "meant for you to read; tell the user what you need instead of looking for another "
            "way in."
        )
    return None


def _extra_root_problem(path: str, mode: str = "read") -> str | None:
    """Why *path* cannot be a durable extra root, or None when it can.

    An absolute path to an existing folder that is neither a whole drive nor
    a folder holding Kazma's own install or data (its settings, its keys in
    ``.env``, its stores): a grant there would hand the agent those files,
    and a drive root is the global filesystem access this module never
    grants. A relative path would resolve against the server's working
    directory, which means nothing to the owner typing it.
    """
    raw = (path or "").strip()
    if not raw:
        return "Enter a folder path."
    remote = remote_path_reason(raw)
    if remote:
        return remote
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        # The path as typed: a repr doubled every backslash on the page.
        return f"Use a full path (for example C:\\Users\\you\\Documents), not “{raw}”."
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        return f"{raw} cannot be read: {exc.strerror or exc}"
    if not resolved.is_dir():
        return f"{resolved} is not a folder on this machine."
    if resolved == Path(resolved.anchor):
        return f"{resolved} is a whole drive; choose a folder inside it."
    from kazma_core.paths import data_dir, installed_project_root

    for own in (installed_project_root(), data_dir()):
        if own is not None and path_under_root(own, resolved):
            return (
                f"{resolved} holds Kazma's own files ({own}); "
                "choose a folder that does not contain them."
            )
    return grant_refusal(str(resolved), mode)


def set_durable_roots(entries: list[dict[str, Any]]) -> list[PathGrant]:
    """Replace durable extra roots. Returns normalized list.

    A root not already kept must pass :func:`_extra_root_problem`; the first
    one refused raises ``ValueError`` with the reason, and nothing is written.
    Roots already kept pass as they are -- removing one entry must not fail
    because another sits on a drive that is unplugged today.
    """
    refused = machine_folders_refusal()
    if refused:
        raise ValueError(refused)
    kept = {g.path for g in list_durable_roots()}
    cleaned: list[dict[str, str]] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        path = str(item.get("path") or "").strip()
        if not path:
            continue
        remote = remote_path_reason(path)
        if remote:
            raise ValueError(remote)  # before resolve(), which would connect
        try:
            normalized = str(Path(path).expanduser().resolve())
        except OSError:
            normalized = path
        if normalized not in kept:
            problem = _extra_root_problem(path, str(item.get("mode") or "read"))
            if problem:
                raise ValueError(problem)
        path = normalized
        cleaned.append(
            {
                "path": path,
                "mode": _normalize_mode(str(item.get("mode") or "read")),
                "label": str(item.get("label") or "")[:120],
            }
        )
    _cs().set("workspace.extra_roots", cleaned, category="workspace")
    logger.warning("[SECURITY] workspace.extra_roots updated count=%s", len(cleaned))
    return list_durable_roots()


def _session_key(thread_id: str, grant_id: str) -> str:
    return f"path_grant.{thread_id}.{grant_id}"


def grant_session_path(
    thread_id: str,
    path: str,
    *,
    mode: str = "read",
    label: str = "",
    ttl_seconds: int | None = None,
    actor: str = "user",
) -> PathGrant:
    """Grant session access to a path (or its parent directory).

    The writer behind ``request_path_access``, which asks
    :func:`grant_refusal` (and so does the check before its card). A grant
    written here for one of Kazma's folders still opens none of its files:
    ``check_path_access`` asks ``is_kazma_store`` before any grant."""
    if not thread_id or not path:
        raise ValueError("thread_id and path required")
    try:
        resolved = str(Path(path).expanduser().resolve())
    except OSError as exc:
        raise ValueError(f"invalid path: {exc}") from exc

    # Prefer granting the directory if a file path is given (smoother UX)
    p = Path(resolved)
    grant_root = resolved
    if p.is_file() or (not p.exists() and p.suffix):
        grant_root = str(p.parent)

    mode_n = _normalize_mode(mode)
    gid = uuid.uuid4().hex[:12]
    now = time.time()
    ttl = _DEFAULT_SESSION_TTL if ttl_seconds is None else max(0, int(ttl_seconds))
    expires = (now + ttl) if ttl > 0 else None
    payload = {
        "enabled": True,
        "path": grant_root,
        "mode": mode_n,
        "label": label or Path(grant_root).name,
        "grant_id": gid,
        "scope": "session",
        "thread_id": thread_id,
        "actor": actor,
        "since": now,
        "ttl_seconds": ttl,
        "expires_at": expires,
    }
    cs = _cs()
    # Maintain index for reliable listing without full-store scan.
    idx_key = f"path_grant_index.{thread_id}"
    raw_idx = cs.get(idx_key) or []
    ids = list(raw_idx) if isinstance(raw_idx, list) else []
    if gid not in ids:
        ids.append(gid)
    # Atomic payload + index write (one transaction) so two concurrent grants
    # for the same thread can't interleave their two writes. The read-modify-
    # write of `ids` is still a narrow TOCTOU, but list_session_grants has a
    # full-store scan fallback that recovers any orphaned grant (audit finding).
    cs.batch_set([
        (_session_key(thread_id, gid), payload, "safety"),
        (idx_key, ids, "safety"),
    ])
    logger.warning(
        "[SECURITY] PATH GRANT session thread=%s path=%s mode=%s actor=%s ttl=%s",
        thread_id[:16] if thread_id else "",
        grant_root,
        mode_n,
        actor,
        ttl or "none",
    )
    return PathGrant(
        path=grant_root,
        mode=mode_n,
        label=payload["label"],
        grant_id=gid,
        scope="session",
        expires_at=expires,
        thread_id=thread_id,
    )


def list_session_grants(thread_id: str | None) -> list[PathGrant]:
    if not thread_id:
        return []
    cs = _cs()
    out: list[PathGrant] = []
    now = time.time()
    ids: list[str] = []
    raw_idx = cs.get(f"path_grant_index.{thread_id}")
    if isinstance(raw_idx, list):
        ids = [str(x) for x in raw_idx if x]
    else:
        # Fallback: scan safety category
        try:
            cat = cs.get_category("safety") or {}
            prefix = f"path_grant.{thread_id}."
            for k in cat:
                if str(k).startswith(prefix):
                    ids.append(str(k).rsplit(".", 1)[-1])
        except Exception:
            logger.debug("[path_grants] grant index fallback scan failed", exc_info=True)

    alive_ids: list[str] = []
    for gid in ids:
        key = _session_key(thread_id, gid)
        raw = cs.get(key)
        if not isinstance(raw, dict) or not raw.get("enabled"):
            continue
        exp = raw.get("expires_at")
        if exp is not None:
            try:
                if now > float(exp):
                    try:
                        cs.delete(key)
                    except Exception:
                        logger.debug("[path_grants] could not remove expired grant %s", key, exc_info=True)
                    continue
            except (TypeError, ValueError):
                pass
        alive_ids.append(gid)
        out.append(
            PathGrant(
                path=str(raw.get("path") or ""),
                mode=_normalize_mode(str(raw.get("mode") or "read")),
                label=str(raw.get("label") or ""),
                grant_id=str(raw.get("grant_id") or gid),
                scope="session",
                expires_at=float(exp) if exp is not None else None,
                thread_id=thread_id,
            )
        )
    if alive_ids != ids:
        try:
            cs.set(f"path_grant_index.{thread_id}", alive_ids, category="safety")
        except Exception:
            logger.debug("[path_grants] could not prune the grant index for %s", thread_id, exc_info=True)
    return [g for g in out if g.path]


def revoke_session_grant(thread_id: str, grant_id: str) -> bool:
    if not thread_id or not grant_id:
        return False
    key = _session_key(thread_id, grant_id)
    try:
        cs = _cs()
        cs.delete(key)
        idx_key = f"path_grant_index.{thread_id}"
        raw_idx = cs.get(idx_key) or []
        if isinstance(raw_idx, list):
            cs.set(
                idx_key,
                [x for x in raw_idx if str(x) != grant_id],
                category="safety",
            )
        return True
    except Exception:
        return False


def clear_session_grants(thread_id: str) -> int:
    n = 0
    for g in list_session_grants(thread_id):
        if revoke_session_grant(thread_id, g.grant_id):
            n += 1
    return n
