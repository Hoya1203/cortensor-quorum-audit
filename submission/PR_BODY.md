# PR body — Cortensor Hackathon #5

> Paste into the pull request against the dedicated Hackathon #5 repository
> (the repository URL was not published on the DoraHacks page at build time; add it here once
> the team announces it). Title: `Quorum — inference quorum auditor (OpenMinion 0.1 SDK)`.

## Quorum — no miner's answer is a fact until it is agreed on or recomputed

**Repo:** https://github.com/Hoya1203/cortensor-quorum-audit (MIT)
**Demo video:** [`submission/demo.mp4`](demo.mp4) (2:18, 1440×900, H.264, 14 MB) · [raw](https://raw.githubusercontent.com/Hoya1203/cortensor-quorum-audit/main/submission/demo.mp4) — poster `submission/demo-poster.png`, script `submission/DEMO_SCRIPT.md`

### What it is

A small agent that audits a Cortensor-style miner network against a battery of numeric finance
questions. For each question it asks every miner, clusters the normalized answers, and decides:

* **quorum** — enough independent miners agree → accept,
* **plurality / split** — they do not → **recompute from the question's parameters** with a
  deterministic finance engine,
* **no quorum / insufficient** — refuse.

It then grades each miner (`reliable / watch / quarantine`), seals the run into a SHA-256
hash-chained receipt, and publishes the report behind an OpenMinion approval callback.

The model sequences tools; it never produces a number. That is the whole design.

### OpenMinion 0.1 SDK usage

| Block | Use |
|---|---|
| `Agent` | typed run with `session_id`, `resume`, `timeout_seconds`, `approval_callback` |
| `@tool` | 8 tools, 6 read-only, 1 write, 1 `dangerous=True` |
| risk scopes + approval | `publish_report` cannot run without the callback's yes |
| `subagent` | `make_subagent_verifier` — a child agent restricted to `verify_task` |
| provider layer | `ollama` (credential-free), `tool_call_strategy="hybrid"`; Portal swaps in unchanged |
| run facts | `stats`/`metadata` (llm calls, tool calls, tokens, termination reason) persisted per run |

One turn runs 9 tool calls: `get_brief → probe_network → score_quorum → verify_task ×3 →
node_report_cards → seal_audit → publish_report`.

### Reproducibility

* `pip install -e ".[dev]"` then `pytest` — **64 tests**, ~15 s, no network, no keys.
* `python -m quorum replay` — full pipeline in 0.1 s (no model).
* `python -m quorum audit --scripted` — full **OpenMinion runtime** loop with a deterministic
  model double (approval prompts included).
* `python -m quorum audit --model qwen2.5:7b` — the same code path against a real Ollama model.

### What we found in OpenMinion (details in `submission/`)

1. **A failed closure judgment discards a successful turn** — status becomes an error and the
   tool outputs are lost ("closure judgment unavailable; turn marked unverified and stopped").
2. `ClosureJudgment` cannot be grammar-constrained on llama.cpp (GBNF recursion depth 256), so
   constrained decoding cannot rescue structured phases on CPU backends.
3. Fallback tool-calling is fragile: `run_quorum_audit_for_brief()`-style output is silently
   treated as the final answer; one extra argument key fails validation (`extra_forbidden`)
   and costs an iteration.
4. Tool results are double-encoded (`outputs.data` is a JSON string).
5. `max_tokens` is not an allowed `provider_config_overrides` field for `ollama`.
6. One single-tool turn costs 7 LLM calls (entry + 2× freshness + act + reflect + closure),
   which is the dominant cost on a local model.

Each has a concrete suggestion in `submission/WHAT_LEARNED.md`.

### Scope notes

* Fixture miners reproduce real small-model failure modes (rounding, unit confusion, sign
  flips, 10× slips, truncation, timeouts, refusals). Any `http` node can point at Ollama or an
  OpenAI-compatible endpoint; Portal support is a provider/model change only.
* No paid API keys, no hosted services, no network access are needed for the tests or the
  default demo.
* One limitation is documented honestly: a 0.5B CPU model emits valid tool calls but cannot
  finish the multi-step loop (entry decision + closure). 3B+ recommended.
