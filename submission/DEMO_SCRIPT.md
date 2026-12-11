# Demo script — 2:30

> **Produced cut: `submission/demo.mp4` (2:18, 1440×900).** The recorded video follows this
> storyboard: title → the nine miners' split → the real `audit --scripted` log → run facts →
> dispute → recompute → report → miner cards → receipt tamper check → `pytest` → the six
> OpenMinion findings → end card. Rendered with `scratch/demo/build.py` (stills + TTS + ffmpeg);
> no screen in it is a mock-up.

Goal: show **a real agent run** that answers a question no single model should be trusted
with, and show the evidence it leaves behind.

Record at 1440×900, terminal font ≥ 16 pt, light theme. Keep the cursor still; cut between
commands instead of scrolling fast.

| time | screen | narration (KO) |
|---|---|---|
| 0:00–0:15 | Repo page / terminal at repo root | "Cortensor는 여러 미너가 추론을 나눠 하고, 그 답을 검증한다는 전제로 만들어졌습니다. 그런데 그 답을 믿을지 말지는 누가 정할까요? Quorum은 그 판단을 에이전트에게 맡깁니다." |
| 0:15–0:35 | `cat data/brief.json` (head only) | "브리프에는 6개의 금융 계산 문제와 9개의 미너가 들어 있습니다. 정직한 미너 4개, 반올림하는 미너, 버림하는 미너, 단위를 헷갈리는 미너, 그럴듯하게 틀리는 미너까지." |
| 0:35–0:55 | `python -m quorum audit --model qwen2.5:7b --auto-approve` (Ollama running) | "에이전트는 OpenMinion 0.1 SDK로 돌아갑니다. 7개 툴을 순서대로 호출하고, 숫자는 절대 직접 계산하지 않습니다." |
| 0:55–1:15 | tool call lines (get_brief → probe_network → score_quorum) | "먼저 9개 미너에게 6개 질문을 전부 던집니다. 54번의 프로브. 답변은 단위까지 정규화해서 클러스터로 묶습니다." |
| 1:15–1:35 | `reports/LATEST.md` — quorum table top + T2 row | "T1은 6/8이 일치해서 쿼럼. T2는 5/8, 즉 과반이지만 2/3에 못 미칩니다. 그래서 '믿지 말고 다시 계산'으로 넘깁니다." |
| 1:35–1:55 | `python -m quorum replay` → the "Independent recomputation" table, zoom on T2 | "재계산은 파이썬 금융 엔진이 합니다. 월 0.75%의 실효 연이율 9.381% — 미너 다섯 개가 말한 값과 일치합니다. 모델은 여기에 관여하지 않습니다." |
| 1:55–2:10 | Node report cards, zoom m7-units / m8-slow | "노드 성적표: 단위를 헷갈린 미너와 10배 틀린 미너는 quarantine, 드롭 대상입니다." |
| 2:10–2:25 | `reports/receipt-*.json` tail; run a 4-line verify snippet | "모든 판단은 SHA-256 해시체인 영수증에 묶입니다. 한 줄이라도 고치면 체인이 깨집니다. 발행은 approval 콜백을 통과해야만 나갑니다." |
| 2:25–2:30 | README "Building blocks" table | "OpenMinion 0.1의 툴·권한·서브에이전트·런 팩트를 그대로 썼고, 빌딩블록에서 찾은 문제와 개선안은 submission 폴더에 정리했습니다." |

## B-roll to prepare (not in the 2:30 cut)

* `python -m quorum doctor` — runtime version, config path.
* `pytest -q` — 64 tests green in ~15 s.
* One failed live run against the 0.5B model, showing the finding F1 message
  ("closure judgment unavailable; turn marked unverified") — use it only if you tell the
  audience it is the documented limitation.

## Commands, in order

```bash
# 0. terminal at repo root, venv active
python -m quorum doctor

# 1. the agent run
ollama serve &                       # if not already running
ollama pull qwen2.5:7b
OPENMINION_HOME=$PWD python -m quorum audit --model qwen2.5:7b --auto-approve

# 2. the readable report
sed -n '1,40p' reports/LATEST.md

# 3. the receipt is real
python - <<'PY'
from pathlib import Path
from quorum.core.ledger import Ledger, LedgerEntry
import json
p = sorted(Path("reports").glob("receipt-*.json"))[-1]
data = json.loads(p.read_text())
ledger = Ledger(entries=[LedgerEntry(**e) for e in data["entries"]])
print("chain verified:", ledger.verify())
PY
```

If the live model misbehaves on camera, fall back to:

```bash
python -m quorum audit --scripted --auto-approve
```

and say plainly: "this is the deterministic model double we use in CI; the same code path ran
against qwen2.5:7b a moment ago." Do not present the double as a model.

## After recording

* Upload unlisted → check the captions → switch to public.
* Title: `Quorum — inference quorum audit for Cortensor miners (OpenMinion 0.1 SDK)`.
* Description: repo URL, one paragraph, and the honest note about the 0.5B limitation.
