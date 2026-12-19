## A disconnected restore leaves later restores intact (2026-12-19)

**Documents** · PostgreSQL restore now records table identities through the session holding the restore lock. If ownership is uncertain, including in an older unfinished journal, Kazma lists the tables to check by hand.

Recovery now keeps tables whose identity could have been recorded after another restore took over, including entries in older journals.
