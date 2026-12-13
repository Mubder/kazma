## Pull requests run affected tests and main runs the full suite (2026-12-13)

**Developer** · A pull request runs the tests and specialist jobs its change can affect; preview them with `python scripts/prepush.py --list`.

Source and register checks run on every pull request. Specialist jobs such as the runtime matrix, install and upgrade drills, Postgres and the document worker run only when their paths change, and still report their required checks. Shared interface changes run every browser test. Add the `full-ci` label to request every job. Pushes to main coalesce so only the newest commit gets the full run, and a nightly run covers everything. A failing main opens or updates one issue that closes on recovery.
