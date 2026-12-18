## The guides and the installer say what Kazma does (2026-12-18)

**Install** · The installer, the Packages tab and the guides no longer say that `/research` does not exist, that Kazma's port is 8000, that skills live in `kazma-skills/manifests/`, that Temporal resumes a crashed swarm run, or that Word and Excel files need LibreOffice.

`/research deep <topic>` becomes a chat turn to the same agent (FAQ, glossary, troubleshooting, environment variables). Kazma's port is `KAZMA_PORT`, else 9090, for `kazma serve`, `kazma-web` and the swarm and gateway commands, and `ui.host` and `ui.port` are gone from the configuration reference: nothing read them. Kazma's skills load from `kazma-skills/kazma_skills/native/`; `skills.path` is read by nothing. With Temporal a crashed swarm run is still held as an unknown outcome and never run again: what Temporal adds is a history per run. LibreOffice reads old `.doc`, `.xls` and `.ppt` files, makes Office files into PDFs at high fidelity and draws Arabic PDFs well; `.docx`, `.xlsx` and `.pptx` are read without it.

<details>
<summary>For developers</summary>

A review of the setup-guide training data found these rows teaching what the docs and `install_components.py` said. The texts now follow `slash_turns.py`, `server_port.py`, `native_loader.py`, `task_store.requeue_orphaned_running` and `documents/parsers/__init__.py`. Linux installs only LibreOffice Writer (`system_deps.PACKAGES`), so the office part says it reads Word files only there.

</details>
