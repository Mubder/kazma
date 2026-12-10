"""The space folder: where a space's files live (Spaces S1-19).

A space's rows carry its id; its files live in one folder,
``<data dir>/spaces/<space id>/``:

``files/``        the space's own working folder: what its file tools read
                  and write, what ``python_exec`` mounts, where research
                  reports and downloads go
``attachments/``  what its people uploaded, and what Kazma shared into a chat
``images/``       generated images and browser screenshots
``documents/``    generated and converted documents
``exports/``      exports its people asked for

These five are the space's: its file tools read and write them. Anything else
in its folder is Kazma's own (an import's mark, ``.kazma-arriving``) and no
tool opens it (:func:`kazmas_own_in_a_space`). A file being moved between two
spaces is in neither folder for a moment (:func:`moving_dir`).

**The owner's space keeps the install's folders** (``<data dir>/attachments``
and the rest, and the workspace the install has always had): a mapping, not a
move, so nothing an install holds changes place (plan section 7, step 6).

**Nothing here acts unless Spaces is enforced.** On an install that does not
enforce it every function answers what the install answered before Spaces.

A *sandboxed* space (every space that is not a host space) has no other
place: its file tools cannot leave its folder (``workspace.path_policy``),
and nothing of the machine's workspace, its extra folders or a path grant
reaches it. A host space keeps the machine's workspace ladder
(``workspace.binding``); which folder a second host space works in is
S1-34's.

Every function reads the bound scope and, for a space's kind, the identity
store (a settings read): blocking, so async code calls them in a thread.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from kazma_core.spaces.scope import (
    OWNER_SPACE_ID,
    current_scope,
    require_space_id,
    spaces_enforced,
    valid_space_id,
)
from kazma_core.workspace.real_paths import own_files

__all__ = [
    "host_space_root",
    "FOLDER_KINDS",
    "SpaceKindUnknown",
    "another_spaces_path",
    "in_sandboxed_space",
    "is_space_files_path",
    "kazmas_own_in_a_space",
    "moving_dir",
    "own_files",
    "sandboxed_files_root",
    "sandboxed_space",
    "space_dir",
    "space_folder",
    "space_kind",
    "space_of_folder",
]

logger = logging.getLogger(__name__)

#: The folders of a space, beside ``files``.
FOLDER_KINDS = ("attachments", "images", "documents", "exports")

#: The space's own working folder inside its space folder.
FILES = "files"

#: Where files being moved between spaces are held for a moment, beside the
#: spaces' own folders: no space id, so no space's folder and every space's
#: "another space's folder" (:func:`another_spaces_path`).
_MOVING = ".moving"


class SpaceKindUnknown(RuntimeError):
    """Whether the bound space is a host space could not be read (the
    identity store is away, or holds no such space). Never answered as
    "host": a space whose kind is unknown gets no path of the machine."""


def _spaces_root() -> Path:
    """``<data dir>/spaces``: one folder per space other than the owner's."""
    from kazma_core.paths import data_dir

    return data_dir() / "spaces"


def space_dir(space_id: str) -> Path:
    """The folder of *space_id* (not created). The id becomes a folder name,
    so it must be a space id and nothing else."""
    if not valid_space_id(space_id):
        raise ValueError(f"not a space id: {space_id!r}")
    return _spaces_root() / space_id


def moving_dir(space_id: str) -> Path:
    """Where what a file move holds of *space_id* is kept for a moment
    (``spaces.file_moves``; not created): ``<data dir>/spaces/.moving/<id>``,
    Kazma's own, which no space's tool, list, count, export or bundle
    reaches. It goes with the space's erase."""
    return space_dir(space_id).parent / _MOVING / space_id


def _bound_space() -> str | None:
    """The space this work is in once Spaces is enforced; None while it is
    not enforced. ``NoSpaceBound`` enforced with none bound."""
    if not spaces_enforced():
        return None
    return require_space_id()


def space_kind(space_id: str) -> str:
    """``host`` or ``sandboxed``, from the identity store."""
    if space_id == OWNER_SPACE_ID:
        return "host"  # the owner's space is the install's host space, always
    from kazma_core.spaces import identity

    try:
        spaces = identity.read_registry().get("spaces") or {}
    except (identity.IdentityUnavailable, identity.IdentityError) as exc:
        raise SpaceKindUnknown(f"the kind of space {space_id!r} could not be read") from exc
    space = spaces.get(space_id) if isinstance(spaces, dict) else None
    kind = (space or {}).get("kind") if isinstance(space, dict) else None
    if kind not in ("host", "sandboxed"):
        raise SpaceKindUnknown(f"space {space_id!r} is not a space of this install")
    return str(kind)


