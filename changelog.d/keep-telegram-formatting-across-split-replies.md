## Keep Telegram formatting across split replies (2026-12-18)

**Chat apps** · Long formatted messages preserve nested tags, escaped characters and emoji across message boundaries.

Each Telegram message closes open formatting tags and reopens them in the next chunk. The split accounts for the space those tags need alongside the text.
