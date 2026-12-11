from __future__ import annotations

import json

from quorum.brief import load_brief
from quorum.miners import Network


def test_brief_loads_and_is_complete() -> None:
    brief = load_brief()
    assert len(brief.tasks) >= 5
    assert len(brief.nodes) >= 6
    ids = {t.task_id for t in brief.tasks}
    assert len(ids) == len(brief.tasks)


def test_every_task_has_a_working_verifier() -> None:
    brief = load_brief()
    for task in brief.tasks:
        value = task.true_value()
        assert isinstance(value, float)
        assert value != 0


def test_fixture_probes_are_deterministic() -> None:
    brief = load_brief()
    first = brief.network().probe_all()
    second = brief.network().probe_all()
    assert [p.to_dict() for p in first] == [p.to_dict() for p in second]


def test_honest_nodes_answer_true_value() -> None:
    from quorum.core.normalize import parse_numeric, values_close

    brief = load_brief()
    network = Network(brief.nodes, brief.tasks)
    task = brief.tasks[0]
    result = network.probe("m1-alpha", task.task_id)
    assert not result.error
    parsed = parse_numeric(result.text)
    assert parsed.comparable
    # Rendering rounds to the unit's precision, so compare inside tolerance.
    assert values_close(parsed.value, task.true_value(), rel_tolerance=0.001)


def test_flaky_node_times_out_on_schedule() -> None:
    brief = load_brief()
    network = Network(brief.nodes, brief.tasks)
    node = network.nodes["m6-trunc"]
    assert node.flaky_every == 4
    errors = [
        network.probe("m6-trunc", task.task_id).error for task in brief.tasks[:4]
    ]
    assert errors[:3] == ["", "", ""]
    assert errors[3] == "timeout"


def test_unknown_node_and_task_are_errors() -> None:
    brief = load_brief()
    network = brief.network()
    assert network.probe("nope", brief.tasks[0].task_id).error == "unknown_node"
    assert network.probe(brief.nodes[0].node_id, "nope").error == "unknown_task"


def test_http_node_reports_error_without_endpoint(monkeypatch) -> None:
    from quorum.miners import Node, Network, Task

    node = Node(
        node_id="remote",
        kind="http",
        endpoint="http://127.0.0.1:9/api/chat",
        model="x",
        timeout_seconds=1,
    )
    task = Task(
        task_id="T",
        prompt="1+1?",
        verifier="sum_amounts",
        args={"amounts": [1, 1]},
        unit="",
    )
    network = Network([node], [task])
    result = network.probe("remote", "T")
    assert result.error
