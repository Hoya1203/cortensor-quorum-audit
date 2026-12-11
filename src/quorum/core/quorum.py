"""Quorum scoring: turn a pile of miner answers into a decision.

Three questions, in order:

1. Do enough independent miners agree on the same value?   (``cluster``/verdict)
2. If they do not, can we recompute the answer ourselves?   (``needs_verifier``)
3. Which miners keep disagreeing, and should we stop asking them?  (node cards)

Everything is deterministic; the language model only narrates and sequences.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from statistics import median
from typing import Any, Iterable, Mapping, Sequence

from .normalize import NumericAnswer, format_value, numeric_answers_close, parse_numeric

# Verdict labels (also written into the report and the receipt).
VERDICT_QUORUM = "quorum"
VERDICT_PLURALITY = "plurality"
VERDICT_SPLIT = "split"
VERDICT_NO_QUORUM = "no_quorum"
VERDICT_INSUFFICIENT = "insufficient"

DECISION_ACCEPT = "accept"
DECISION_VERIFY = "verify"
DECISION_REJECT = "reject"


@dataclass
class Observation:
    """One miner's answer to one task."""

    node_id: str
    task_id: str
    raw_text: str = ""
    latency_ms: int = 0
    error: str = ""
    answer: NumericAnswer = field(default_factory=lambda: NumericAnswer(None, "", ""))

    @property
    def ok(self) -> bool:
        return not self.error and self.answer.comparable

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "task_id": self.task_id,
            "raw_text": self.raw_text,
            "latency_ms": self.latency_ms,
            "error": self.error,
            "value": self.answer.value,
            "unit": self.answer.unit,
            "comparable": self.ok,
        }


@dataclass
class Cluster:
    value: float
    unit: str
    members: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": self.value,
            "unit": self.unit,
            "label": format_value(self.value, self.unit),
            "members": list(self.members),
            "count": len(self.members),
        }


@dataclass
class TaskVerdict:
    task_id: str
    status: str
    decision: str
    consensus: Cluster | None
    clusters: list[Cluster]
    responders: int
    comparable: int
    failed: list[str]
    agreement_ratio: float
    needs_verifier: bool
    expected_unit: str = ""
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "status": self.status,
            "decision": self.decision,
            "consensus": self.consensus.to_dict() if self.consensus else None,
            "clusters": [c.to_dict() for c in self.clusters],
            "responders": self.responders,
            "comparable": self.comparable,
            "failed": list(self.failed),
            "agreement_ratio": round(self.agreement_ratio, 4),
            "needs_verifier": self.needs_verifier,
            "expected_unit": self.expected_unit,
            "note": self.note,
        }


def _parse_observation(node_id: str, task_id: str, text: str, latency_ms: int, error: str) -> Observation:
    answer = parse_numeric(text) if not error else NumericAnswer(None, "", text, error=error)
    return Observation(
        node_id=node_id,
        task_id=task_id,
        raw_text=text,
        latency_ms=latency_ms,
        error=error,
        answer=answer,
    )


def build_observations(rows: Iterable[Mapping[str, Any]]) -> list[Observation]:
    """Build observations from plain dicts (tool/HTTP friendly)."""
    out: list[Observation] = []
    for row in rows:
        out.append(
            _parse_observation(
                str(row.get("node_id", "")),
                str(row.get("task_id", "")),
                str(row.get("text", "")),
                int(row.get("latency_ms") or 0),
                str(row.get("error") or ""),
            )
        )
    return out


def cluster_answers(
    observations: Sequence[Observation],
    *,
    rel_tolerance: float = 0.005,
    abs_tolerance: float = 0.0,
) -> list[Cluster]:
    """Group comparable answers into value clusters (largest first).

    Clustering is greedy over arrival order and anchored on the first member, so
    two answers that each sit just inside tolerance of an anchor but outside each
    other's still land together — that is the behaviour a reviewer expects from
    "they said roughly the same thing".
    """
    clusters: list[Cluster] = []
    for obs in observations:
        if not obs.ok or obs.answer.value is None:
            continue
        placed = False
        for cluster in clusters:
            anchor = NumericAnswer(cluster.value, cluster.unit, "")
            if numeric_answers_close(
                obs.answer,
                anchor,
                rel_tolerance=rel_tolerance,
                abs_tolerance=abs_tolerance,
            ):
                cluster.members.append(obs.node_id)
                placed = True
                break
        if not placed:
            clusters.append(
                Cluster(
                    value=obs.answer.value,
                    unit=obs.answer.unit,
                    members=[obs.node_id],
                )
            )
    clusters.sort(key=lambda c: len(c.members), reverse=True)
    return clusters


