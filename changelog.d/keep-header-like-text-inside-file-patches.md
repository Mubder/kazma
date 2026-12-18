## Keep header-like text inside file patches (2026-12-18)

**Developer** · Patches preserve replacement lines starting with two plus or minus signs.

For example, replacing a line with `++counter` now writes the increment. Inside the hunk, the leading plus sign marks the addition and both remaining signs belong to the file.
