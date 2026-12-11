"""A deterministic stand-in for a model, for tests and CI.

The OpenMinion runtime makes several model calls per turn: intent classification,
entry decision, the tool loop itself, and the closure judge.  Testing the
integration with a real model is slow and non-deterministic, so this module
implements the same wire contract (an Ollama chat response) with rules:

* structured phases (``format`` is a JSON schema) get a schema-shaped answer,
* the tool loop walks the Quorum playbook in order,
* once the report is published, the turn closes with a short summary.

It is a test double, not a model: ``README`` documents how to run the same agent
against a real Ollama model instead.
"""

from __future__ import annotations

import json
import re
from typing import Any

_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")


def _decode(text: str) -> Any:
    match = _JSON_BLOCK_RE.search(text or "")
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None


def _unwrap(text: str) -> dict[str, Any] | None:
    """Unwrap the runtime's tool-result envelope down to the tool's own payload.

    The runtime hands tool output back as
    ``{"status": "success", "outputs": {"data": "<json string>"}}``; some phases
    add another layer, so unwrap until a plain object with real keys is found.
    """
    payload = _decode(text)
    for _ in range(4):
        if not isinstance(payload, dict):
            return None
        outputs = payload.get("outputs")
        if not isinstance(outputs, dict):
            return payload
        data = outputs.get("data")
        if isinstance(data, dict):
            payload = data
            continue
        if isinstance(data, str):
            payload = _decode(data)
            continue
        return payload
    return payload if isinstance(payload, dict) else None


def _tool_results(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, dict) or str(message.get("role")) != "tool":
            continue
        payload = _unwrap(str(message.get("content") or ""))
        if payload is not None:
            out.append(payload)
    return out


def _tool_call(name: str, **arguments: Any) -> str:
    return json.dumps(
        {"tool_calls": [{"name": name, "arguments": arguments}]}, ensure_ascii=False
    )


def _structured(schema: dict[str, Any], messages: list[dict[str, Any]]) -> str:
    properties = schema.get("properties") or {}
    keys = set(properties)

    if "satisfied" in keys:  # closure judgment
        return json.dumps(
            {
                "satisfied": True,
                "reason": "the audit playbook finished and the report was published",
                "next_action": "close",
                "final_answer": _final_answer(messages),
            },
            ensure_ascii=False,
        )
    if "intent" in keys:  # intent classification
        return json.dumps(
            {
                "intent": "run",
                "domain": "finance",
                "time_sensitive": False,
                "needs_live_data": False,
                "needs_sources": False,
                "needs_exact_date": False,
                "answer_mode": "local_only",
                "reason": "offline quorum audit over local fixtures",
            },
            ensure_ascii=False,
        )
    if "outcome" in keys or "termination_reason" in keys:
        return json.dumps(
            {"outcome": "quorum", "termination_reason": "none", "items": []},
            ensure_ascii=False,
        )
    if "items" in keys:
        return json.dumps({"items": []}, ensure_ascii=False)
    if "summary" in keys:
        return json.dumps({"summary": "quorum audit"}, ensure_ascii=False)

    payload: dict[str, Any] = {}
    for key, spec in properties.items():
        kind = (spec or {}).get("type")
        if kind == "boolean":
            payload[key] = False
        elif kind == "integer":
            payload[key] = 0
        elif kind == "number":
            payload[key] = 0
        elif kind == "array":
            payload[key] = []
        elif kind in {"object", None}:
            if isinstance(spec, dict) and "properties" in spec:
                payload[key] = {}
            else:
                payload[key] = ""
        else:
            payload[key] = ""
    if "action" in keys:
        payload["action"] = "continue"
    return json.dumps(payload, ensure_ascii=False)


def _parse_tool_payload(text: str) -> dict[str, Any] | None:
    payload = _decode(text)
    return payload if isinstance(payload, dict) else None


_FLAGS: dict[str, bool] = {"brief": False, "cards": False}


def _session():
    """The audit session bound in this process, if any (test-double oracle)."""
    try:
        from . import tools

        return tools._SESSION  # noqa: SLF001 - intentional: same-process test double
    except Exception:  # pragma: no cover - import failure means no oracle
        return None


def _observed_task_ids(messages: list[dict[str, Any]]) -> list[str]:
    """Task ids seen in any tool result so far (usually from ``get_brief``)."""
    ids: list[str] = []
    for payload in _tool_results(messages):
        tasks = payload.get("tasks")
        if isinstance(tasks, list):
            for task in tasks:
                if isinstance(task, dict) and task.get("task_id"):
                    task_id = str(task["task_id"])
                    if task_id not in ids:
                        ids.append(task_id)
    return ids


