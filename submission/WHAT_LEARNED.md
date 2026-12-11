# What We Learned — product feedback from building Quorum

Written from the perspective of a builder who wanted one thing: *a small, reliable agent
that a non-expert can run on a laptop with no API key, and whose output can be trusted.*

## The one-line summary

OpenMinion 0.1 is genuinely good at the thing that matters most for a builder round —
**tools, risk scopes and approval, and inspectable run facts**. What makes it hard to ship a
small agent is the **decision layer around the tool loop**: entry classification, freshness
classification, reflection and the closure judge are additional LLM calls whose failure can
erase work that already succeeded.

## Actionable suggestions, in priority order

### 1. Make closure failure non-destructive (highest impact)
Today a failed `ClosureJudgment` turns a successful tool run into
`status=BRAIN_STATE_ERROR` with "earlier tool side effects may exist" — and the caller gets
no result object to work with.

* Return the `ActionResult` with `closure.verdict="unverified"` **and** `status` that still
  carries the tool outputs (e.g. `BRAIN_STATE_DEGRADED`), so a CLI can print "done, but
  unverified".
* Add a config knob `closure.policy: "llm" | "deterministic" | "off"`. A workflow that is a
  fixed sequence of explicit tools (like this audit) does not need a model to decide whether
  it is finished; the tool contract already encodes it.
* When the judge output is unparseable, one constrained retry with a *flattened* schema
  (required keys only) would recover most local-model cases.

### 2. Ship a "small model" profile for the decision layer
`freshness_classify` decided "the request is sensitive to current external evidence" for an
offline audit twice per turn, and the entry phase answered the user directly instead of
entering the tool loop. For local models, offer:

* `decision_layer: "minimal"` — skip freshness/reflect when the agent has only local tools
  (`READ_ONLY` file/data tools and user tools), or when the system prompt says "offline".
* a documented `intent_hint` / `mode_hint` in the run payload so an app that *knows* the
  workflow ("this is a tool run, not a question") can say so and save 2–3 calls.

### 3. Tool-call recovery for fallback strategies
For the `ollama` provider the default is `tool_call_strategy="fallback"`, i.e. tools are not
sent to the server and the model must produce the JSON envelope from an instruction block.

* Log (and optionally retry once) when the fallback parser sees a *looks-like-a-tool-call*
  string such as `run_quorum_audit_for_brief()` or `{"tool": "get_brief"}`. We saw both; they
  were silently treated as the final answer.
* Drop unknown argument keys for tools whose schema has no `additionalProperties`, or expose
  `extra="ignore"` for `min_scope="READ_ONLY"` tools. One stray key currently costs an
  iteration.
* Consider `tool_call_strategy: "hybrid"` as the default for local providers — it costs a few
  hundred prompt tokens and removes a whole class of failures.

### 4. Make the tool result envelope cheaper
`outputs.data` is a JSON *string* inside JSON. Returning a `dict` when the tool returns a
dict would remove double encoding, cut tokens, and make tool results readable for both the
model and any test harness.

### 5. Small conveniences that cost nothing
* `provider_config_overrides` for `ollama` should accept `max_tokens` (it is in
  `OpenAIProviderConfig` but not `OllamaProviderConfig`).
* `openminion doctor --json` should include the resolved provider/model/base_url — that is the
  first thing a builder debugs.
* The "context selection credit failed id=mem_… record not found" warning on a fresh
  workspace should be debug-level.

## What we would tell the next builder

* **Do the arithmetic outside the model.** The moment the verifier lives in Python and the
  model only sequences tools, the whole system becomes debuggable. Every number in our report
  has a function behind it.
* **Design for one tool call per turn, with the tool returning a small JSON with a `next`
  hint.** That is what makes a 3B model usable.
* **Make the receipt part of the product, not an afterthought.** A hash-chained receipt turned
  "the agent said so" into something a reviewer can check in 20 lines of Python.
* **Use `approval_callback` for the one irreversible step.** Publishing was the only place we
  needed a human, and the SDK's risk scopes matched our intent exactly.

## What Cortensor could add on the miner side

* A `/probe` endpoint or a documented "answer-only" mode per miner would let a quorum auditor
  ask N miners the same question with a fixed temperature and a fixed prompt — that is all
  this project needs to run against a real Mainnet Full Alpha fleet instead of fixtures.
* Publishing **per-miner accuracy over a standard battery** (like our report cards, but signed)
  would make miner selection a data problem instead of a reputation problem. `$COR` staking
  weighted by a public accuracy score is the natural extension.
