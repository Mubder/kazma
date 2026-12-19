## Document backup cleanup preserves recovery copies (2026-12-19)

**Documents** · A stale writer marker in a manually named recovery folder can no longer cause cleanup to delete the copy.

The sweep checks the complete generated folder name again after removing the deletion suffix. An unrelated folder with a copied marker stays in place.
