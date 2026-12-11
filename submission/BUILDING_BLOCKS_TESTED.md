# Building Blocks Tested

Project: **Quorum** — inference quorum auditor (`github.com/Hoya1203/cortensor-quorum-audit`)
Runtime: `openminion 0.1.26` · Python 3.12.16 · Linux, 4 vCPU, no GPU, no API keys
Providers tested: `ollama` (local, both a real GGUF through a bridge and a rule-based test double)

Everything below was observed while building the project, not inferred from the docs.

---

## 1. What we used, and whether it worked

| Block | How we used it | Result |
|---|---|---|
| `openminion.Agent` | `Agent(config_path=…, agent_id="quorum", model=…, tools=[…], session_id=…)`, then `.run(request, timeout_seconds, approval_callback)` | ✅ Works. Tool registration from decorated functions, `session_id` and `resume` are honoured. |
| `@openminion.tool` | 8 tools: 6 `min_scope="READ_ONLY"`, 1 write, 1 `dangerous=True` | ✅ Works. `min_scope="READ_ONLY"` really does skip the prompt; a write tool still prompts even with `idempotent=True`. |
| Risk scopes / approval callback | `publish_report` is dangerous; CLI passes `approval_callback` that prompts or auto-approves | ✅ Works and is the nicest part of the SDK: `approval_callback(tool_name, args, approval_id)` gets called exactly for the write paths (`seal_audit`, `publish_report`), never for reads. |
| Agent loop (multi-step) | 9 tool calls in one turn (get_brief → probe → score → verify ×3 → cards → seal → publish) | ✅ Works when model replies are parseable; each tool result is fed back and the loop continues to a closure judgment. |
| Run facts | `result.stats` / `result.metadata` — `llm_calls`, `tool_calls`, `tool_errors`, `input_tokens`, `llm_call_counts_by_purpose`, `tool_loop_termination_reason` | ✅ Excellent for a "show your work" report. We persist the whole dict in `reports/run-*.json`. |
| `openminion.subagent` | `make_subagent_verifier(parent)` — a child agent restricted to `verify_task` | ✅ Constructs correctly (`child.tools == ["verify_task"]`, own name, own timeout). Not exercised against a live model in this run (see §4). |
| Provider layer | `ollama` provider against `127.0.0.1:11434`; `provider_config_overrides.tool_call_strategy="hybrid"` | ✅ Works, and switching a node list to Portal needs only a different provider/model. |
| Sessions | `session_id` passed into `Agent`, `resume=True` supported by the CLI | ✅ Works; run-level session id appears in the result. |
| Diagnostics | `python -m quorum doctor` prints runtime version/config; run metadata carries the runtime's own counters | ✅ Enough to debug a run end-to-end. |
| Memory tools (`memory.write/search`) | Not enabled in this project, but the runtime injects memory context into every turn | ⚠️ See finding F6. |

## 2. Tool-calling protocol on the `ollama` provider

* The provider's default strategy is **fallback**, not native: `/api/chat` is called **without**
  a `tools` array and the model is expected to emit
  `{"tool_calls":[{"name":"…","arguments":{…}}]}` in `message.content`.
  (see `modules/llm/providers/ollama/adapter.py`, `_messages_ollama` / `payload["tools"]`)
* Setting `provider_config_overrides: {"tool_call_strategy": "hybrid"}` makes the runtime send
  the real tool schemas **and** the fallback contract, which is what a local bridge wants.
* Native `message.tool_calls` returned by the server is parsed correctly
  (`resolve_tool_call_source_precedence` → `_coerce_tool_calls`), so a bridge can do what
  Ollama itself does: render tools into the prompt, parse the model's JSON back into
  `tool_calls`.

## 3. Findings (reproducible)

### F1 — A weak model kills an otherwise successful turn at the closure gate
**Observed:** a turn that executed its tool successfully ended with

```
quorum: [act] closure judgment unavailable; turn marked unverified and stopped.
Inspect the closure judge before retrying; earlier tool side effects may exist.
```

