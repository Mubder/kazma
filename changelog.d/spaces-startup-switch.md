## Kazma checks the Spaces setting before serving requests (2026-12-15)

**Spaces** · A failed settings read at startup can no longer put members in the owner's space.

During a database outage, Kazma reads the Spaces setting from its local copy before starting chat apps in read-only mode. If a settings read fails, Kazma raises an alert and retries once. If the setting remains unreadable, startup stops before anyone can sign in.
