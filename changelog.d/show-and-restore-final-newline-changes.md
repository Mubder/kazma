## Show and restore final newline changes (2026-12-18)

**Developer** · IDE comparisons now show final newline changes and checkpoint undo restores the original ending.

A file ending in `abc` now differs from one ending in `abc` followed by a line break. The checkpoint view marks the missing newline so undo can restore it.
