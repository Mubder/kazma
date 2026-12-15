## Sign-in limits simultaneous password checks (2026-12-15)

**Security** · Up to four password checks run at once per server process. A sign-in that arrives while all four are busy is told to try again, and never counts as a failed attempt.

Invalid sign-in callbacks no longer produce an exception trace for every request.
