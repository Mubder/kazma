## Updates keep working after the move to the KazmaAI organization (2026-12-13)

**Install** · `kazma update` accepts releases from both the current GitHub address and the KazmaAI organization's.

After the repository moves, GitHub serves release files from the new address and new releases are signed by the new owner's release workflow. The updater accepts files from either address, and the signature check accepts either owner's release workflow as long as the certificate names that same owner's repository. A release from any other owner is refused before anything is downloaded.
