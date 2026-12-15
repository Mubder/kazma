## Protect edits made during restore and undo (2026-12-15)

**Settings** · Both actions require the preview digest when applied through the settings API.

A changed setting invalidates the preview. The settings and undo record are checked and saved in one transaction, including rows removed by undo.
