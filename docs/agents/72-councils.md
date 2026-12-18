<!-- AGENTS.md, piece 72-councils. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 72. Councils of models (`kazma_core/council/`)

- A seat answers only from its exact provider and model: exact_row, get_client_by_provider, an empty FrozenFailover; never get_client (`core/council/seat.py`, `tests/test_council_engine.py`).
- The driver works out each step from stored rows; a cut turn is unsettled and asked again once (`core/council/steps.py`, `tests/test_council_engine.py`).
- Taking a council is one compare-and-set; a second Continue is refused busy (`core/council/store.py` resume).
- A call reserves its worst case in one guarded UPDATE before sending; the closing's share is kept from the start (`store._CAP_GUARD`, `tests/test_council_spend.py`).
- Only admins may confirm Unlimited; reservations, accounting, daily limits, round bounds and closing still apply (`tests/test_council_unlimited.py`, `tests/test_council_spend.py`).
- Every prompt is bounded; the closing reserve is the closing prompt's bound (`prompts.close_prompt_bound`).
- Other seats' words, gists and points reach a model only fenced, names replaced by letters (`core/council/prompts.py`).
- The opening reads the rules and the subject only (`prompts.opening_messages`).
- A position's seat is its message's seat; a rewording is a new version (`store._apply_positions`, `tests/test_council_points.py`).
- Code decides point status; stage 1 never says proven (`core/council/points.py`).
- A read writes nothing; a token no live driver holds reads as interrupted (`store._as_read`, `tests/test_council_store.py`).
- Nothing from a council reaches memory or lessons (`tests/test_council_engine.py`).
- Every row has tenant_id and asker; another space's council answers as unknown (`tests/_council_space_cases.py`).
