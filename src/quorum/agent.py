"""The OpenMinion agent definition.

The workflow is deliberately narrow: the agent sequences seven tool calls and
writes the summary; every number it reports comes from either the miners' quorum
or the deterministic verifier.  A model that hallucinates still cannot invent a
number, because it never has one to invent — it can only call a tool.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from openminion import Agent, AgentRunResult

from .audit import AuditSession
from .tools import AUDIT_TOOLS, bind_session

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "agents.json"

INSTRUCTIONS = """\
You are Quorum, an inference quorum auditor for a Cortensor-style miner network.
Your job: for each numeric question, find out whether independent miners agree,
and when they do not, recompute the answer yourself before anyone relies on it.

TO CALL A TOOL, reply with exactly this JSON and nothing else (no prose, no code fences):
{"tool_calls":[{"name":"<tool_name>","arguments":{}}]}
Example: {"tool_calls":[{"name":"get_brief","arguments":{}}]}
Call exactly one tool per turn. Never invent a tool name.
If a tool takes no arguments, send an empty object: {"name":"get_brief","arguments":{}}.
Everything you need is in these tools — do not use a web search or browse.

Follow this playbook in order:
1. get_brief
2. probe_network
3. score_quorum
4. verify_task for each task_id listed in needs_verification (one call per task)
5. node_report_cards
6. seal_audit
7. publish_report with a summary of 2-3 sentences

Rules:
- Never state a number that no tool returned. Do not do arithmetic yourself.
- A task decided "accept" is backed by quorum; a task decided "verify" is backed
  by your recomputation; anything else is refused.
- Name any node graded "quarantine" in your final summary.
- When the playbook is done, answer in at most 120 words with: how many tasks
  reached quorum, which were recomputed, and which node should be dropped.
"""

ApprovalCallback = Callable[[str, dict[str, Any], str], bool]


@dataclass
class AuditRun:
    """Everything we keep from one agent run, for the report and the demo."""

    result: AgentRunResult | None
    session: AuditSession
    transcript: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "session": self.session.status(),
            "transcript": self.transcript,
        }
        if self.result is not None:
            payload["run"] = {
                "text": self.result.text,
                "run_id": self.result.run_id,
                "run_state": self.result.run_state,
                "session_id": self.result.session_id,
                "stats": _jsonable(self.result.stats),
                "metadata": _jsonable(self.result.metadata),
            }
        return payload


def _jsonable(value: Any) -> Any:
    try:
        json.dumps(value)
        return value
    except TypeError:
        return str(value)


def build_agent(
    *,
    session: AuditSession,
    model: str | None,
    config_path: str | Path | None = None,
    agent_id: str = "quorum",
    instructions: str | None = None,
    tools: list[Any] | None = None,
    session_id: str | None = None,
) -> Agent:
    """Wire the session into an OpenMinion ``Agent``."""
    bind_session(session)
    return Agent(
        config_path=str(config_path or CONFIG_PATH),
        agent_id=agent_id,
        model=model,
        instructions=instructions or INSTRUCTIONS,
        tools=list(tools if tools is not None else AUDIT_TOOLS),
        session_id=session_id,
        name="quorum",
    )


def run_audit(
    *,
    session: AuditSession,
    request: str,
    model: str | None,
    approval_callback: ApprovalCallback | None = None,
    config_path: str | Path | None = None,
    agent_id: str = "quorum",
    instructions: str | None = None,
    session_id: str | None = None,
    resume: bool = False,
    timeout_seconds: float | None = 600,
) -> AuditRun:
    """Run one audit turn and keep the result."""
    agent = build_agent(
        session=session,
        model=model,
        config_path=config_path,
        agent_id=agent_id,
        instructions=instructions,
        session_id=session_id,
    )
    result = agent.run(
        request,
        timeout_seconds=timeout_seconds,
        approval_callback=approval_callback,
        resume=resume,
    )
    return AuditRun(result=result, session=session, transcript=[])


__all__ = ["build_agent", "run_audit", "AuditRun", "INSTRUCTIONS", "CONFIG_PATH"]
