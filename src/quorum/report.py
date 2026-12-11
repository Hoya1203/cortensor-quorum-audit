"""Report rendering (Markdown + a machine-readable payload)."""

from __future__ import annotations

import json
from typing import Any, Mapping, Sequence

from .core.normalize import format_value

_STATUS_BADGE = {
    "quorum": "✅ quorum",
    "plurality": "🟡 plurality",
    "split": "🟠 split",
    "no_quorum": "⛔ no quorum",
    "insufficient": "⚪ insufficient",
}

_GRADE_BADGE = {
    "reliable": "✅ reliable",
    "watch": "🟡 watch",
    "quarantine": "⛔ quarantine",
    "unknown": "⚪ unknown",
}


def _consensus_label(verdict: Mapping[str, Any]) -> str:
    consensus = verdict.get("consensus")
    if not isinstance(consensus, Mapping):
        return "—"
    value = consensus.get("value")
    unit = str(consensus.get("unit") or "")
    if value is None:
        return "—"
    return format_value(float(value), unit)


def render_markdown(audit: Mapping[str, Any]) -> str:
    brief = audit.get("brief") or {}
    verdicts: Sequence[Mapping[str, Any]] = audit.get("verdicts") or []
    verifications: Mapping[str, Any] = audit.get("verifications") or {}
    cards: Sequence[Mapping[str, Any]] = audit.get("node_cards") or []
    receipt = audit.get("receipt") or {}

    lines: list[str] = []
    lines.append(f"# {brief.get('title') or 'Inference quorum audit'}")
    lines.append("")
    lines.append(
        f"- nodes: **{len(brief.get('nodes') or [])}** · tasks: **{len(brief.get('tasks') or [])}**"
    )
    policy = brief.get("policy") or {}
    lines.append(
        f"- policy: quorum ≥ {policy.get('quorum_threshold')}, "
        f"min responders {policy.get('min_responders')}, "
        f"tolerance {policy.get('rel_tolerance')}"
    )
    lines.append(f"- receipt head: `{receipt.get('head', '')[:16]}…` "
                 f"(verified: {receipt.get('verified')})")
    lines.append("")

    lines.append("## Quorum results")
    lines.append("")
    lines.append("| task | verdict | consensus | agreeing | decision | note |")
    lines.append("|---|---|---|---|---|---|")
    for verdict in verdicts:
        lines.append(
            "| {task} | {status} | {consensus} | {agree}/{comparable} | {decision} | {note} |".format(
                task=verdict.get("task_id"),
                status=_STATUS_BADGE.get(str(verdict.get("status")), verdict.get("status")),
                consensus=_consensus_label(verdict),
                agree=_top_cluster_size(verdict),
                comparable=verdict.get("comparable"),
                decision=verdict.get("decision"),
                note=str(verdict.get("note") or "").replace("|", "/"),
            )
        )
    lines.append("")

    if verifications:
        lines.append("## Independent recomputation")
        lines.append("")
        lines.append("| task | recomputed | consensus matched | disagrees with |")
        lines.append("|---|---|---|---|")
        for task_id, result in verifications.items():
            lines.append(
                "| {task} | {value} | {matched} | {dissent} |".format(
                    task=task_id,
                    value=format_value(
                        float(result.get("true_value") or 0.0),
                        str(result.get("unit") or ""),
                    ),
                    matched="yes" if result.get("consensus_matched") else "**no**",
                    dissent=", ".join(result.get("dissent_nodes") or []) or "—",
                )
            )
        lines.append("")

    lines.append("## Node report cards")
    lines.append("")
    lines.append("| node | grade | responses | errors | dissent rate | p95 latency |")
    lines.append("|---|---|---|---|---|---|")
    for card in cards:
        lines.append(
            "| {node} | {grade} | {resp} | {errors} | {dissent:.0%} | {p95} ms |".format(
                node=card.get("node_id"),
                grade=_GRADE_BADGE.get(str(card.get("grade")), card.get("grade")),
                resp=card.get("responses"),
                errors=card.get("errors"),
                dissent=float(card.get("dissent_rate") or 0.0),
                p95=card.get("p95_latency_ms"),
            )
        )
    lines.append("")

    if audit.get("agent_summary"):
        lines.append("## Agent summary")
        lines.append("")
        lines.append(str(audit["agent_summary"]).strip())
        lines.append("")

    if receipt:
        lines.append("## Receipt")
        lines.append("")
        lines.append("```json")
        lines.append(
            json.dumps(
                {
                    "head": receipt.get("head", ""),
                    "entries": len(receipt.get("entries") or []),
                    "verified": bool(receipt.get("verified")),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        lines.append("```")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _top_cluster_size(verdict: Mapping[str, Any]) -> int:
    clusters = verdict.get("clusters") or []
    if not clusters:
        return 0
    first = clusters[0]
    if isinstance(first, Mapping):
        return int(first.get("count") or len(first.get("members") or []))
    return 0


__all__ = ["render_markdown"]
