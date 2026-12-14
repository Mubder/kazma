## A document upload is closed off the event loop (2026-12-14)

**Documents** · Receiving an upload no longer writes to disk on the server's event loop.

The upload was spooled through a buffered file whose last chunk (or a whole upload under 8 KiB) was written when the file closed, and that close ran on the event loop. The file is now opened, written and closed in a worker thread, as the history import already does. The off-loop check now names `os.fdopen` beside `open`, with a negative control.
