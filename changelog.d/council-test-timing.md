## Council and Cloudflare pass tests pass on any runner (2026-12-18)

**Developer** · Three tests that failed on slow CI runners now wait for what happened, not for a time.

- A council read while its driver ends is read as the driver left it. Before, a page that read it at that moment could say "interrupted" for a council that had just ended or paused at its limit, until the next change.
- A read of Cloudflare's keys that started before the check was saved again is still waited for at a stop. In the tests, those reads finished in the next test.