def sandboxed_space() -> str | None:
    """The id of the bound space when it is a sandboxed one, else None: None
    on an install that does not enforce Spaces, for a host space, and for
    work with no space bound (the install's own work keeps the machine's
    workspace: the MCP binding, the code index, health).

    Raises :class:`SpaceKindUnknown` when a space is bound and its kind
    cannot be read.
    """
    if not spaces_enforced():
        return None
    bound = current_scope()
    if bound is None:
        return None
    return bound.space_id if space_kind(bound.space_id) == "sandboxed" else None


def in_sandboxed_space() -> bool:
    """True when this work runs in a sandboxed space (see
    :func:`sandboxed_space`)."""
    return sandboxed_space() is not None


def space_folder(kind: str, *, install: Path | None = None, create: bool = True) -> Path:
    """Where the bound space keeps its files of *kind* (``files`` or one of
    :data:`FOLDER_KINDS`).

    The owner's space, and every space of an install that does not enforce
    Spaces: *install* when given (the folder the caller has always used),
    else ``<data dir>/<kind>``. Any other space: ``<its folder>/<kind>``.
    ``NoSpaceBound`` once enforced with no space bound: a file is never kept
    for no one.
    """
    if kind != FILES and kind not in FOLDER_KINDS:
        raise ValueError(f"not a space folder: {kind!r}")
    space = _bound_space()
    if space is None or space == OWNER_SPACE_ID:
        if install is not None:
            folder = Path(install)
        else:
            from kazma_core.paths import data_dir

            folder = data_dir() / kind
    else:
        folder = space_dir(space) / kind
    if create:
        folder.mkdir(parents=True, exist_ok=True)
    return folder


def sandboxed_files_root() -> Path | None:
    """The working folder of the bound sandboxed space (created), or None
    when this work is not in a sandboxed space."""
    space = sandboxed_space()
    if space is None:
        return None
    root = space_dir(space) / FILES
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def host_space_root() -> Path | None:
    """The own folder of the bound space when it is a host space other than
    the owner's (Spaces S1-34): such a space has its own workspaces and, with
    none active, works here -- never in the machine's workspace. None for the
    owner's space, a sandboxed one, work with no space bound, and an install
    that does not enforce Spaces. ``SpaceKindUnknown`` when its kind cannot be
    read."""
    if not spaces_enforced():
        return None
    bound = current_scope()
    if bound is None or bound.space_id == OWNER_SPACE_ID:
        return None
    if space_kind(bound.space_id) != "host":
        return None
    root = space_dir(bound.space_id) / FILES
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def is_space_files_path(path: Path) -> bool:
    """True when *path* (resolved) is inside some space's working folder,
    ``<data dir>/spaces/<id>/files``: a person's own files, as the default
    coding sandbox is, so a database or ``.env`` there is theirs and not one
    of Kazma's."""
    try:
        relative = path.relative_to(_spaces_root().resolve())
    except (ValueError, OSError, RuntimeError):
        return False
    parts = relative.parts
    return len(parts) >= 2 and parts[1] == FILES


def kazmas_own_in_a_space(path: Path) -> bool:
    """True when *path* (resolved) is inside a space's folder and in none of
    the space's own (:data:`FILES`, :data:`FOLDER_KINDS`): Kazma's, whatever
    it is, so one added later is refused to the space's tools the day it is
    added."""
    try:
        parts = path.relative_to(_spaces_root().resolve()).parts
    except (ValueError, OSError, RuntimeError):
        return False
    own = {FILES, *FOLDER_KINDS}
    return len(parts) >= 2 and os.path.normcase(parts[1]) not in own


def space_of_folder(path: Path) -> str | None:
    """The space whose folder holds *path* (``<data dir>/spaces/<id>/...``),
    or None for any other place -- the machine's workspace, the owner's.
    For work that recorded the folder it ran in (a research job's journal
    row, S1-21). Resolves the path; no other I/O."""
    try:
        relative = path.resolve().relative_to(_spaces_root().resolve())
    except (ValueError, OSError, RuntimeError):
        return None
    parts = relative.parts
    return parts[0] if parts and valid_space_id(parts[0]) else None


