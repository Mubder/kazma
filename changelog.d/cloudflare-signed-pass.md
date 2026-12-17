## Kazma checks Cloudflare's signed pass (2026-12-17)

**Security** · Behind Cloudflare Access, a member is answered only when Cloudflare's signed pass names their own email.

Off unless the owner turns it on, in Settings, People, with the team's address and the application's audience tag.

- **It signs nobody in.** It is compared: with the invited email at the join, and with the account's email on every page, request and live connection afterwards. Someone on the Cloudflare list who learns another member's password cannot use it, and a forwarded invitation makes no account.
- **Only the signed pass counts**: Cloudflare's own signature with the team's published keys, this team, this application, in time, and a person's email. The plain email header, which any program can write, is never read.
- **The owner never needs it.** Their password and code work on the computer itself when Cloudflare is down.
- **The chat apps' webhooks and the health page go on**, each by the proof it already carries.
- When Cloudflare's keys cannot be read, members are refused and the owner is told once. `kazma doctor` and the security report say whether the check is on and whether the keys can be read.

The guide is in [Spaces](https://kazma.ai/docs/guide/spaces/#check-cloudflares-signed-pass).
