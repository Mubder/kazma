## Restored documents return to Knowledge with Spaces enabled (2026-12-19)

**Documents** · Index repair can read the published document on PostgreSQL when row security is armed.

Kazma reads the manifest before taking the document lock. It checks the owner, version and any later removal again under that lock before publishing.
