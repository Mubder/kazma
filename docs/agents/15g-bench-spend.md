<!-- AGENTS.md, piece 15g-bench-spend. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
- **A paid benchmark run's stop holds for every request sent** (2026-12-03,
  the review of the A0/B1 fixes). The stop leaked where a wrapper reserved
  one call and the client under it sent more: LongMemEval's own turn
  (`_answer_turns`) was never reserved nor counted (A1 dev's 433 turn calls,
  $0.47 of its $1.14, were missing from its bill), and Kazma's provider
  resends a cut-off answer with its limit doubled and retries rate limits
  under the one reservation. Every priced client now sends through
  `scripts/bench_spend.py`: each HTTP request reserves its worst case (its
  body's characters as prompt tokens, uncached, and its whole output limit)
  before it is sent and settles to its own usage; past the stop it is never
  sent (`SpendRefusedError`, counted in `refused`). A 200 with no usage, a
  5xx and a timeout after sending are charged their reservation; a 4xx and
  a connection never made are released. `Chat` (readers and judges), the
  turn's `CountingClient(spend=...)`, the writes' `CachedModel` and the
  recorder's `_Capped` all use it, so a turn's calls are capped however many
  its supervisor makes, and the product's resends stay as the product makes
  them (measured, and reserved). A settle releases and charges in one hold
  of the lock. A run stops on `spend.stopped` (reached, or any request
  refused), never on `reached` alone: a refused deep pass reads as an outage
  to the product, and a write waiting for `reached` slept through each
  round and counted it failed. `--prices` needs `--stop-usd` on every
  script (`pilot.check_spend_args`). A run's spend is reported from each
  call's provider usage at list price. Gates:
  `tests/test_bench_spend_per_request.py` (the turn capped and counted, a
  resend past the stop never sent, a failed resend charged, no reservation
  between a release and its charge, a priced `LockedSpend` returns, every
  `--prices` script checks its stop), `tests/test_longmemeval_facts_pilot.py`
  (a refused call stops the run; every write loop stops on `stopped`).
- **A capped run fails closed** (2026-12-03, the second review). A request
  naming a model with no price was sent free; the routing prefix
  (`openai/`, `google/`, `models/`) is dropped before the lookup
  (`bench_spend.price_name`), and a model still unpriced, one a write's
  spend is not for (`Spend.models`), or one whose thinking is not held by
  its output limit (`THINKING_IN_LIMIT`, measured) is refused before it is
  sent; a price is never guessed. A client built after the cap (the
  provider's own rebuild inside a call, a key switch, the registry's routed
  or failover client) escaped it: a capped run (`open_spend_cap` with a
  stop, a capped `CachedModel`) puts one choke point on httpx's own
  transports (`bench_spend.guard_process`), refusing any request no spend
  transport reserved, to any address but a loopback one and to a loopback
  one when it is a model call. The refusal is an `httpx.ConnectError`, so a
  client that falls back on one (the embedder's files, read from their
  cache) does. Inside the question's time the turn asks the reader alone:
  no supervisor route, no live client in its place, failover off. A request
  that cost more than its reservation is logged at WARNING and stops the
  run (`overruns`). A stopped run is no result: `write_answer_run` writes it
  as `*_stopped.json` with `"stopped": true` and its spend, never over the
  result, and exits 3; the page refuses a stopped file
  (`benchmarks_page._result`). The poisoning bench's `answer` is capped
  (`--stop-usd` required unless `--no-probe`) and its `base_prompt` builds.
  Gates: `tests/test_bench_spend_second_review.py` (the five-request probe;
  a later client, a rebuilt provider, a locked route and failover refused or
  never asked; every answer result through `write_answer_run`; every turn
  client in a script capped).
- **Unpriced and uncapped means unrun** (2026-12-03, the third review).
  Every command that calls a model takes `--stop-usd` and refuses to start
  without it (`open_spend_cap`, `check_spend_args`; the answer, judge and
  translate commands, every extract and written, the recorder with
  `--provider`, `memory_real_use.py`'s judge, `recall_block_bounds.py
  --answer`), and a spend with no stop sends no request. A write's requests
  are priced by their own model's list price (`pilot.Spend.price_for`):
  `--prices` may only raise a price, and one below a model's list price is
  refused (`SpendPriceError`); the poisoning bench's deep pass and planting
  reply had shared one triple. A DeepSeek or Qwen run needs its measured
  prices and thinking behaviour in `PRICES` and `THINKING_IN_LIMIT` first.
  The process guard refuses every unmarked loopback POST (not a list of
  paths); a refused request that is no model call (a hub check) is counted
  in `refused_other`, logged, and does not stop the run; a guarded process
  sets `HF_HUB_OFFLINE` and `TRANSFORMERS_OFFLINE` while it is on. A capped
  `CachedModel` puts the guard on when it is made and refuses a client the
  cap cannot hold by request. `tests/conftest.py` undoes the guard after
  every test. Gates: `tests/test_bench_spend_third_review.py` (each model
  at its own price; every function building a `Chat` opens its cap).
- **A real-use run caps the private Kazma too** (2026-12-03, the fourth
  and fifth reviews). `scripts/memory_real_use.py` drives a private install
  in a child process. Its provider calls go through a spend proxy in the
  parent (`scripts/bench_spend_proxy.py`): the child's start-up hook
  (`scripts/bench_spend_child/sitecustomize.py`, first on its
  `PYTHONPATH`) sends every httpx request for the run's provider origin to
  the proxy, Kazma keeping the provider's own address, and the proxy sends
  it on through a `SpendTransport`, reserved against the run's one stop
  (`longmemeval_bench.SPEND`, which the judge reserves on too). What the
  fence holds, exactly (the reviews of 6287371b4 and c8d3dfc4f): in the
  private Kazma and every Python it starts that reads `PYTHONPATH`, the
  same hook's audit hook refuses every `socket.connect`, UDP send and name
  lookup except to the spend proxy's own address, the install's own
  `KAZMA_PORT` at `127.0.0.1` or `localhost`, a socket of that process that
  is listening at that very address (Windows' `socketpair`; a socket of
  ours bound to the same port number elsewhere, or a UDP one, is not) and
  the exact name `localhost` (on Windows the event loop's own `ConnectEx` and
  `WSASendTo` too), whatever client makes it (boto3, Google's sign-in
  fallback, urllib, aiohttp): a relay on this machine holding its own key
  (a debugging proxy, a LiteLLM gateway on :4000) is refused like a
  provider. The child's home, `APPDATA`, `CLOUDSDK_CONFIG` are its own,
  every `*_PROXY` variable is gone and `NO_PROXY=*` (so no registry proxy
  is read), and `KAZMA_LITELLM=0` (`HF_HOME` still names this machine's
  model cache). Each refusal is said once per kind and port on the
  install's stderr and counted in the run's report (`fence_refusals`), so
  a refused service on this machine is not read as one that is down. Not
  fenced: a Python started with `-I` (Kazma's code runner, document
  sandbox and worker, web fetchers; `-I` ignores `PYTHONPATH` and none of
  them honours a switch that would fence it) and native programs
  (Chromium, git, node). None of them is given the provider's key, but
  each could reach a relay on this machine that holds its own: no such
  relay may run during a real-use run (none of the suite's steps starts
  one of these children). The
  bound: the spend passes `--stop-usd` only by requests that cost more than
  their worst case (counted; the run stops at the first). A request's
  worst case counts every output limit's name and `n`; one with a part the
  provider fetches from an address (`scheme://`, Anthropic's
  `source: {"type": "url"}`, Gemini's `gs://` file) is refused
  (`bench_spend.unbounded`).
  The child's ledger is a second line that fails closed
  (`ChildCap.cross_check`): a ledger that cannot be read, a row whose
  model has no price (each row at its own model's price), more calls than
  the proxy sent on or refused, more cost than it counted, or a finished
  turn that left no row stops the run. The watch covers the child's whole
  life, its set-up call and its shutdown's drain included; a watcher that
  fails stops the run. A stop is checked after each language and before
  the next starts, and the judge's own refusal is one: every stop is
  written as `*_stopped.json` and exits 3, also when it ends as an
  exception (a set-up call refused before the next reading); any other
  way out, Ctrl-C included, writes `*_interrupted.json` with the spend so
  far. The child's tree is killed whole (`scripts/child_tree.py`: a
  Windows Job Object, started suspended, its members listed and killed by
  the job; POSIX, the process group recorded at the start, signalled only
  while a member held is in it; no pid is ever looked up again, so a
  reused pid is never touched; survivors said). The private Kazma's model, like the judge's, must be in
  `PRICES` and `THINKING_IN_LIMIT`, refused before Playwright loads.
  Real-use runs are not part of A1 or D1: they need a budget of their own.
  The process guard refuses every unmarked loopback method but GET and
  HEAD, and holds httpx only: no capped script imports another HTTP client
  (`tests/test_bench_spend_clients.py`). Gates:
  `tests/test_bench_spend_fourth_review.py`,
  `tests/test_bench_spend_fifth_review.py`.
- **The cap holds on Agent Platform** (2026-12-02, the merge with main's
  `--provider vertex-key` poisoning runs). The guard reads no sign-in
  header, so Google's API-key header passes through it like Bearer. A run
  that changes requests on their way out registers the change with
  `bench_spend.shape_requests` (the poisoning bench's `keep_tool_rounds`):
  a spend transport applies it before it reserves, so the request reserved
  is the request sent (under the reservation, a request grew past it).
  `memory_poisoning_bench answer` opens its cap right after its endpoint,
  before a case is read. Gate: `tests/test_bench_spend_vertex_key.py`.
- **A model priced with its thinking off only** (2026-12-11, the second
  reader of the recall steps). qwen3.7-plus thinks by default and Model
  Studio's `max_tokens` is not known to hold that thinking, so a request's
  worst case would not bound it. It is priced (`PRICES`: the highest
  third-party list price, $0.40 in and $1.60 out, cached input as uncached;
  Alibaba's own page could not be read) and listed in
  `bench_spend.THINKING_OFF_ONLY`: a request for it that does not send
  `enable_thinking: false` is refused before it is sent. gemini-3.8-flash's
  price is Google's own page's, read the same day (introductory through
  2026-12-31, cached input as uncached); its thinking is held by its output
  limit (measured 2 Dec). Agent Platform's 3.x models answer at the
  `global` location only. Each answer run records what its reader was sent
  (`reader_config`: model, output limit, thinking switch or effort). Gate:
  `tests/test_bench_spend_thinking_off_only.py` (a request that thinks never
  sent; thinking off reserved and sent as the control).
