## Document backups check every file, a parse is readable only when ready, and failures are said (2026-12-17)

**Documents** · Backups never keep a damaged file in place of a good one, Retry runs a document once, and a scan nobody could read is never "ready" with nothing in it.

A document backup now checks each original and each processed copy against the fingerprint the library recorded for it. A file damaged on disk makes the backup fail and say which file, and the older backups that still hold the good copy are kept. A restore and a moved install check the same. Two spaces holding the same file no longer fail each other's backup, and with the job queue on Postgres a backup now requires every ready document's processed copy.

Pressing Retry twice (or on the page and on the Dashboard) gives one retry, not two runs of the same document. Once a retry succeeds the failure is closed on the Documents page and the Dashboard, and the Dashboard counts every failure, not only the newest fifty.

What a document says is readable once its processing is checked and finished: a cancelled or failed run is never read or indexed. A step that hangs no longer holds its document for ever; another worker takes it over. A document whose last check passed is parsed instead of being given up.

A scan with no text that OCR could not read now fails with a reason and a Retry instead of being ready and empty. Pages OCR could not read, a sheet cut at its row limit and spreadsheet formulas with no saved result are said on the document's status, its content and its indexing. Pie and doughnut charts in generated spreadsheets keep their labels.

In chat, the document list goes page by page and finds a document by a word of its name, so the oldest upload can be reached, and naming a picture such as receipt.png or إيصال.jpg brings your documents into the turn.
