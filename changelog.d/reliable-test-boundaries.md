## Four tests that failed now and then are fixed at their cause (2026-12-14)

**Developer** · Four tests that failed on a busy machine now hold their own state, read the clock they set, or say why they failed.

The device deletion test starts with its own settings and session lifetime. The container test reads its file openly, so a missing mount fails with its error instead of an empty run. Reply footer tests cross midnight in both languages. Windows snapshot tests cover long Git pack paths.
