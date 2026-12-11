# Quorum — an inference quorum auditor for Cortensor-style miner networks

> **No miner's answer is a fact until enough independent miners agree on it — or the answer is recomputed from the inputs.**

Quorum is a small, working agent built on the **OpenMinion 0.1 Python SDK**. It audits a
network of inference miners (Cortensor nodes, Portal workers, a router, a local Ollama)
against a battery of numeric finance questions, decides for each question whether the
network reached **quorum**, and when it did not, **recomputes the answer itself** with a
deterministic finance engine before writing a sealed audit report.

It is built for the [Cortensor Hackathon #5](https://dorahacks.io/hackathon/2418/detail)
(OpenMinion 0.1 SDK, Mainnet Full Alpha builder round).

---

## Demo (2:18, works muted)

[![Quorum demo — 2:18](submission/demo-poster.png)](submission/demo.mp4)

**[▶ Watch `submission/demo.mp4`](submission/demo.mp4)** ·
[direct raw link](https://raw.githubusercontent.com/Hoya1203/cortensor-quorum-audit/main/submission/demo.mp4)

1440×900 · H.264 High / yuv420p / faststart · 2:18 · English narration, EN + KO subtitle bar.
Everything on screen is real: the terminal log, the run facts, the report tables and the receipt
hashes come from the recorded run in this repository.

---

## Why this exists

Cortensor's premise is that inference comes from many independent miners and is validated
rather than trusted. The hard part is not generating an answer; it is deciding **whether to
believe it**. Two failure modes dominate:

1. **Silent disagreement** — five miners answer, three agree, two do not, and the UI shows
   one number with no memory of the split.
2. **Confident arithmetic errors** — small models round, flip signs, mix `%` with won
   amounts, or answer 10× off, all in fluent Korean prose.

Quorum treats both as data. Every probe is normalized, clustered, graded, and either
accepted on quorum or sent to an independent recomputation. Nothing is published without a
hash-chained receipt.

## What it actually does (one run)

```
get_brief ──▶ probe_network ──▶ score_quorum ──▶ verify_task (per disputed task)
                                                     │
                                        node_report_cards ──▶ seal_audit ──▶ publish_report
                                                                              (approval required)
```

* `probe_network` asks every miner every question and records text, latency and errors.
* `score_quorum` parses each answer (unit-aware), clusters within tolerance, and returns one
  of `quorum / plurality / split / no_quorum / insufficient` plus a decision
  `accept / verify / reject`.
* `verify_task` recomputes the answer from the question's parameters using
  `quorum/core/finance.py` (loan payments, effective rates, flat-loan IRR, compounding,
  fees, sums). **No language model is involved in the arithmetic.**
* `node_report_cards` grades each miner: `reliable / watch / quarantine`, from agreement,
  error rate and p95 latency.
* `seal_audit` freezes the run into a SHA-256 hash-chained receipt; `publish_report` writes
  the readable report and is gated by OpenMinion's approval callback.

## OpenMinion building blocks used

| Building block | Where |
|---|---|
| `openminion.Agent` (typed run, `session_id`, `resume`, `timeout_seconds`) | `src/quorum/agent.py` |
| `@openminion.tool` with typed args + risk scopes | `src/quorum/tools.py` |
| Action policy / **human approval** on a dangerous write | `publish_report`, `seal_audit` |
| Subagent delegation (`openminion.subagent`) | `make_subagent_verifier` |
| Provider layer (`ollama` provider, `provider_config_overrides`, `tool_call_strategy`) | `config/agents.json` |
| Run facts (tokens, llm calls, tool calls, run_state) → report | `audit.py`, `cli.py` |
| Runtime diagnostics surfaced in the audit record | `python -m quorum doctor`, `reports/run-*.json` |

`submission/BUILDING_BLOCKS_TESTED.md` records what worked and what broke, and
`submission/WHAT_LEARNED.md` turns that into product feedback.

## Quick start

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"          # installs openminion 0.1.26+
```

### 1. Deterministic replay — no model, no network (CI path)

```bash
python -m quorum replay
# → reports/LATEST.md, reports/audit-*.json, reports/receipt-*.json
```

This is the path the test suite uses. It exercises the full pipeline except the agent loop.

### 2. Full agent loop, real OpenMinion runtime, deterministic model double

```bash
python -m quorum audit --scripted --auto-approve
```

The runtime really runs: 9 tool calls, approval prompts, sessions, the closure judge — with
a rule-based double standing in for the model so CI is reproducible. It prints the run
facts (llm calls, tool calls, probes, receipt entries) and writes `reports/run-*.json`.

### 3. Full agent loop with a real model

Two supported ways, both credential-free:

**a) A real Ollama you already run** (recommended — 3B+ models handle the tool loop):

```bash
ollama pull qwen2.5:7b && ollama serve          # listens on 127.0.0.1:11434
OPENMINION_HOME=$PWD python -m quorum audit --model qwen2.5:7b --auto-approve
```

**b) The bundled CPU-only bridge** (no Ollama installed; serves any GGUF through Ollama's
`/api/chat` protocol):

```bash
curl -L -o models/qwen2.5-0.5b-instruct-q4_k_m.gguf \
  https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf
pip install llama-cpp-python
python -m quorum audit --local-model models/qwen2.5-0.5b-instruct-q4_k_m.gguf \
  --model quorum-local:0.5b --threads 2 --auto-approve
```

Cortensor Portal works through the same provider slot (set `provider` to
`cortensor-portal` and export `CORTENSOR_API_KEY`); nothing in the agent changes.

> Honest note: a 0.5B CPU model can emit a valid tool call but does not reliably finish the
> multi-step loop (entry decision + closure judgment). See
> `submission/BUILDING_BLOCKS_TESTED.md` — it is one of the findings. Use a 3B+ model for a
> live demo.

## Briefs

A brief is the audit input: miners + questions, each question carrying its own verifier.

```json
{
  "title": "Cortensor inference quorum audit — 소액대출 계산 배터리",
  "policy": {"quorum_threshold": 0.6667, "min_responders": 3, "rel_tolerance": 0.005},
  "tasks": [
    {
      "task_id": "T1-monthly-payment",
      "prompt": "대출 원금 3,000,000원, 연 12% (월 복리), 24개월 원리금균등 상환. 월 상환액은?",
      "verifier": "loan_monthly_payment",
      "args": {"principal": 3000000, "annual_rate_pct": 12, "months": 24},
      "unit": "KRW"
    }
  ],
  "nodes": [
    {"node_id": "m1-alpha", "kind": "fixture", "profile": "honest"},
    {"node_id": "m9-remote", "kind": "http", "endpoint": "http://127.0.0.1:11434", "model": "qwen2.5:7b"}
  ]
}
```

* `fixture` nodes reproduce real small-model failure modes: rounding, unit confusion, sign
  flips, 10× magnitude slips, truncation, timeouts, refusals.
* `http` nodes are real endpoints — Ollama or any OpenAI-compatible `/v1/chat/completions`.
* Verifiers available: `loan_monthly_payment`, `loan_total_interest`,
  `monthly_rate_to_effective_annual`, `flat_loan_effective_annual`, `compounded_return`,
  `net_after_fee`, `fee_amount`, `sum_amounts`, `simple_interest`.

## Output

`reports/LATEST.md` — the human report:

| task | verdict | consensus | agreeing | decision | note |
|---|---|---|---|---|---|
| T1-monthly-payment | ✅ quorum | ₩141,220 | 6/8 | accept | 6/8 agree |
| T2-monthly-to-annual | 🟡 plurality | 9.381% | 5/8 | verify | plurality 5/8 |

Plus the independent recomputation table, per-node report cards, and the receipt head.
`reports/audit-*.json` is the machine-readable payload; `reports/receipt-*.json` is
verifiable with `quorum.core.ledger.Ledger.verify()`.

## Tests

```bash
pip install -e ".[dev]"
pytest            # 64 tests: parsing, finance, quorum math, ledger, audit, tools, bridge
```

## Layout

```
config/agents.json          OpenMinion agent profile (ollama provider, hybrid tool calls)
data/brief.json             demo brief: 6 finance tasks × 9 miners
src/quorum/
  agent.py                  Agent wiring, playbook instructions
  tools.py                  @tool surface (read-only reads, dangerous publish)
  audit.py                  AuditSession: probes → verdicts → verification → receipt
  core/normalize.py         unit-aware numeric parsing
  core/quorum.py            clustering, verdicts, decisions, node grading
  core/finance.py           deterministic verifiers (the independent path)
  core/ledger.py            SHA-256 hash chain
  report.py                 Markdown rendering
  local_model_server.py     Ollama-compatible bridge (llama.cpp backend)
  scripted_model.py         deterministic test double for CI
tests/                      64 pytest cases
submission/                 hackathon notes: building blocks, learnings, demo script, PR body
```

## License

MIT — see `LICENSE`.
