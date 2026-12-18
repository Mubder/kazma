## Use the majority newline style in mixed files (2026-12-18)

**Developer** · Text edits and checkpoint restores choose the more common line ending and retain the existing CRLF tie rule.

Both the in-memory text reader and the on-disk byte probe count each CRLF pair once. A file containing two LF breaks and one CRLF break stays LF.
