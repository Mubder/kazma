## Preserve the order of removals during repair (2026-12-18)

**Documents** · Finishing an earlier removal no longer creates a false conflict with a later add when restoring backed-up documents.

When the index reconcile finishes a removal the Documents store recorded after the copy a restored library holds, the removal keeps the place in the document's order it was recorded with instead of taking a new one, so a later add of the document stays the newer one.
