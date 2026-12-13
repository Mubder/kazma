<!-- AGENTS.md, piece 15g-bench-spend. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
**Budget admission for model calls**

- Require `--stop-usd` before model use or accepting `--prices`. Reject uncapped requests at the transport too (`open_spend_cap`, `check_spend_args`, `tests/test_bench_spend_third_review.py`).
- Cover answers, judges, translation, extraction, writes, provider recording, real-use runs and recall-block answers. Exempt replays without model calls (`tests/test_bench_spend_third_review.py`).
- Open the poisoning answer cap after selecting the endpoint and before reading cases. Require a stop unless `--no-probe` applies (`tests/test_bench_spend_vertex_key.py`, `tests/test_bench_spend_second_review.py`).
- Strip repeated openai/, google/ and models/ prefixes via `bench_spend.price_name`. Refuse unknown prices and models outside the write’s `Spend.models` (`tests/test_bench_spend_second_review.py`).
- Price each model separately through `Spend.price_for`. Overrides may only increase listed rates. Reject lower components with `SpendPriceError` (`scripts/longmemeval_facts_pilot.py`).
- Require recorded prices and bounded reasoning in `PRICES` and `THINKING_IN_LIMIT`. Refuse unverified models before sending (`scripts/longmemeval_bench.py`, `tests/test_bench_spend_third_review.py`).
- Require explicit `enable_thinking: false` for qwen3.7-plus and any model in `bench_spend.THINKING_OFF_ONLY` (`tests/test_bench_spend_thinking_off_only.py`).
- Charge cached input as uncached for qwen3.7-plus and gemini-3.8-flash. Keep rate sources alongside `PRICES` in `scripts/longmemeval_bench.py` (`tests/test_bench_spend_thinking_off_only.py`).
- Use global for Agent Platform 3.x models. Preserve Google API-key and Bearer headers without inspecting credentials in the guard (`tests/test_bench_spend_vertex_key.py`, `tests/test_vertex_key_models.py`).
- Record model, output limit and reasoning switch or effort in each answer run’s `reader_config` (`tests/test_bench_spend_thinking_off_only.py`).

**Reserve and settle each HTTP request**

- Route `Chat`, `CountingClient`, `CachedModel` and `_Capped` through `scripts/bench_spend.py`. Reserve every supervisor call, retry and enlarged resend separately (`tests/test_bench_spend_per_request.py`).
- Register request transformations such as `keep_tool_rounds` with `bench_spend.shape_requests`. Apply them before reservation so the reserved body matches the transmitted body (`tests/test_bench_spend_vertex_key.py`).
- Estimate uncached input from body characters divided by `CHARS_PER_TOKEN` (2). Reserve full output at the model’s rate (`scripts/longmemeval_bench.py`, `scripts/longmemeval_facts_pilot.py`).
- Read provider-specific output limits, defaulting to 65,536 tokens. Multiply by `n` or candidate count (`bench_spend._output_limit`, `tests/test_bench_spend_sixth_review.py`).
- Refuse provider-fetched content of unknown size via `bench_spend.unbounded`. Distinguish inline data and replayed tool arguments from remote attachments (`tests/test_bench_spend_eighth_review.py`).
- Include in-flight reservations in the cap. Refuse unaffordable requests before sending, count `refused` and raise `SpendRefusedError` as a connection failure (`tests/test_bench_spend_per_request.py`).
- Settle once using response usage or the last streamed usage. Release and charge under one lock. Report per-model list-price spend (`tests/test_bench_spend_per_request.py`).
- Charge the reservation for missing usage, 5xx or possible delivery after timeout. Release on 4xx and failed connections before sending (`scripts/bench_spend.py`).
- Warn, count `overruns` and stop at the first overrun. Already in-flight requests can still exceed reservations (`tests/test_bench_spend_second_review.py`).
- Check `spend.stopped` throughout write loops. Stop on reaching the cap, model refusal or overrun even below the spending limit (`tests/test_longmemeval_facts_pilot.py`).
- During timed questions use only the designated reader. Disable supervisor routing, live-client substitution and failover (`tests/test_bench_spend_second_review.py`).

**Process-wide transport checks**

