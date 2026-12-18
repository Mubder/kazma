## X automatic replies can run on the owner's override (2026-12-18)

**Security** · The administrator can let X automatic replies post before the release qualification, at his own risk, with every other check still in force.

The owner's decision of 18 December, in his words: "Owner override switch". In Settings → X → All settings, beside Mode, **Allow automatic replies without the qualification (my own risk)** opens Kazma's own confirmation before anything changes. While it is on, X Agent shows "Automatic replies are on without the qualification" with a link to turn it off.

<details>
<summary>What it waives, what it never waives, and where it is recorded</summary>

- It waives only the release evaluation's four holds: `evaluation_missing`, `evaluation_stale`, `evaluation_unverifiable` and `informative_miss_unproven`.
- It never waives a drafts-only job, stance checking off, X's written permission and the opt-out disclosure, the publishing controls and Pause all X writes, a subject without automatic permission, a reply check that is not a pass, the caps or the kill switches.
- It is bound to the verified X account and to the version of the warning's words. Another account, new words, or any restore after it was turned on void it: a migration import, a whole-install restore from the universal backup, or a Postgres point-in-time restore. Every universal backup now carries `restored_from_backup.json` in its assets, so a restore lays it in the data folder, and `kazma restore postgres` writes it there; the restored install's first start pauses X publishing until the account is tested again and resumed, as a migration import already did. A migration whose settings come whole from a Postgres dump now pauses X too.
- It is Kazma's own record, not a setting: a settings backup leaves it out, a restore or an import never writes it, and every generic settings writer refuses it. It is read from the settings store only, never from the `kazma.yaml` fallback. Only the administrator's `PUT /api/x/reply/owner-override` sets or clears it, and turning it on needs `confirm: true` and the warning's version.
- Each reply it releases keeps the waived hold, who accepted the override and when, in its Conversations row, its publication and the X audit log. Conversations and X Agent's Activity mark it "owner override".

</details>
