## Every loopback address is this computer to Kazma's peer checks (2026-12-14)

**Security** · A program on this computer is judged the same whichever loopback address it connects from.

While Kazma's tools run at Windows' Low integrity level, Kazma refuses a request from a program below its own level. That check looked up only three loopback addresses, so a tool that connected from another one, such as 127.0.0.2, passed it, and with `KAZMA_TRUST_LAN=1` it was signed in as the owner. One rule now decides whether a peer is loopback (every address of 127.0.0.0/8, `::1` and their IPv4-mapped forms), and the integrity check, the automatic sign-in on this computer, the local-network sign-in, the rebinding check and the local activity check all ask it. A loopback address is never taken for a device on the local network, and a peer at the server's own address is looked up too.
