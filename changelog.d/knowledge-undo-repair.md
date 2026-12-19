## Undo a repair if its final save fails (2026-12-18)

**Documents** · A failed index repair now withdraws its unrecorded text and no longer counts the same document as both repaired and failed.

A repair's publication is settled only when the Documents transaction around it ends: when that final save fails, the text it wrote into the library is taken out again and the report counts the document as failed only.
