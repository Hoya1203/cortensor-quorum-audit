from __future__ import annotations

import json
from pathlib import Path

from quorum import tools
from quorum.audit import AuditSession


def fresh(tmp_path: Path) -> AuditSession:
    session = AuditSession.from_brief_path(None, tmp_path)
    tools.bind_session(session)
    return session


def test_tools_are_openminion_tools() -> None:
    for fn in tools.AUDIT_TOOLS:
        assert hasattr(fn, "tool_decl"), fn
        assert fn.tool_decl.name


def test_get_brief_returns_nodes_and_tasks(tmp_path: Path) -> None:
    fresh(tmp_path)
    payload = json.loads(tools.get_brief())
    assert payload["nodes"]
    assert payload["tasks"]
    assert len(payload["tasks"][0]) <= 4  # brief summary stays small for the model


def test_playbook_through_tools(tmp_path: Path) -> None:
    fresh(tmp_path)
    probe = json.loads(tools.probe_network())
    assert probe["probes"] > 0
    scored = json.loads(tools.score_quorum())
    assert scored["verdicts"]
    for task_id in scored["needs_verification"]:
        result = json.loads(tools.verify_task(task_id))
        assert result["consensus_matched"] is True
    cards = json.loads(tools.node_report_cards())
    assert cards["quarantine"]
    sealed = json.loads(tools.seal_audit())
    assert sealed["sealed"] is True
    assert sealed["receipt_verified"] is True
    published = json.loads(tools.publish_report("done"))
    assert Path(published["published"]).exists()


def test_publish_is_marked_dangerous_and_reads_are_not() -> None:
    assert tools.publish_report.tool_decl.dangerous is True
    assert tools.seal_audit.tool_decl.dangerous is False
    assert tools.probe_network.tool_decl.dangerous is False


def test_status_reports_progress(tmp_path: Path) -> None:
    session = fresh(tmp_path)
    tools.probe_network()
    tools.score_quorum()
    status = json.loads(tools.audit_status())
    assert status["probes"] == session.status()["probes"]
    assert status["scored_tasks"] == len(session.brief.tasks)


def test_subagent_verifier_is_built() -> None:
    from openminion import Agent

    parent = Agent(config_path="config/agents.json", agent_id="quorum", model="test")
    child = tools.make_subagent_verifier(parent)
    assert isinstance(child, Agent)
    assert "verify_task" in child.tools
    assert child.name == "arithmetic-verifier"
