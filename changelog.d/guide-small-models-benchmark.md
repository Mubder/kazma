## A small local model was measured as a setup guide (2026-12-17)

**Install** · The Benchmarks page now says whether a small model on your own computer can guide setup and repairs: not yet, so Kazma bundles none.

The best of five small generators, Qwen3-1.7B, found the right topic in 19.3 % of trials across English, formal Arabic, Kuwaiti and mixed questions, and got the topic, component, diagnosis and next action all right in 5 of 600. Kazma's own memory models found the topic in 94.0 % (Light) and 94.5 % (Standard), but their examples cover the same 43 topics as the test, so new questions are not measured yet. Setup help stays fixed guidance in wording the owner reviewed. The scenarios, every trial and the scripts that rebuild the tables are a download on kazma.ai.

<details>
<summary>For developers</summary>

The section is written by `scripts/benchmarks_page.py` from `tests/fixtures/guide_bench/published.json`, whose numbers are copied from the package's RESULTS.md; a percent that is not its own count, or a file that would make a sentence untrue, is refused. The package is `kazma-guide-phase0-benchmark.zip` (SHA-256 `a828eada63982ac53f6b03950ddddc9efe2306f9a3f90caa98194b516c706d26`), built deterministically; inside it, `python -IB runner/summarize.py` and `python -IB results/rebuild.py` rebuild every table from the recorded trials.

</details>
