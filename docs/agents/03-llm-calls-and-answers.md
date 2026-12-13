<!-- AGENTS.md, piece 03-llm-calls-and-answers. The index is in AGENTS.md; scripts/agents_md.py joins the pieces. -->
### 3. LLM Tool Fallback (`kazma-core/kazma_core/llm_provider.py`)

- Retry without tools for `status_code == 404 and "function" in detail.lower()` (`llm_provider.py`).
- Mark connection, timeout, read, remote protocol and 429 failures transient. Treat content, schema and encoding failures as permanent (`LLMError`).
- Retry only transient failures. After exhaustion set `turn_failed` and `error_message` (`graph_supervisor.py:_call_llm_with_retry`).
- Prefix errors with ⚠️ and provide actionable guidance (`friendly_llm_error`).
- Skip synthesis and formatting when `state.get("turn_failed")` is true. Use only the turn's client to synthesize missing final text (`graph_respond.py`).

**Tool arguments and delivery**

- Recheck small literal objects matching an available schema once within budget. Never infer tools or execute text. Route actual calls through HITL (`agent/answer_quality.py`).
- Reset `tool_argument_rechecks` only on fresh turns. Retry the original conversation without the candidate, preserving goal and language (`agent/answer_quality.py`).
- Keep reminders call-local. Apply answer guidance alongside source grounding at the model boundary including synthesis (`agent/answer_quality.py`).
- Prefer terminal text over overlapping streams in Python and JavaScript. Retain partial streams without finals and separate paused narration (`turn_document.split_stream_and_final`).
- Deliver terminal text unchanged. Leave checkpoint closure and memory to the shared runner. Preserve greeting shortcuts and cultural prompt guidance (`tests/test_gateway_terminal_answer.py`).
- Persist terminal text before yielding `done`. Never flush accumulated tokens over it on disconnect (`test_sse_chat.test_disconnect_flush_cannot_overwrite_observed_terminal_reply`).
- Keep full paths through attachment extraction and working memory. Use basenames only for display (`tests/test_attachment_path_identity.py`).

**Formatting**

- Apply explicit latest English or Arabic paragraph requests after plan normalization before delivery and memory. Ignore quoted, fenced, negated, conflicting or historical instructions (`agent/answer_format.py`).
- Change only prose separators. Preserve code, lists, tables, blockquotes, JSON and multiline literals (`agent/answer_format.py`).
- Allow headings one silent, ledgered, tool-free repair on the resolved provider within 15 seconds, 4096 output tokens and 16000 input characters (`agent/answer_format.py`).
- Fence `draft_answer` with `format_untrusted_block`. Reject changed wording, order, quoted spans or inline code. Keep originals on sanitization, failure or unsupported repair (`agent/answer_format.py`).
- Strip surrounding prose and fences only for exact single-object copies explicitly requested verbatim by the latest English or Arabic user (`agent/json_echo_format.py`).
- Reject duplicate keys, nonstandard constants, conflicting suffixes, quoted or historical instructions and assistant calls. Never serialize, guess, execute or consult another model (`agent/json_echo_format.py`).
- Match line fences and maximal inline backtick pairs. Preserve whitespace and escape code before styling Telegram chat and swarm replies. Keep Slack/Discord Markdown (`telegram_format.py`).
- Match maximal inline runs and protect code before styles, links and images (`streaming.js`).

**Provider boundaries**

- Use declared vision first, explicit vision markers second, then text-only families before allowlists. Preserve images for unknown models (`vision_capability.classify`).
- Use active vision or one-off `get_vision_client` without switching profiles. Explain missing vision before any API call (`tools/vision_analyze.py`).
- Replace text-only models' image URLs with attachment stubs directing the model to `file_read` (`build_user_content`).
- Route every compatible call through `hoist_system_messages()`, preserving system/developer order and assistant/tool adjacency. Keep native providers' own handling (`LLMProvider.chat`).
- Apply `split_reasoning` and `ThinkFilter` across clients. Strip only documented opening blocks, orphan closers outside code and reasoning parts. Preserve ambiguous tags (`reasoning_text.py`).
- Keep inline tags visible. Retract orphaned reasoning only after its closing marker. Token-only consumers may already have displayed it (`tests/test_reasoning_is_never_the_answer.py`).
- Reserve queue space for control events. Retract only `_queued_tail` after delayed reasoning detection. Exclude retracted text from narration, persistence and finals (`llm_stream._CONTROL_ROOM`).
- Classify vendor refusals once as permanent `content_refused` from error fields, one nested router error or empty filtered finishes. Never inspect echoed bodies (`llm_provider.content_refusal`).
- Check field-removal retries too. Never retry refusals without tools. Fail fast for other permanent client errors (`llm_provider.content_refusal`).
- Use `provider_endpoints.vendor_of` across regions and proxies. Fail over to another vendor without alerts or refusal cooldown. Explain switching once or remedies locally (`tests/test_content_refusal_failover.py`).
- Bind `ledgered_chat` by work across retries, caches and personal keys. Refuse undeclared work before calling (`call_bounds.BOUNDS`).
- Give deep passes, summaries, lessons and backfill 300 seconds. Preserve interactive client timeouts. Diagnose calls reaching 80%. Require approval above 600 seconds (`call_bounds.BOUNDS`).
- Apply `call_bounds.bound_request` per HTTP request and Bedrock read timeouts per bound. Preserve prompt cancellation (`call_bounds.BOUNDS`).
- Omit default levels. Use endpoint switches for DeepSeek, Qwen and compatible Google. Declare unsupported styles explicitly (`call_bounds.call_reasoning`).
- Use low/high/max or zero thinking budget for off. Reject none. Leave Google's interactive reasoning unchanged (`_google_thinking`).
- Pass `request=` and `first_pass_acts=` to `decide`. End directly only for single requests. Never compose unfinished background work (`tests/test_intent_several_asks.py`).
- Plan every listed or sequenced ask and work lost in refinement. Bare conjunctions and `multi_part` alone do not establish multiple steps (`intent/heuristics.py`).