- Install `bench_spend.guard_process` for capped runs and upon capped `CachedModel` construction. Reject clients that cannot reserve individual requests (`tests/test_bench_spend_third_review.py`).
- Check HTTPX transports across new clients, rebuilds and key switches. Allow unreserved requests only for loopback GET and HEAD (`bench_spend.unreserved_refusal`, `tests/test_bench_spend_second_review.py`).
- Keep capped scripts on HTTPX exclusively. The process guard cannot intercept other clients (`tests/test_bench_spend_clients.py`).
- Stop for refused model requests. Log and count unrelated refusals separately in `refused_other` without stopping (`bench_spend._guard_refusal`).
- Default `HF_HUB_OFFLINE` and `TRANSFORMERS_OFFLINE` on while guarded. Restore transport and environment state after each test (`bench_spend.guard_process`, `tests/conftest.py`).

**Private real-use runs**

- Give real-use runs their own budget. Check private and judge models before loading Playwright. Share `longmemeval_bench.SPEND` across both (`tests/test_bench_spend_fourth_review.py`, `tests/test_bench_spend_fifth_review.py`).
- Put `scripts/bench_spend_child/sitecustomize.py` first on the child’s PYTHONPATH. Redirect provider-origin requests to the parent proxy while retaining the configured provider endpoint (`tests/test_bench_spend_fifth_review.py`).
- Forward only configured model requests through `SpendTransport`. Reserve each against the shared limit and account for streamed responses (`scripts/bench_spend_proxy.py`).
- Isolate home, APPDATA and CLOUDSDK_CONFIG. Retain the model cache through HF_HOME. Disable LiteLLM via `KAZMA_LITELLM=0` (`scripts/memory_real_use.py`, `tests/test_bench_spend_seventh_review.py`).
- Strip inherited proxy variables and set `NO_PROXY=*` to suppress registry proxies (`scripts/bench_spend_proxy.py`, `tests/test_bench_spend_sixth_review.py`).
- Restrict child network connects and UDP sends to the proxy, private install’s loopback port or its own listening endpoints (`scripts/bench_spend_child/sitecustomize.py`).
- Permit lookups only for loopback addresses and exact localhost. Cover Windows ConnectEx and WSASendTo alongside Python socket audit events (`scripts/bench_spend_child/sitecustomize.py`).
- Require an actual listening stream socket covering the destination. Reject matching ports on other addresses and UDP sockets (`tests/test_bench_spend_eighth_review.py`).
- Report refusals once per kind and port on stderr. Count every refusal under `fence_refusals` in each language report (`tests/test_bench_spend_eighth_review.py`).
- The startup hook covers only Python processes honoring PYTHONPATH. Keep provider keys away from isolated Python and native children (`scripts/memory_real_use.py`, `ChildCap`).
- Keep independently credentialed local relays stopped during real-use runs. Native programs and isolated Python bypass the child hook (`scripts/memory_real_use.py`, `ChildCap`).
- Watch the ledger throughout setup, runtime and shutdown drain. Stop on watcher failure, unreadable data, unpriced rows or completed turns without entries (`tests/test_bench_spend_fifth_review.py`).
- Price ledger rows individually. Stop if calls exceed forwarded plus refused requests or costs exceed proxy accounting beyond tolerance (`ChildCap.cross_check`, `tests/test_bench_spend_fifth_review.py`).
- Check the limit after each language and before starting another. Include judge refusals and setup failures caused by the cap (`tests/test_bench_spend_fifth_review.py`, `tests/test_bench_spend_sixth_review.py`).
- On stop terminate the whole child tree. On Windows start suspended and assign a Job Object before resuming (`scripts/child_tree.py`, `tests/test_bench_spend_fifth_review.py`).
- On POSIX signal the original process group only while a tracked member belongs. Never rediscover processes by PID. Report survivors (`scripts/child_tree.py`).

**Partial reports**

- Use `write_answer_run` to save stopped runs separately as `*_stopped.json` with spend and `stopped=true`. Exit 3. Reject stopped benchmark results via `benchmarks_page._result` (`tests/test_bench_spend_second_review.py`).
- Preserve previous results even when spending stops through exceptions. Write other interruptions including Ctrl+C to `*_interrupted.json` with accrued spend (`memory_real_use.write_report`, `tests/test_bench_spend_sixth_review.py`).
