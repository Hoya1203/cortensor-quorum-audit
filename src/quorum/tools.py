"""OpenMinion tools: the agent's only way to touch the audit.

Each tool is a thin, JSON-returning wrapper over :class:`quorum.audit.AuditSession`.
Reads are declared ``READ_ONLY`` so the runtime runs them without prompting;
sealing and publishing are writes, and publishing is ``dangerous`` so the runtime
asks for approval before a report leaves the machine.
"""

from __future__ import annotations

import json
from typing import Any

from openminion import tool

from .audit import AuditSession

_SESSION: AuditSession | None = None


def bind_session(session: AuditSession) -> None:
    """Bind the session the tools operate on (one per process)."""
    global _SESSION
    _SESSION = session


def current_session() -> AuditSession:
    if _SESSION is None:  # pragma: no cover - guarded by the CLI
        raise RuntimeError("no audit session bound; call bind_session() first")
    return _SESSION


def _dump(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=False)


@tool(
    min_scope="READ_ONLY",
    idempotent=True,
    description=(
        "List the audit brief: node ids and task ids with units. Call this first."
    ),
)
def get_brief() -> str:
    """Return the brief (nodes + tasks) for this audit."""
    return _dump(current_session().brief_summary())


@tool(
    min_scope="READ_ONLY",
    idempotent=True,
    description=(
        "Probe every miner for every task in one batch. Returns counts of ok and "
        "error probes per task and per node. Call after get_brief."
    ),
)
def probe_network() -> str:
    """Run the probe batch against all miners."""
    return _dump(current_session().probe_network())


@tool(
    min_scope="READ_ONLY",
    idempotent=True,
    description=(
        "Score every probed task into a quorum verdict (quorum, plurality, split, "
        "no_quorum, insufficient) and list which tasks need verification."
    ),
)
def score_quorum() -> str:
    """Cluster the answers and decide per task."""
    return _dump(current_session().score())


@tool(
    min_scope="READ_ONLY",
    idempotent=True,
    description=(
        "Recompute one task from its parameters with the deterministic finance "
        "engine and compare it to the miners' consensus. Argument: task_id."
    ),
)
def verify_task(task_id: str) -> str:
    """Independently recompute one task; never trusts miner text."""
    return _dump(current_session().verify_task(task_id))


@tool(
    min_scope="READ_ONLY",
    idempotent=True,
    description=(
        "Per-node report card: agreement, dissent rate, error rate, p95 latency and "
        "a grade (reliable / watch / quarantine). Call before sealing."
    ),
)
def node_report_cards() -> str:
    """Grade every miner from the probe evidence."""
    return _dump(current_session().node_cards())


@tool(
    idempotent=True,
    description=(
        "Freeze the audit into a hash-chained receipt and JSON payload on disk. "
        "Only call once every task is scored and verified."
    ),
)
def seal_audit() -> str:
    """Seal the run into a receipt."""
    return _dump(current_session().seal())


@tool(
    dangerous=True,
    description=(
        "Publish the human-readable audit report to disk. This leaves the machine "
        "and needs human approval. Argument: summary (2-3 sentences)."
    ),
)
def publish_report(summary: str = "") -> str:
    """Write the Markdown report; approval-gated by the runtime."""
    return _dump(current_session().publish(agent_summary=summary))


@tool(
    min_scope="READ_ONLY",
    idempotent=True,
    description="Current audit progress: probes, scored tasks, verified tasks, receipt entries.",
)
def audit_status() -> str:
    """Report how far the audit has got."""
    return _dump(current_session().status())


AUDIT_TOOLS = [
    get_brief,
    probe_network,
    score_quorum,
    verify_task,
    node_report_cards,
    seal_audit,
    publish_report,
    audit_status,
]


def make_subagent_verifier(parent: Any):
    """A delegated child agent that may only recompute numbers.

    The parent asks it to verify a disputed task; the child has exactly one tool,
    so it cannot wander off, and its result comes back as plain text.
    """
    from openminion import subagent

    return subagent(
        parent,
        name="arithmetic-verifier",
        instructions=(
            "You are an independent arithmetic verifier. You never trust a miner's "
            "text. Call verify_task for the task you are given, then reply with one "
            "line: the recomputed value, and whether the miners' consensus matched."
        ),
        tools=[verify_task],
        timeout_seconds=120,
    )


__all__ = [
    "bind_session",
    "current_session",
    "AUDIT_TOOLS",
    "get_brief",
    "probe_network",
    "score_quorum",
    "verify_task",
    "node_report_cards",
    "seal_audit",
    "publish_report",
    "audit_status",
    "make_subagent_verifier",
]
