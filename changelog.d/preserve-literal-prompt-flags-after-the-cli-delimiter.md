## Preserve literal prompt flags after the CLI delimiter (2026-12-18)

**Developer** · Arguments after the double dash remain prompt text in ask and ACP.

For example, `kazma ask -- --no-banner` passes the flag through as prompt text. ACP also distinguishes its own option from literal prompt content.
