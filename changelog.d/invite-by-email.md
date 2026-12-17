## Invite a person by email (2026-12-17)

**Spaces** · Type a person's email on People and Kazma sends the invitation from your own mail account.

- **The invitation is tied to the address.** One email has one account. The link works once, for 24 hours unless you choose another time, 72 hours at most. An invitation with no email works as before.
- **The email** goes from the account you connected in Settings, in English or Arabic. It holds the link and how long it works, and no name. If no account is connected or the send fails, People says why and the link is there to copy. An email whose end nobody knows is never sent again by itself; **Send again** is yours to press.
- **They set up a second sign-in step while joining**, and nothing else of Kazma answers their account before that. People who have accounts already are asked to add one and go on working.
- **A lost phone is signed out when a second factor is reset.** Before, it stayed signed in, and whoever held it could set up their own authenticator and lock the person out. Now the reset, `kazma account second-factor off` and turning it off yourself all end the other sessions, and only a fresh sign-in with the password sets up the next one.
- **Turning a second factor on asks for the account's password**, so a device that is only signed in cannot put its own authenticator on. Resetting one for a lost phone offers, ticked, to switch off their chat apps until they sign in again.
- **Once you have a second factor, its code is needed** to invite by email, send again, set a person's email or reset their second factor.
- **They sign in with their name or their email.** A refused sign-in never says which emails have accounts.
- **You are told** when an invitation is sent, when someone joins, and when one runs out unused. People shows each address masked, with **Send again** and **Revoke**, and **Set email** gives one to a person who joined before.
- **The email is the person's data.** It is in their export, goes when they are deleted, and is in no log.

It needs `KAZMA_PUBLIC_URL`, the https address people open. The guide is in [Spaces](https://kazma.ai/docs/guide/spaces/#invite-by-email).
