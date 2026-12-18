## Wait for indexing before deleting a document (2026-12-18)

**Documents** · When Knowledge is unavailable, deletion now waits for a pending add and refuses to archive a document that would remain searchable.

The delete reads the document and the libraries that hold it under the same document hold a first publication takes, so a library record still being written is waited for instead of missed.
