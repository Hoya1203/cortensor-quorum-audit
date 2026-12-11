"""Audit session: the state one agent run works on.

The session owns the facts (probes, verdicts, verifications, the receipt) and
exposes them as small, JSON-returning operations.  Tools in ``tools.py`` are thin
wrappers over this class; the CLI and the tests use it directly.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .brief import Brief, load_brief
from .core import finance
from .core.ledger import Ledger, payload_digest
from .core.normalize import format_value
from .core.quorum import (
    DECISION_ACCEPT,
    DECISION_REJECT,
    DECISION_VERIFY,
    Observation,
    TaskVerdict,
    build_node_cards,
    build_observations,
    cluster_answers,
    score_task,
)
from .miners import Network, ProbeResult
from .report import render_markdown


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class AuditSession:
    brief: Brief
    out_dir: Path
    network: Network = field(init=False)
    probes: list[ProbeResult] = field(default_factory=list)
    verdicts: dict[str, TaskVerdict] = field(default_factory=dict)
    verifications: dict[str, dict[str, Any]] = field(default_factory=dict)
    ledger: Ledger = field(default_factory=Ledger)
    sealed: dict[str, Any] | None = None
    published_path: Path | None = None

    def __post_init__(self) -> None:
        self.network = self.brief.network()

    # -- construction ------------------------------------------------------ #
    @classmethod
    def from_brief_path(
        cls, brief_path: str | Path | None, out_dir: str | Path
    ) -> "AuditSession":
        return cls(brief=load_brief(brief_path), out_dir=Path(out_dir))

    # -- reads ------------------------------------------------------------- #
    @property
    def observations(self) -> list[Observation]:
        return build_observations(
            [
                {
                    "node_id": p.node_id,
                    "task_id": p.task_id,
                    "text": p.text,
                    "latency_ms": p.latency_ms,
                    "error": p.error,
                }
                for p in self.probes
            ]
        )

    def brief_summary(self) -> dict[str, Any]:
        payload = self.brief.to_dict()
        payload["tasks"] = [
            {k: v for k, v in task.items() if k in {"task_id", "label", "unit"}}
            for task in payload["tasks"]
        ]
        return payload

    # -- steps ------------------------------------------------------------- #
    def probe_network(self) -> dict[str, Any]:
        """Probe every miner for every task and summarise what came back."""
        self.probes = self.network.probe_all()
        self.ledger.append(
            "probe_batch",
            {
                "probes": [p.to_dict() for p in self.probes],
                "at": _now(),
            },
        )
        per_task: dict[str, dict[str, int]] = {}
        per_node: dict[str, dict[str, int]] = {}
        for probe in self.probes:
            task_row = per_task.setdefault(probe.task_id, {"ok": 0, "errors": 0})
            node_row = per_node.setdefault(probe.node_id, {"ok": 0, "errors": 0})
            key = "errors" if probe.error else "ok"
            task_row[key] += 1
            node_row[key] += 1
        return {
            "probes": len(self.probes),
            "per_task": per_task,
            "per_node": per_node,
            "errors": [f"{p.node_id}/{p.task_id}: {p.error}" for p in self.probes if p.error],
            "next": "score_quorum",
        }

    def score(self) -> dict[str, Any]:
        """Score every task and store the verdicts."""
        observations = self.observations
        verdicts: dict[str, TaskVerdict] = {}
        for task in self.brief.tasks:
            task_obs = [o for o in observations if o.task_id == task.task_id]
            verdicts[task.task_id] = score_task(
                task.task_id,
                task_obs,
                expected_unit=task.unit,
                quorum_threshold=self.brief.quorum_threshold,
                min_responders=self.brief.min_responders,
                rel_tolerance=task.tolerance_rel or self.brief.rel_tolerance,
                abs_tolerance=self.brief.abs_tolerance,
            )
        self.verdicts = verdicts
        payload = [v.to_dict() for v in verdicts.values()]
        self.ledger.append("quorum_scores", payload)
        return {
            "verdicts": payload,
            "needs_verification": [
                v.task_id for v in verdicts.values() if v.needs_verifier
            ],
            "accepted": [v.task_id for v in verdicts.values() if v.decision == DECISION_ACCEPT],
            "next": "verify_task (for each task in needs_verification), then node_cards, then seal_audit",
        }

    def verify_task(self, task_id: str) -> dict[str, Any]:
        """Recompute one task from its parameters — no model in the loop."""
        task = next((t for t in self.brief.tasks if t.task_id == task_id), None)
        if task is None:
            return {"error": f"unknown task: {task_id}"}
        try:
            true_value = finance.compute(task.verifier, task.args)
        except Exception as exc:  # noqa: BLE001 - a bad brief is data too
            return {"task_id": task_id, "error": f"verifier failed: {exc}"}

        observations = [o for o in self.observations if o.task_id == task_id]
        result: dict[str, Any] = {
            "task_id": task_id,
            "unit": task.unit,
            "true_value": true_value,
            "true_label": format_value(true_value, task.unit),
            "verifier": task.verifier,
            "args": task.args,
        }

        verdict = self.verdicts.get(task_id)
        clusters = (
            verdict.clusters
            if verdict is not None
            else cluster_answers(
                observations,
                rel_tolerance=task.tolerance_rel or self.brief.rel_tolerance,
                abs_tolerance=self.brief.abs_tolerance,
            )
        )
        matched = None
        for cluster in clusters:
            if cluster.unit != task.unit:
                continue
            tolerance = task.tolerance_rel or self.brief.rel_tolerance
            if abs(cluster.value - true_value) <= abs(true_value) * tolerance + 1e-9:
                matched = cluster
                break
        result["consensus_matched"] = matched is not None
        result["matched_nodes"] = list(matched.members) if matched else []
        result["dissent_nodes"] = sorted(
            {
                o.node_id
                for o in observations
                if o.ok and (matched is None or o.node_id not in matched.members)
            }
        )
        result["unusable_nodes"] = sorted({o.node_id for o in observations if not o.ok})
        self.verifications[task_id] = result
        self.ledger.append("verification", result)
        return result

    def node_cards(self) -> dict[str, Any]:
        cards = build_node_cards(self.observations, list(self.verdicts.values()))
        payload = [c.to_dict() for c in cards]
        self.ledger.append("node_cards", payload)
        return {
            "node_cards": payload,
            "quarantine": [c["node_id"] for c in payload if c["grade"] == "quarantine"],
            "next": "seal_audit",
        }

    # -- closure ----------------------------------------------------------- #
    def build_audit_payload(self) -> dict[str, Any]:
        cards = build_node_cards(self.observations, list(self.verdicts.values()))
        return {
            "generated_at": _now(),
            "brief": self.brief.to_dict(),
            "probes": [p.to_dict() for p in self.probes],
            "verdicts": [v.to_dict() for v in self.verdicts.values()],
            "verifications": self.verifications,
            "node_cards": [c.to_dict() for c in cards],
            "receipt": self.ledger.to_dict(),
        }

    def seal(self) -> dict[str, Any]:
        """Freeze the run into a receipt + JSON payload on disk."""
        if not self.verdicts:
            return {"error": "nothing to seal: score_quorum has not run"}
        payload = self.build_audit_payload()
        digest = payload_digest(
            {
                "verdicts": payload["verdicts"],
                "verifications": payload["verifications"],
                "node_cards": payload["node_cards"],
            }
        )
        self.ledger.append("audit_sealed", {"digest": digest, "at": _now()})
        payload["receipt"] = self.ledger.to_dict()
        payload["digest"] = digest

        self.out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        json_path = self.out_dir / f"audit-{stamp}.json"
        receipt_path = self.out_dir / f"receipt-{stamp}.json"
        json_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self.ledger.write(receipt_path)
        self.sealed = payload
        self.sealed["_paths"] = {"audit": str(json_path), "receipt": str(receipt_path)}
        return {
            "sealed": True,
            "digest": digest,
            "receipt_head": payload["receipt"]["head"],
            "receipt_verified": payload["receipt"]["verified"],
            "paths": self.sealed["_paths"],
            "next": "publish_report (needs approval)",
        }

    def publish(self, *, agent_summary: str = "") -> dict[str, Any]:
        """Write the human-readable report. This is the step that leaves the box."""
        payload = self.sealed or self.build_audit_payload()
        if agent_summary:
            payload["agent_summary"] = agent_summary
        markdown = render_markdown(payload)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        path = self.out_dir / "LATEST.md"
        path.write_text(markdown, encoding="utf-8")
        self.published_path = path
        self.ledger.append("report_published", {"path": str(path), "at": _now()})
        if self.sealed is not None:
            self.sealed["receipt"] = self.ledger.to_dict()
            receipt_path = Path(self.sealed["_paths"]["receipt"])
            self.ledger.write(receipt_path)
        return {"published": str(path), "bytes": len(markdown.encode("utf-8"))}

    # -- convenience ------------------------------------------------------- #
    def status(self) -> dict[str, Any]:
        return {
            "probes": len(self.probes),
            "scored_tasks": len(self.verdicts),
            "verified_tasks": len(self.verifications),
            "sealed": self.sealed is not None,
            "published": str(self.published_path) if self.published_path else None,
            "receipt_entries": len(self.ledger.entries),
        }


def summarize_for_agent(session: AuditSession) -> str:
    """A compact, model-friendly digest used by the closing turn."""
    if not session.verdicts:
        return "no verdicts"
    accepted = [v.task_id for v in session.verdicts.values() if v.decision == DECISION_ACCEPT]
    verify = [v.task_id for v in session.verdicts.values() if v.decision == DECISION_VERIFY]
    reject = [v.task_id for v in session.verdicts.values() if v.decision == DECISION_REJECT]
    return (
        f"accepted={accepted} verify={verify} rejected={reject} "
        f"verifications={len(session.verifications)}"
    )


__all__ = ["AuditSession", "summarize_for_agent"]
