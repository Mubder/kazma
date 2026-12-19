## Remove deleted documents in the first repair pass (2026-12-18)

**Documents** · A deletion that finishes while repair is waiting now clears the restored search entry in that same pass.

The repair sweep reads the document's record and the library's rows again inside the document's hold, so a delete that ended while the sweep waited for the hold is seen there and its text removed.
