## A flood of failed sign-ins no longer locks everyone out (2026-12-14)

**Security** · A full table of failed sign-ins never refuses a sign-in by itself, the owner's included.

Kazma counts failed sign-ins per address (an IPv6 network by its /64) in tables of at most 4,096 entries. When every entry was near its limit, a full table refused each new address, so a stranger with 4,096 IPv6 /64 networks and five wrong attempts from each could keep the owner and every member from signing in, even with the right secret or password. A full table now makes room fairly: entries with no recent failure go first, then the network holding the most entries gives up its oldest one. A flood drops its own entries, a single address keeps its count, and a right sign-in from a new address always goes through.
