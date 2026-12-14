## Regex linearity: telegram inline-code sweep check (2026-12-14)

**Developer** · Added hostile-input linearity checks for the Telegram inline-code regex to the S8786 regex sweep.

The `kazma_gateway.telegram_format._INLINE_CODE_RE` pattern is now exercised by
`tests/test_sonar_regexes_linear.py::test_hostile_inputs_finish_at_once` against
backtick-heavy input, so the pattern stays linear as the code evolves.