`brain.closure_gate.invalid_structured_output` fires because `call_structured_with_retry(…, schema=ClosureJudgment)`
could not be satisfied by the model; `_closures_unverified_result` then discards the whole
turn even though every tool call succeeded (`tool_errors: 0`, `tool_calls: 1`).
**Impact for a builder round:** small/local models are explicitly on the supported path
(`ollama`, credential-free), and they hit this wall after doing the work. The error message
correctly warns about side effects, but there is no way to return the successful partial
result (`status=BRAIN_STATE_ERROR`).

### F2 — `ClosureJudgment` cannot be grammar-constrained with llama.cpp
```
parse: error parsing grammar: grammar recursion depth limit exceeded (max 256)
```
`LlamaGrammar.from_json_schema(ClosureJudgment.model_json_schema())` fails: the generated
GBNF unrolls string repetition into ~500 nested optionals. This is a llama.cpp limit, but it
means OpenMinion's structured phases cannot be made reliable on CPU backends by constrained
decoding; the schema would need to be flattened first.

### F3 — Tool arguments are all-or-nothing
```
1 validation error for get_briefArgs
brief  Extra inputs are not permitted [type=extra_forbidden]
```
`additionalProperties: false` is right for safety, but combined with a fallback contract a
small model adding one stray key burns a whole iteration (and, with F1, can burn the turn).
A `drop unknown keys and retry once` behaviour, or an `extra="ignore"` option for
read-only tools, would make the loop much more forgiving.

### F4 — Identical consecutive tool calls
In a scripted run the model emitted `score_quorum` three times in a row. Only one execution
was recorded (`tool_calls: 3` for the whole turn), and the model's next request still showed
the *previous* tool result, so it had no way to learn that its call had already run.
Not fatal, but a "call already executed in this turn, here is its result" response would be
kinder than silence.

### F5 — Provider override allowlist omits `max_tokens` for `ollama`
```
ConfigError: Unsupported provider_config_overrides for provider 'ollama': ['max_tokens'].
Valid fields: api_key, api_key_env, base_url, enable_vision_input, http_connection_reuse_enabled,
model, provider_identity, temperature, timeout_seconds, tool_call_strategy.
```
Generation length has to be capped downstream (on the server) because `max_tokens` is not in
the ollama provider config dataclass. A cheap win for local-model users.

### F6 — Memory context credits reference unknown records
```
WARNING openminion.modules.context.service: context selection credit failed
id=mem_25d8c96c5de0: record not found: mem_25d8c96c5de0
```
Repeated once per turn in a fresh workspace. Harmless, but noisy in logs, and it appears
even when the project uses no memory tools.

### F7 — Tool results are double-encoded
A tool that returns a JSON string shows up to the model as
`{"status":"success","summary":"Tool executed successfully","outputs":{"data":"{\"real\":…}"}}`.
Any consumer (agent or test double) needs two decodes to find the payload, and the escaping
inflates token count on every step. A tool that returns a `dict` could avoid the inner string.

### F8 — Cost shape of one small turn
One turn that calls a single tool used **7 LLM calls** on this version:
`entry ×1`, `freshness_classify ×2`, `act`, `reflect`, plus closure/judge steps —
`max_single_call_input_tokens ≈ 2.6k` for a 7-tool agent. For local models that is the
dominant cost of an audit, and the freshness/entry phases are the ones a deterministic
workflow would happily skip. `forced_tools` (which filters the entry tool list) is the
current lever.

## 4. What was not exercised

* **Live subagent run against a real model.** The subagent is constructed and unit-tested;
  the parent tool that would delegate (`verify_with_subagent`) is not wired into the default
  tool list, because the deterministic verifier already answers the same question and the
  0.5B model could not afford the extra turn inside this environment's CPU budget.
* **Cortensor Portal / Gemma4.** No credentials were available to this build. The provider
  slot is configured (`cortensor-portal` + `CORTENSOR_API_KEY`) and no project code depends
  on the provider choice.
* **Multi-session memory receipts.** `resume` is plumbed through the CLI but not demonstrated
  in the recorded run.
