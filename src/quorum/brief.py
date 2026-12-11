"""Loading an audit brief (the miner list and the probe battery)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .miners import Network, Node, Task

DEFAULT_BRIEF = Path(__file__).resolve().parents[2] / "data" / "brief.json"


@dataclass
class Brief:
    title: str
    tasks: list[Task]
    nodes: list[Node]
    quorum_threshold: float = 2 / 3
    min_responders: int = 3
    rel_tolerance: float = 0.005
    abs_tolerance: float = 0.0

    def network(self) -> Network:
        return Network(self.nodes, self.tasks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "tasks": [t.to_dict() for t in self.tasks],
            "nodes": [n.to_dict() for n in self.nodes],
            "policy": {
                "quorum_threshold": self.quorum_threshold,
                "min_responders": self.min_responders,
                "rel_tolerance": self.rel_tolerance,
                "abs_tolerance": self.abs_tolerance,
            },
        }


def load_brief(path: str | Path | None = None) -> Brief:
    brief_path = Path(path) if path else DEFAULT_BRIEF
    payload = json.loads(brief_path.read_text(encoding="utf-8"))
    policy = payload.get("policy") or {}
    tasks = [
        Task(
            task_id=str(item["task_id"]),
            prompt=str(item["prompt"]),
            verifier=str(item["verifier"]),
            args=dict(item.get("args") or {}),
            unit=str(item.get("unit") or "KRW"),
            tolerance_rel=float(item.get("tolerance_rel") or 0.005),
            label=str(item.get("label") or item["task_id"]),
        )
        for item in payload.get("tasks") or []
    ]
    nodes = [
        Node(
            node_id=str(item["node_id"]),
            label=str(item.get("label") or item["node_id"]),
            kind=str(item.get("kind") or "fixture"),
            profile=str(item.get("profile") or "honest"),
            endpoint=str(item.get("endpoint") or ""),
            model=str(item.get("model") or ""),
            timeout_seconds=float(item.get("timeout_seconds") or 20.0),
            flaky_every=int(item.get("flaky_every") or 0),
            extra_latency_ms=int(item.get("extra_latency_ms") or 0),
        )
        for item in payload.get("nodes") or []
    ]
    if not tasks:
        raise ValueError(f"brief has no tasks: {brief_path}")
    if not nodes:
        raise ValueError(f"brief has no nodes: {brief_path}")
    return Brief(
        title=str(payload.get("title") or "Cortensor inference quorum audit"),
        tasks=tasks,
        nodes=nodes,
        quorum_threshold=float(policy.get("quorum_threshold") or 2 / 3),
        min_responders=int(policy.get("min_responders") or 3),
        rel_tolerance=float(policy.get("rel_tolerance") or 0.005),
        abs_tolerance=float(policy.get("abs_tolerance") or 0.0),
    )


__all__ = ["Brief", "load_brief", "DEFAULT_BRIEF"]
