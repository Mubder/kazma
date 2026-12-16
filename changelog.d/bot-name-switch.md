## Disconnecting GitHub turns the bot's name off (2026-12-16)

**Settings** · The switch for the bot's name on commits is stored as on or off, and an older text value reads right.

Disconnecting GitHub stored the word "false", which was read as on, so commits kept the bot's name. A settings restore also listed this switch as changed every time; it now lists it only when it is.