def _next_from_session() -> str | None:
    """Ask the live audit session what it still needs (deterministic oracle)."""
    session = _session()
    if session is None:
        return None
    if not _FLAGS["brief"]:
        _FLAGS["brief"] = True
        return _tool_call("get_brief")
    if not session.probes:
        return _tool_call("probe_network")
    if not session.verdicts:
        return _tool_call("score_quorum")
    pending = [
        task_id
        for task_id in session.verdicts
        if session.verdicts[task_id].needs_verifier
        and task_id not in session.verifications
    ]
    if pending:
        return _tool_call("verify_task", task_id=pending[0])
    if not _FLAGS["cards"]:
        _FLAGS["cards"] = True
        return _tool_call("node_report_cards")
    if session.sealed is None:
        return _tool_call("seal_audit")
    if session.published_path is None:
        return _tool_call("publish_report", summary=_session_summary(session))
    return _session_answer(session)


def _session_summary(session) -> str:
    accepted = [
        task_id
        for task_id, verdict in session.verdicts.items()
        if verdict.decision == "accept"
    ]
    verified = len(session.verifications)
    from .core.quorum import build_node_cards

    cards = build_node_cards(session.observations, list(session.verdicts.values()))
    quarantine = [card.node_id for card in cards if card.grade == "quarantine"]
    return (
        f"{len(accepted)} tasks reached quorum, {verified} were recomputed independently. "
        f"Drop {', '.join(quarantine) or 'no nodes'}."
    )


def _session_answer(session) -> str:
    return _session_summary(session)


def _next_tool(messages: list[dict[str, Any]]) -> str:
    from_session = _next_from_session()
    if from_session is not None:
        return from_session
    return _final_answer(messages)


def _pending_verification(results: list[dict[str, Any]]) -> str | None:
    needed: list[str] = []
    verified: set[str] = set()
    for payload in results:
        if isinstance(payload.get("needs_verification"), list):
            needed = [str(x) for x in payload["needs_verification"]]
        if "true_value" in payload and payload.get("task_id"):
            verified.add(str(payload["task_id"]))
    for task_id in needed:
        if task_id not in verified:
            return task_id
    return None


def _summary_from(results: list[dict[str, Any]]) -> str:
    accepted = verify = 0
    quarantine: list[str] = []
    for payload in results:
        if isinstance(payload.get("accepted"), list):
            accepted = len(payload["accepted"])
        if isinstance(payload.get("needs_verification"), list):
            verify = len(payload["needs_verification"])
        if isinstance(payload.get("quarantine"), list):
            quarantine = [str(x) for x in payload["quarantine"]]
    return (
        f"{accepted} tasks reached quorum, {verify} were recomputed independently. "
        f"Drop {', '.join(quarantine) or 'no nodes'}."
    )


def _last_assistant_text(messages: list[dict[str, Any]]) -> str:
    for message in reversed(messages):
        if not isinstance(message, dict) or str(message.get("role")) != "assistant":
            continue
        content = str(message.get("content") or "").strip()
        if content and '"tool_calls"' not in content:
            return content
    return ""


def _final_answer(messages: list[dict[str, Any]]) -> str:
    return _last_assistant_text(messages) or _summary_from(_tool_results(messages))


def respond(payload: dict[str, Any]) -> str:
    """Return the assistant content for one request."""
    import os

    messages = payload.get("messages") if isinstance(payload.get("messages"), list) else []
    format_spec = payload.get("format")
    if os.environ.get("QUORUM_DEBUG") == "1":
        import sys

        roles = [str(m.get("role")) for m in messages if isinstance(m, dict)]
        tail = ""
        for m in reversed(messages):
            if isinstance(m, dict) and str(m.get("role")) == "tool":
                tail = str(m.get("content"))[:200].replace("\n", " ")
                break
        payloads = _tool_results(messages)
        sys.stderr.write(
            f"[scripted] roles={roles} format={'yes' if format_spec else 'no'} "
            f"tools_n={len(payloads)} last_keys={sorted(payloads[-1]) if payloads else []}\n"
        )
    if isinstance(format_spec, dict):
        return _structured(format_spec, messages)
    if format_spec == "json":
        return json.dumps({"ok": True})
    return _next_tool(messages)


__all__ = ["respond"]
