## Honor exact end times for recurring tasks (2026-12-18)

**Chat** · A timed RRULE stops at its specified instant, while a date alone includes the full local day.

A daily task scheduled for 17:00 will skip the final day if its UTC cutoff is 09:00 that day and the schedule uses UTC. An occurrence exactly at the cutoff still runs.
