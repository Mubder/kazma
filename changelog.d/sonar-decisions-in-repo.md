## SonarCloud decisions now live in the repository (2026-12-19)

**Developer** · Every SonarCloud decision is kept in scripts/sonar_decisions.jsonl, and scripts/sonar_decisions.py can check and restore them.

When the SonarCloud project was created again on 17 December, the decisions made on 14 December were lost and the count jumped from 0 to 1,107 issues. The 1,099 restored decisions are now in the repo with no SonarCloud issue keys, which change whenever a project is recreated, plus proposed decisions for 11 of the 16 findings that matched nothing saved. `check` reads the open issues from SonarCloud's public API and exits non-zero unless every one is decided, and 2 when SonarCloud cannot be read at all. `restore` only prints until `--apply`, which writes through the sonar command so no token is read, printed or stored here. A decision applies only when the rule, the file and the flagged line's hash all match, so changed code is judged again.
