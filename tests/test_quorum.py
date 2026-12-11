from __future__ import annotations

from quorum.core.quorum import (
    DECISION_ACCEPT,
    DECISION_REJECT,
    DECISION_VERIFY,
    VERDICT_INSUFFICIENT,
    VERDICT_NO_QUORUM,
    VERDICT_PLURALITY,
    VERDICT_QUORUM,
    VERDICT_SPLIT,
    build_node_cards,
    build_observations,
    cluster_answers,
    score_task,
)


def obs(node: str, text: str, *, task: str = "T", latency: int = 100, error: str = ""):
    return build_observations(
        [{"node_id": node, "task_id": task, "text": text, "latency_ms": latency, "error": error}]
    )[0]


def test_cluster_groups_within_tolerance() -> None:
    observations = [
        obs("a", "141,220원"),
        obs("b", "141,000원"),  # -0.16%
        obs("c", "₩150,000"),
    ]
    clusters = cluster_answers(observations)
    assert len(clusters) == 2
    assert clusters[0].members == ["a", "b"]
    assert clusters[1].members == ["c"]


def test_quorum_accepts_when_two_thirds_agree() -> None:
    observations = [obs(n, "100,000원") for n in "abc"] + [obs("d", "120,000원")]
    verdict = score_task("T", observations, expected_unit="KRW", min_responders=3)
    assert verdict.status == VERDICT_QUORUM
    assert verdict.decision == DECISION_ACCEPT
    assert not verdict.needs_verifier
    assert verdict.consensus is not None and verdict.consensus.value == 100000


def test_plurality_needs_verification() -> None:
    observations = [obs("a", "9.38%"), obs("b", "9.38%")] + [
        obs("c", "9%"),
        obs("d", "0.0938"),
        obs("e", "-9.38%"),
    ]
    verdict = score_task("T", observations, expected_unit="%", min_responders=3)
    assert verdict.status == VERDICT_PLURALITY
    assert verdict.decision == DECISION_VERIFY
    assert verdict.needs_verifier


def test_split_needs_verification() -> None:
    observations = [obs(n, f"{v}%") for n, v in zip("abcd", ["1", "2", "3", "4"])]
    verdict = score_task("T", observations, expected_unit="%", min_responders=3)
    assert verdict.status == VERDICT_SPLIT
    assert verdict.decision == DECISION_VERIFY


def test_unit_mismatch_is_refused() -> None:
    observations = [obs(n, "0.0938") for n in "abc"]
    verdict = score_task("T", observations, expected_unit="%", min_responders=3)
    assert verdict.status == VERDICT_NO_QUORUM
    assert verdict.decision == DECISION_REJECT
    assert "unit mismatch" in verdict.note


def test_refusals_are_not_comparable() -> None:
    observations = [
        obs("a", "계산할 수 없습니다"),
        obs("b", "cannot answer"),
        obs("c", "141,220원"),
    ]
    verdict = score_task("T", observations, expected_unit="KRW", min_responders=3)
    assert verdict.comparable == 1
    assert verdict.status == VERDICT_INSUFFICIENT
    assert verdict.decision == DECISION_VERIFY
    assert set(verdict.failed) == {"a", "b"}


def test_all_errors_is_no_quorum() -> None:
    observations = [obs("a", "", error="timeout"), obs("b", "", error="http_error")]
    verdict = score_task("T", observations, expected_unit="KRW")
    assert verdict.status == VERDICT_NO_QUORUM
    assert verdict.decision == DECISION_REJECT
    assert verdict.consensus is None


def test_node_cards_grade_and_latency() -> None:
    observations = [
        obs("good", "100,000원", task="T1", latency=200),
        obs("bad", "200,000원", task="T1", latency=300),
        obs("good", "50,000원", task="T2", latency=250),
        obs("bad", "", task="T2", latency=20000, error="timeout"),
    ]
    verdicts = [
        score_task("T1", [observations[0], observations[1]], expected_unit="KRW", min_responders=2),
        score_task("T2", [observations[2], observations[3]], expected_unit="KRW", min_responders=2),
    ]
    cards = {c.node_id: c for c in build_node_cards(observations, verdicts)}
    assert cards["good"].grade == "reliable"
    assert cards["bad"].grade == "quarantine"
    # A timeout must not pollute the latency distribution.
    assert cards["bad"].p95_latency == 300
    assert cards["bad"].errors == 1