#: Where a space's files are kept outside ``<data dir>/spaces``, and how the
#: space of a file there is told (:func:`another_spaces_path`). Every
#: data-folder entry of ``store_registry.SPACE_RULES`` that keeps spaces
#: apart in its own folders is here or in :data:`OWNERS_FOLDERS`
#: (``tests/test_space_erase_leftovers.py``).
SPACE_PLACES: dict[str, str] = {
    "spaces": "<data dir>/spaces/<space id>/: the space's own folder",
    "document-store": "the document store's spaces/<folder>/ (documents.storage.space_folder): the blobs and "
                      "manifests of a space's documents; the owner's space keeps the store's root",
    "knowledge_provenance": "a Knowledge library's fetched pages, in a folder named by the library's id, "
                            "which carries its space's mark (stores.knowledge.library_of_space)",
}

#: The data-folder entries kept apart by space that are the owner's space's
#: folders: every other space keeps its own under ``spaces/<id>/``.
OWNERS_FOLDERS: dict[str, str] = {
    "attachments": "the owner's space's uploads; another space's are in its spaces/<id>/attachments",
    "documents": "the owner's space's documents; another space's are in its spaces/<id>/documents",
    "exports": "the owner's space's exports; another space's are in its spaces/<id>/exports",
    "images": "the owner's space's images; another space's are in its spaces/<id>/images",
    "workspace": "the owner's space's coding sandbox; another space works in its spaces/<id>/files",
    "history_import": "imports are refused once a second person is here: the owner's only",
    "vector_memory": "the Knowledge Library's vector collections, by a random id: its files are binary, "
                     "and no file tool reads a word of them; a library's delete takes its own",
}


def another_spaces_path(path: Path) -> bool:
    """True when *path* (resolved) is another space's files, which no tool of
    this work may open -- the owner's file tools and shell included (the
    machine's workspace can hold the data folder: on the live install it
    does): inside ``<data dir>/spaces`` and not inside the bound space's own
    folder, or in a place of :data:`SPACE_PLACES` that is not the bound
    space's (2026-12: a space's document blobs and its libraries' fetched
    pages, outside ``spaces/``, opened to the owner's ``file_read`` with no
    card). With no scope bound, every space's folder is another's."""
    bound = current_scope()
    here = bound.space_id if bound is not None else ""
    try:
        relative = path.relative_to(_spaces_root().resolve())
    except (ValueError, OSError, RuntimeError):
        return _another_spaces_document(path, here) or _another_spaces_pages(path, here)
    parts = relative.parts
    return not (here and parts and parts[0] == here)


def _document_roots() -> set[Path]:
    """Where the document store keeps its files: the data folder's
    ``document-store``, and the root of the store this process runs (its
    root in the settings, which can be outside the data folder). Memory
    only: no settings read, as every file tool asks this, on the loop too."""
    from kazma_core.paths import data_dir

    roots = {(data_dir() / "document-store").resolve()}
    try:
        from kazma_core.documents.ingestion import peek_ingestion_service
    except ImportError:  # no document platform in this process
        return roots
    running = peek_ingestion_service()
    if running is not None:
        roots.add(Path(running.storage.root).resolve())
    return roots


def _another_spaces_document(path: Path, here: str) -> bool:
    """Whether *path* is in the document store's folder of a space not *here*
    (``<root>/spaces/<folder>/``): its blobs and manifests."""
    from kazma_core.documents import storage

    own = Path(storage.space_folder(here)).parts if here else ()
    for root in _document_roots():
        try:
            parts = path.relative_to(root).parts
        except ValueError:
            continue
        if len(parts) >= 2 and parts[0] == storage.SPACES_DIR:
            return tuple(parts[:2]) != tuple(own)
    return False


def _another_spaces_pages(path: Path, here: str) -> bool:
    """Whether *path* is in the fetched pages of a Knowledge library that is
    not *here*'s (``<data dir>/knowledge_provenance/<library>/``); an owner's
    library's pages are another's only to a space that is not the owner's."""
    from kazma_core.paths import data_dir
    from kazma_core.stores.knowledge import library_of_space

    try:
        parts = path.relative_to((data_dir() / "knowledge_provenance").resolve()).parts
    except (ValueError, OSError, RuntimeError):
        return False
    if not parts:
        return False
    marked = "." in parts[0]
    return not library_of_space(parts[0], here) and (marked or bool(here))
