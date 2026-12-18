## Return a failure for unknown CLI subcommands (2026-12-18)

**Developer** · Unknown docs, project and completion subcommands now return a nonzero exit code.

Scripts can detect a misspelled command from the exit status while the terminal still lists the available commands.
