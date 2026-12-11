from __future__ import annotations

import json
from pathlib import Path

from quorum.audit import AuditSession
from quorum.report import render_markdown


def run_full_audit(out_dir: Path) -> AuditSession:
    session = AuditSession.from_brief_path(None, out_dir)
    session.probe_network()
    scored = session.score()
    for task_id in scored["needs_verification"]:
        session.verify_task(task_id)
    session.node_cards()
    session.seal()
    session.publish(agent_summary="test summary")
    return session


def test_full_audit_produces_verified_receipt(tmp_path: Path) -> None:
    session = run_full_audit(tmp_path)
    assert session.sealed is not None
    receipt = session.sealed["receipt"]
    assert receipt["verified"] is True
    assert len(receipt["entries"]) >= 6
    assert session.published_path is not None
    assert session.published_path.exists()


def test_audit_json_is_written_and_reloadable(tmp_path: Path) -> None:
    session = run_full_audit(tmp_path)
    assert session.sealed is not None
    audit_path = Path(session.sealed["_paths"]["audit"])
    payload = json.loads(audit_path.read_text(encoding="utf-8"))
    assert payload["brief"]["tasks"]
    assert payload["verdicts"]
    assert payload["receipt"]["verified"] is True
    assert payload["digest"]


def test_verification_matches_true_value(tmp_path: Path) -> None:
    session = AuditSession.from_brief_path(None, tmp_path)
    session.probe_network()
    session.score()
    task = session.brief.tasks[1]
    result = session.verify_task(task.task_id)
    assert result["true_value"] == task.true_value()
    assert result["consensus_matched"] is True
    assert result["dissent_nodes"]


def test_seal_without_scoring_fails(tmp_path: Path) -> None:
    session = AuditSession.from_brief_path(None, tmp_path)
    assert "error" in session.seal()


def test_unknown_task_verification(tmp_path: Path) -> None:
    session = AuditSession.from_brief_path(None, tmp_path)
    assert "error" in session.verify_task("nope")


def test_receipt_is_stable_for_same_evidence(tmp_path: Path) -> None:
    first = AuditSession.from_brief_path(None, tmp_path / "a")
    first.probe_network()
    first.score()
    first.seal()
    second = AuditSession.from_brief_path(None, tmp_path / "b")
    second.probe_network()
    second.score()
    second.seal()
    assert first.sealed and second.sealed
    # Same evidence, same digest — the audit is reproducible.
    assert first.sealed["digest"] == second.sealed["digest"]


def test_report_markdown_sections(tmp_path: Path) -> None:
    session = run_full_audit(tmp_path)
    assert session.sealed is not None
    markdown = render_markdown(session.sealed)
    assert "# Cortensor" in markdown
    assert "## Quorum results" in markdown
    assert "## Node report cards" in markdown
    assert "quarantine" in markdown
    assert "## Receipt" in markdown
