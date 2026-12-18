## Preserve exact storage limits when editing a space (2026-12-18)

**Spaces** · Editing an unrelated limit preserves byte values even when they are a fraction of a MiB.

Both editors now show fractional MiB without rounding to whole units. Changing a turn allowance leaves even a one-byte storage limit intact.
