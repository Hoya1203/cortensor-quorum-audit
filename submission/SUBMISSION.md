# DoraHacks submission draft — Cortensor Hackathon #5

| field | value |
|---|---|
| Project name | **Quorum — inference quorum auditor** |
| One-liner | No miner's answer is a fact until enough independent miners agree on it — or the answer is recomputed from the inputs. |
| Repo | https://github.com/Hoya1203/cortensor-quorum-audit |
| DoraHacks Build | https://dorahacks.io/build/54213 (submitted 2026-12-12 02:59 KST, under review) |
| License | MIT |
| Demo video (1–5 min) | [`submission/demo.mp4`](demo.mp4) — 2:18, 1440×900, H.264 High/yuv420p/faststart, 14 MB · EN narration + EN/KO subtitle bar |
| Category / tags | agentic · sdk · Platform technology · openai-compatible |
| Provider used | `ollama` (local, credential-free). Portal/Gemma4 not used — no credentials. |
| Participant | Hoya (@hoya1203), individual |

## Short description (≤ 400자)

Quorum는 Cortensor 스타일 미너 네트워크를 감사하는 OpenMinion 0.1 SDK 에이전트입니다. 금융
계산 문제 6개를 미너 9곳에 던지고, 답을 단위까지 정규화해 클러스터링한 뒤 쿼럼이 서면 채택,
아니면 파이썬 금융 엔진으로 직접 재계산합니다. 모델은 툴 순서만 정하고 숫자는 만들지 않습니다.
미너별 성적표(reliable/watch/quarantine)를 산출하고, 모든 판단을 SHA-256 해시체인 영수증으로
봉인한 뒤 발행은 approval 콜백을 통과해야 나갑니다. 테스트 64개, 모델 없이 0.1초 재현 가능.

## Full description

### Problem

Distributed inference gives you many answers, not one truth. In finance-flavoured questions the
differences are not cosmetic: a rounded payment, a `%`/won mix-up, or a 10× slip all read as
confident Korean prose. A builder wiring Cortensor miners into a product needs a decision layer
between "the network answered" and "we can show this to a user".

### What Quorum does

1. **Probe** — every miner gets every question; text, latency and errors are recorded (54 probes
   in the demo brief).
2. **Normalize + cluster** — `₩141,220`, `141,000원`, `9.38%`, `0.0938`,
   `계산할 수 없습니다` are parsed into value + unit; unit mismatches can never "agree".
3. **Decide per task** — `quorum / plurality / split / no_quorum / insufficient` →
   `accept / verify / reject`, with the agreement ratio and the dissenting node ids.
4. **Recompute** — disputed tasks are recomputed from their parameters (`loan_monthly_payment`,
   `flat_loan_effective_annual`, `compounded_return`, `net_after_fee`, …). No model in this path.
5. **Grade miners** — agreement, dissent rate, error rate, p95 latency → `reliable / watch /
   quarantine`.
6. **Seal + publish** — SHA-256 hash-chained receipt (`reports/receipt-*.json`, verifiable), and
   `publish_report` is a `dangerous` tool that requires the OpenMinion approval callback.

### OpenMinion SDK workflow

The agent follows a seven-step playbook, one tool per turn, so a small model can drive it:
`get_brief → probe_network → score_quorum → verify_task (per disputed task) →
node_report_cards → seal_audit → publish_report`.

* `Agent(config_path, agent_id, model, tools, session_id)` + `run(timeout_seconds, approval_callback)`.
* `@tool` with `min_scope="READ_ONLY"` for the six reads, `dangerous=True` for publish.
* `subagent` (`make_subagent_verifier`) hands a disputed number to a child agent that can only
  call `verify_task`.
* Provider: `ollama` with `provider_config_overrides: {"tool_call_strategy": "hybrid"}`; any
  Ollama/OpenAI-compatible endpoint (including Portal) can be a node, so the same audit can run
  against a real fleet by editing `data/brief.json`.
* Run facts (`llm_calls`, `tool_calls`, tokens, termination reason) are written to
  `reports/run-*.json` — the "show your work" record.

### Reproducibility

* `pytest` — 64 tests, ~15 s, no network, no keys.
* `python -m quorum replay` — full pipeline (probe → verdict → verify → receipt → report) in 0.1 s.
* `python -m quorum audit --scripted` — the real OpenMinion runtime loop with a deterministic
  model double, including approval prompts.
* `python -m quorum audit --model qwen2.5:7b` — the same path with a real local model.
* `python -m quorum local_model_server` / `serve-model` — an Ollama-compatible bridge backed by
  llama.cpp, so no Ollama install and no API key are required.

### Building blocks tested / learnings

`submission/BUILDING_BLOCKS_TESTED.md` and `submission/WHAT_LEARNED.md` list six reproducible
findings with evidence, the most important being: a failed `ClosureJudgment` discards a turn
whose tools all succeeded; the judgment schema cannot be grammar-constrained on llama.cpp
(recursion depth 256); fallback tool-calling silently swallows near-miss tool calls; and one
single-tool turn costs seven LLM calls on 0.1.26.

### Limitations (stated, not hidden)

* The recorded CI run uses a deterministic model double; the live-model path is the same code
  and is documented, but a 0.5B CPU model cannot finish the loop.
* Portal/Gemma4 were not exercised (no credentials).
* Miner fixtures simulate a fleet; real-fleet probing needs per-miner endpoints in the brief.
