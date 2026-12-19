## Restore leaves other writers’ hard links in place (2026-12-19)

**Documents** · A failed restore now checks which files it actually moved. If a destination could belong to another writer, Kazma keeps it and asks you to check it by hand.

Undo checks the journal and the original staging name before removing a destination. A link made before the move survives repeated recovery attempts.
