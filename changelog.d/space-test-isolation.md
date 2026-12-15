## Settings and space file tests run independently (2026-12-15)

**Developer** · Running the chat adapter tests before Settings no longer starts chat connections with test credentials.

The container test reads the file through the runtime's mount path on Linux and Windows. It still requires a successful read from the active space and checks that the other space's text stays out.
