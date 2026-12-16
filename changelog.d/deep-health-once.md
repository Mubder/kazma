## The deep health check runs once for everyone who asks (2026-12-16)

**Security** · Many requests to `/health/deep` at the same moment now share one run of its checks.

Each used to start its own, which could use up the server's workers. A saved answer that says Kazma is unhealthy is also sent as a failure now; it was sent as a success for up to 30 seconds.
