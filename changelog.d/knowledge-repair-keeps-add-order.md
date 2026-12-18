## Keep removed documents out of search after repeated restores (2026-12-18)

**Documents** · Repair now keeps the original order of a document's addition to Knowledge. Restoring older copies in sequence could make a repaired entry appear newer than a later removal and bring its text back into search.

When the index reconcile publishes a recorded add again, it keeps that add's own place in the document's order, after one repair or several and when the document's text is cut into chunks differently, so a removal recorded after it still wins.
