## Putting files back in the IDE asks first (2026-12-16)

**Security** · Rejecting a patch in the IDE's review, or restoring a checkpoint, now asks for your approval like a save or a delete does. It used to change the files at once, so an API token that could not save a file could still roll files back or delete one.

There is one card for the whole restore. It lists each file and what happens to it, and the approval holds only while those files stay as they were. Kazma can also undo its own patch this way when you ask it to, with the same card.
