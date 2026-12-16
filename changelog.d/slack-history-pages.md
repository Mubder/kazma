## Slack polling follows all pages of new messages (2026-12-15)

**Chat apps** · Messages are queued oldest first across pages.

A saved channel cursor prevents routine replay on restart. A full queue leaves the message pending. A channel with no cursor yet (its first poll, or a new bot token) starts from its newest message and answers nothing older. A channel with no messages yet starts from the moment it is first read, so its first message is answered.
