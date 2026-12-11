"""The miner side: a simulated Cortensor-style network plus a real HTTP path.

Two kinds of node:

* ``fixture`` - a deterministic stand-in for a miner, so the whole audit runs
  with no network, no keys and no GPU.  Profiles reproduce the failure modes we
  actually see from small local models: rounding, unit confusion, sign flips,
  order-of-magnitude slips, truncation, timeouts and confident hallucination.
* ``http`` - any Ollama / OpenAI-compatible endpoint (Cortensor Portal, a local
  Ollama, a router).  Same probe contract, real model on the other side.

The fixtures know the true answer only so they can *simulate* an error; the
agent never sees it.  The independent recomputation lives in ``core.finance``.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from .core import finance
from .core.normalize import format_value

DEFAULT_PROMPT_SUFFIX = (
    "Answer with the number only, on one line. "
    "Keep the unit (₩ for won, % for rates)."
)


@dataclass
class ProbeResult:
    node_id: str
    task_id: str
    text: str = ""
    latency_ms: int = 0
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "task_id": self.task_id,
            "text": self.text,
            "latency_ms": self.latency_ms,
            "error": self.error,
        }


# --------------------------------------------------------------------------- #
# fixture personalities
# --------------------------------------------------------------------------- #


def _render(value: float, unit: str, style: int = 0) -> str:
    label = format_value(value, unit)
    styes = (
        label,
        f"{label} 정도입니다.",
        f"약 {label}",
        f"계산 결과 {label} 입니다.",
    )
    return styes[style % len(styes)]


def _honest(true_value: float, unit: str, rng: Callable[[], int]) -> str:
    return _render(true_value, unit, rng())


def _rounder(true_value: float, unit: str, rng: Callable[[], int]) -> str:
    if unit == "%":
        return _render(round(true_value, 1), unit, rng())
    return _render(round(true_value / 1000.0) * 1000.0, unit, rng())


def _unit_error(true_value: float, unit: str, rng: Callable[[], int]) -> str:
    if unit == "%":
        return _render(true_value / 100.0, "", rng())
    return _render(true_value, "%", rng())


def _sign_error(true_value: float, unit: str, rng: Callable[[], int]) -> str:
    return _render(-true_value, unit, rng())


def _magnitude_error(true_value: float, unit: str, rng: Callable[[], int]) -> str:
    return _render(true_value * 10.0, unit, rng())


def _truncator(true_value: float, unit: str, rng: Callable[[], int]) -> str:
    return _render(float(int(true_value)), unit, rng())


def _hallucinator(true_value: float, unit: str, rng: Callable[[], int]) -> str:
    return _render(true_value * 1.37 + 11.0, unit, rng())


def _refuser(true_value: float, unit: str, rng: Callable[[], int]) -> str:
    return "이 계산은 제가 정확히 답할 수 없습니다."


_PROFILES: dict[str, tuple[Callable[..., str], int]] = {
    # profile -> (answer maker, simulated latency ms)
    "honest": (_honest, 220),
    "rounder": (_rounder, 180),
    "unit_error": (_unit_error, 260),
    "sign_error": (_sign_error, 240),
    "magnitude_error": (_magnitude_error, 300),
    "truncator": (_truncator, 200),
    "hallucinator": (_hallucinator, 190),
    "refuser": (_refuser, 150),
}


@dataclass
class Node:
    """One miner: a fixture personality or a real HTTP endpoint."""

    node_id: str
    label: str = ""
    kind: str = "fixture"
    profile: str = "honest"
    endpoint: str = ""
    model: str = ""
    timeout_seconds: float = 20.0
    flaky_every: int = 0
    extra_latency_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "label": self.label or self.node_id,
            "kind": self.kind,
            "profile": self.profile if self.kind == "fixture" else "",
            "endpoint": self.endpoint if self.kind == "http" else "",
            "model": self.model,
            "flaky_every": self.flaky_every,
        }


@dataclass
class Task:
    task_id: str
    prompt: str
    verifier: str
    args: dict[str, Any]
    unit: str = "KRW"
    tolerance_rel: float = 0.005
    label: str = ""

    def true_value(self) -> float:
        return finance.compute(self.verifier, self.args)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "label": self.label or self.task_id,
            "prompt": self.prompt,
            "unit": self.unit,
            "tolerance_rel": self.tolerance_rel,
            "verifier": self.verifier,
        }


# --------------------------------------------------------------------------- #
# probing
# --------------------------------------------------------------------------- #


class Network:
    """Runs probes against nodes and collects ``ProbeResult`` objects."""

    def __init__(self, nodes: list[Node], tasks: list[Task]) -> None:
        self.nodes = {node.node_id: node for node in nodes}
        self.tasks = {task.task_id: task for task in tasks}
        # Call counters live on the network, not the node, so rebuilding a
        # network replays exactly the same probe sequence.
        self._counters: dict[str, int] = {}

    # -- public API -------------------------------------------------------- #
    def probe(self, node_id: str, task_id: str) -> ProbeResult:
        node = self.nodes.get(node_id)
        task = self.tasks.get(task_id)
        if node is None:
            return ProbeResult(node_id, task_id, error="unknown_node")
        if task is None:
            return ProbeResult(node_id, task_id, error="unknown_task")
        if node.kind == "http":
            return self._probe_http(node, task)
        return self._probe_fixture(node, task)

    def probe_all(self) -> list[ProbeResult]:
        results: list[ProbeResult] = []
        for task in self.tasks.values():
            for node in self.nodes.values():
                results.append(self.probe(node.node_id, task.task_id))
        return results

    # -- fixture ----------------------------------------------------------- #
    def _probe_fixture(self, node: Node, task: Task) -> ProbeResult:
        calls = self._counters.get(node.node_id, 0) + 1
        self._counters[node.node_id] = calls
        if node.flaky_every and calls % node.flaky_every == 0:
            return ProbeResult(
                node.node_id,
                task.task_id,
                error="timeout",
                latency_ms=int(node.timeout_seconds * 1000),
            )
        maker, base_latency = _PROFILES.get(node.profile, _PROFILES["honest"])
        true_value = task.true_value()
        text = maker(true_value, task.unit, lambda: calls)
        latency = base_latency + node.extra_latency_ms + (len(task.task_id) * 7)
        return ProbeResult(node.node_id, task.task_id, text=text, latency_ms=latency)

    # -- real endpoint ----------------------------------------------------- #
    def _probe_http(self, node: Node, task: Task) -> ProbeResult:
        self._counters[node.node_id] = self._counters.get(node.node_id, 0) + 1
        prompt = f"{task.prompt}\n{DEFAULT_PROMPT_SUFFIX}"
        started = time.perf_counter()
        try:
            text = _http_chat(
                node.endpoint,
                node.model,
                prompt,
                timeout=node.timeout_seconds,
            )
        except _Timeout as exc:
            return ProbeResult(
                node.node_id,
                task.task_id,
                error="timeout",
                latency_ms=int(node.timeout_seconds * 1000),
            )
        except Exception as exc:  # noqa: BLE001 - a broken miner is data
            return ProbeResult(
                node.node_id,
                task.task_id,
                error=f"http_error: {type(exc).__name__}: {exc}"[:200],
                latency_ms=int((time.perf_counter() - started) * 1000),
            )
        return ProbeResult(
            node.node_id,
            task.task_id,
            text=text,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


class _Timeout(Exception):
    pass


def _http_chat(endpoint: str, model: str, prompt: str, *, timeout: float) -> str:
    """POST to an Ollama (``/api/chat``) or OpenAI-style (``/v1/chat/completions``) endpoint."""
    url = endpoint.rstrip("/")
    if url.endswith("/v1/chat/completions") or "/chat/completions" in url:
        body = {
            "model": model or "unknown",
            "messages": [
                {"role": "system", "content": "You are a terse numeric assistant."},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0,
            "stream": False,
        }
        headers = {"Content-Type": "application/json"}
    else:
        if not url.endswith("/api/chat"):
            url = url + "/api/chat"
        body = {
            "model": model or "unknown",
            "messages": [
                {"role": "system", "content": "You are a terse numeric assistant."},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "options": {"temperature": 0.0},
        }
        headers = {"Content-Type": "application/json"}

    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        if "timed out" in str(exc).lower():
            raise _Timeout(str(exc)) from exc
        raise
    except TimeoutError as exc:
        raise _Timeout(str(exc)) from exc

    message = payload.get("message")
    if isinstance(message, dict):
        return str(message.get("content") or "").strip()
    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0]
        if isinstance(first, dict):
            msg = first.get("message")
            if isinstance(msg, dict):
                return str(msg.get("content") or "").strip()
            if isinstance(first.get("text"), str):
                return str(first["text"]).strip()
    return ""


__all__ = ["Node", "Task", "Network", "ProbeResult", "DEFAULT_PROMPT_SUFFIX"]
