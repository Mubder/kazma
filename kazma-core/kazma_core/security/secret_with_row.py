"""A secret written for a row is kept only if the row is (2026-12).

Kazma keeps a secret in its vault and, beside it, a row that names it: a
settings row holding ``vault://cfg:<key>``, an MCP server's pointer, a mail
account added in Settings (``email.account.<alias>.password``). The secret
was written first and the row second, and nothing undid the first when the
second did not happen:

* adding a mail account whose row was refused (a server name typed as a
  ``vault://`` pointer, a store that was away) left its password in the
  vault, under a name no row listed: Settings could not show it or remove it;
* a Settings save refused with "Settings changed. Reload and review" had
  already written its new keys: the pointer the old row held named the new
  key, so the refused save took effect anyway;
* an MCP server list whose save failed (a later server refused, the store
  away) kept the secrets of the servers before it.

The rule: a writer that keeps secrets for a row opens
:func:`secrets_follow_the_row` around the secrets and the row, and says
:meth:`RowWrite.kept` once the row is written. Each vault write in the block
notes how to put back what it replaced (:func:`note_secret_written`: the
value before, or none); when the block ends without the row -- an exception,
a refusal, a lease already held -- the notes are played back, newest first,
and every secret is as it was. A vault write with no block open (a secret
the vault itself is the record of: a main mail account's tokens, a space's
own key) notes nothing.

Blocks nest: a write belongs to the innermost block open, whose row is the
one that names it. A block whose row was kept drops its notes; an outer
block's failure does not undo a secret whose own row was written.
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

__all__ = ["RowWrite", "note_secret_written", "secrets_follow_the_row"]


@dataclass
class RowWrite:
    """One block of :func:`secrets_follow_the_row`: the secrets written in it
    (what each one replaced) and whether the row that names them was kept."""

    undo: list[tuple[str, Callable[[], None]]] = field(default_factory=list)
    row_kept: bool = False

    def kept(self) -> None:
        """The row naming this block's secrets is written: keep them."""
        self.row_kept = True


_OPEN: ContextVar[RowWrite | None] = ContextVar("kazma_secret_with_row", default=None)

#: What putting a secret back can raise: the vault's database
#: (``sqlite3.Error``), its file or a scope that refuses it (``OSError``,
#: ``PermissionError``), a key or a space it will not write with
#: (``ValueError``: ``VaultKeyMismatch``, ``SpaceKeyMissing``), and a write
#: said to have failed (``RuntimeError``: mail's ``VaultWriteFailed``).
_PUT_BACK_FAILURES: tuple[type[Exception], ...] = (sqlite3.Error, OSError, ValueError, RuntimeError)


def note_secret_written(name: str, undo: Callable[[], None]) -> None:
    """Record that the vault secret *name* was just written, and how to put
    back what it replaced. Nothing when no block is open."""
    block = _OPEN.get()
    if block is not None:
        block.undo.append((name, undo))


def _play_back(block: RowWrite) -> None:
    """Put every secret of *block* back as it was, newest first. A secret
    that cannot be put back is said (WARNING, its name only), never raised
    over the failure that ended the block: :data:`_PUT_BACK_FAILURES`, what
    a vault write raises."""
    token = _OPEN.set(None)  # putting a secret back is no write of a new block
    try:
        for name, undo in reversed(block.undo):
            try:
                undo()
            except _PUT_BACK_FAILURES:  # said, and the next one is still put back
                logger.warning(
                    "[vault] the secret %s, written for a row that was not kept, could not be put "
                    "back as it was", name, exc_info=True,
                )
            else:
                logger.info("[vault] the secret %s is put back: its row was not kept", name)
    finally:
        _OPEN.reset(token)


@contextlib.contextmanager
def secrets_follow_the_row() -> Iterator[RowWrite]:
    """Open a block for secrets written for one row. Say ``.kept()`` once the
    row is written; a block that ends without it puts its secrets back."""
    block = RowWrite()
    token = _OPEN.set(block)
    try:
        yield block
    finally:
        _OPEN.reset(token)
        if not block.row_kept and block.undo:
            _play_back(block)
