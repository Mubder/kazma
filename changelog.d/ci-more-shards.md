## Pull request checks finish sooner (2026-12-16)

**Developer** · CI runs the test suite in twelve shards instead of six (three on a pull request) and the browser tests in eight instead of four.

One slow check, the count of structural debt, used to pass its two-minute limit on CI. Its process ended and about 50 other test files were run again, one after another, in most runs. It now reads each file once, takes about a third of the time, and finds exactly the same.