def score_task(
    task_id: str,
    observations: Sequence[Observation],
    *,
    expected_unit: str = "",
    quorum_threshold: float = 2 / 3,
    min_responders: int = 3,
    rel_tolerance: float = 0.005,
    abs_tolerance: float = 0.0,
    allow_verifier: bool = True,
) -> TaskVerdict:
    """Score one task and decide what to do with it."""
    responders = len(observations)
    failed = [o.node_id for o in observations if not o.ok]
    clusters = cluster_answers(
        observations, rel_tolerance=rel_tolerance, abs_tolerance=abs_tolerance
    )
    comparable = sum(len(c.members) for c in clusters)

    if responders == 0:
        return TaskVerdict(
            task_id=task_id,
            status=VERDICT_INSUFFICIENT,
            decision=DECISION_REJECT,
            consensus=None,
            clusters=[],
            responders=0,
            comparable=0,
            failed=[],
            agreement_ratio=0.0,
            needs_verifier=False,
            expected_unit=expected_unit,
            note="no responses",
        )

    if comparable == 0:
        return TaskVerdict(
            task_id=task_id,
            status=VERDICT_NO_QUORUM,
            decision=DECISION_REJECT,
            consensus=None,
            clusters=[],
            responders=responders,
            comparable=0,
            failed=failed,
            agreement_ratio=0.0,
            needs_verifier=False,
            expected_unit=expected_unit,
            note="no comparable numeric answers",
        )

    top = clusters[0]
    ratio = len(top.members) / max(1, comparable)

    # A unit mismatch against the task's unit invalidates the whole round.
    if expected_unit and top.unit != expected_unit:
        return TaskVerdict(
            task_id=task_id,
            status=VERDICT_NO_QUORUM,
            decision=DECISION_REJECT,
            consensus=None,
            clusters=clusters,
            responders=responders,
            comparable=comparable,
            failed=failed,
            agreement_ratio=ratio,
            needs_verifier=False,
            expected_unit=expected_unit,
            note=f"unit mismatch: expected {expected_unit}, got {top.unit or 'none'}",
        )

    if comparable < min_responders:
        return TaskVerdict(
            task_id=task_id,
            status=VERDICT_INSUFFICIENT,
            decision=DECISION_VERIFY if allow_verifier else DECISION_REJECT,
            consensus=top if len(top.members) > 1 else None,
            clusters=clusters,
            responders=responders,
            comparable=comparable,
            failed=failed,
            agreement_ratio=ratio,
            needs_verifier=allow_verifier,
            expected_unit=expected_unit,
            note=f"only {comparable} comparable answers (need {min_responders})",
        )

    if ratio >= quorum_threshold:
        status, decision, needs_verifier = VERDICT_QUORUM, DECISION_ACCEPT, False
        note = f"{len(top.members)}/{comparable} agree"
    elif len(clusters) >= 2 and len(clusters[0].members) > len(clusters[1].members):
        status = VERDICT_PLURALITY
        decision = DECISION_VERIFY if allow_verifier else DECISION_REJECT
        needs_verifier = allow_verifier
        note = (
            f"plurality {len(top.members)}/{comparable} "
            f"(runner-up {len(clusters[1].members)})"
        )
    else:
        status = VERDICT_SPLIT
        decision = DECISION_VERIFY if allow_verifier else DECISION_REJECT
        needs_verifier = allow_verifier
        note = f"split across {len(clusters)} values"

    return TaskVerdict(
        task_id=task_id,
        status=status,
        decision=decision,
        consensus=top,
        clusters=clusters,
        responders=responders,
        comparable=comparable,
        failed=failed,
        agreement_ratio=ratio,
        needs_verifier=needs_verifier,
        expected_unit=expected_unit,
        note=note,
    )


@dataclass
class NodeCard:
    node_id: str
    responses: int = 0
    errors: int = 0
    dissents: int = 0
    agreements: int = 0
    latencies: list[int] = field(default_factory=list)
    verdicts: dict[str, str] = field(default_factory=dict)

    @property
    def dissent_rate(self) -> float:
        judged = self.agreements + self.dissents
        return (self.dissents / judged) if judged else 0.0

    @property
    def error_rate(self) -> float:
        return (self.errors / self.responses) if self.responses else 0.0

    @property
    def p95_latency(self) -> int:
        if not self.latencies:
            return 0
        ordered = sorted(self.latencies)
        index = min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))
        return ordered[index]

    @property
    def grade(self) -> str:
        if self.responses == 0:
            return "unknown"
        if self.error_rate >= 0.4 or self.dissent_rate >= 0.5:
            return "quarantine"
        if self.error_rate > 0 or self.dissent_rate >= 0.2:
            return "watch"
        return "reliable"

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "responses": self.responses,
            "errors": self.errors,
            "dissents": self.dissents,
            "agreements": self.agreements,
            "dissent_rate": round(self.dissent_rate, 4),
            "error_rate": round(self.error_rate, 4),
            "p95_latency_ms": self.p95_latency,
            "median_latency_ms": int(median(self.latencies)) if self.latencies else 0,
            "grade": self.grade,
            "per_task": dict(sorted(self.verdicts.items())),
        }


def build_node_cards(
    observations: Sequence[Observation],
    verdicts: Sequence[TaskVerdict],
) -> list[NodeCard]:
    """Per-node report card: does it agree, does it fail, is it slow?"""
    cards: dict[str, NodeCard] = {}
    for obs in observations:
        card = cards.setdefault(obs.node_id, NodeCard(node_id=obs.node_id))
        card.responses += 1
        if obs.error:
            card.errors += 1
        elif obs.latency_ms:
            # A timeout is not a latency measurement; counting it would make a
            # node look slow rather than broken and hide the error rate.
            card.latencies.append(obs.latency_ms)

    for verdict in verdicts:
        if verdict.consensus is None:
            continue
        agreeing = set(verdict.consensus.members)
        for obs in observations:
            if obs.task_id != verdict.task_id or not obs.ok:
                continue
            card = cards[obs.node_id]
            if obs.node_id in agreeing:
                card.agreements += 1
                card.verdicts[verdict.task_id] = "agree"
            else:
                card.dissents += 1
                card.verdicts[verdict.task_id] = "dissent"

    return sorted(cards.values(), key=lambda c: (c.grade == "reliable", c.dissent_rate))


__all__ = [
    "Observation",
    "Cluster",
    "TaskVerdict",
    "NodeCard",
    "VERDICT_QUORUM",
    "VERDICT_PLURALITY",
    "VERDICT_SPLIT",
    "VERDICT_NO_QUORUM",
    "VERDICT_INSUFFICIENT",
    "DECISION_ACCEPT",
    "DECISION_VERIFY",
    "DECISION_REJECT",
    "build_observations",
    "cluster_answers",
    "score_task",
    "build_node_cards",
]
