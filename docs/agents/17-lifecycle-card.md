<!-- AGENTS.md, piece 17-lifecycle-card. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 17. Lifecycle Status Notifier (`kazma-core/kazma_core/lifecycle_notifier.py`)

**A. Routing**

- Send `notify_lifecycle` only through existing bus adapters selected by `notifications.ops.channels`. Empty selects all configured platforms. Filter fanout via `bus_send_targets()`.
- Use ops group route for Telegram groups and `NullBusAdapter` without platforms or under pytest. Keep clients independent of `gateway.start` and `gateway.stop` (`tests/test_lifecycle_start_card.py`).

**B. Startup and shutdown**

- Isolate all four `app.py` lifecycle sites independently. Record boot and shutdown at entry regardless of announcement preferences. Read prior run before stamping (`_record_boot`).
- On gateway failure send `startup_failed` with detail. At startup end launch `announce_started` via `spawn_background` with build, model and connection report (`tests/test_lifecycle_start_card.py`).
- Wait up to `CONNECT_WAIT_S` (45 seconds) for adapter outcomes, abandoning on shutdown. Report each result and reason on one start card (`tests/test_lifecycle_start_card.py`).
- Classify shutdown before previous boot as unclean. Count downtime to startup completion before waiting. Detect restarts within configured 60-second default, zero disables. `test_the_wait_for_the_adapters_is_not_downtime`

**C. Connections**

- Use `BaseAdapter.connection_state()` from `ReceiveLog` for `GatewayManager.connection_report()` and status. Distinguish connected, connecting with problem, down and running without evidence (`tests/test_lifecycle_start_card.py`).

**D. Settings**

- Read `get_lifecycle_config()` live, off-loop and without exceptions. Default to started and startup_failed. Empty disables all. Log and ignore unknowns, defaulting when all unknown.
- Write `notifications.lifecycle.events` via Alerts settings. Reject unsupported single-setting events through `parse_lifecycle_events`. Migrate defaults via `RETIRED_DEFAULTS` (`tests/test_lifecycle_start_card.py`).

