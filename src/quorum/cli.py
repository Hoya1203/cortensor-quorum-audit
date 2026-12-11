"""Command line entry point for the Quorum audit.

    python -m quorum replay        # deterministic, no model — the CI path
    python -m quorum audit         # model-driven (Ollama / Portal / local GGUF)
    python -m quorum doctor        # what the runtime thinks of this machine
    python -m quorum serve-model   # Ollama-compatible server on :11434
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .audit import AuditSession

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "reports"
DEFAULT_REQUEST = (
    "Run the quorum audit for this brief. When the playbook is finished, tell me "
    "which tasks reached quorum, which you recomputed yourself, and which miner to drop."
)


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


# --------------------------------------------------------------------------- #
# deterministic path
# --------------------------------------------------------------------------- #


def _replay(brief: str | None, out: str | Path) -> dict[str, Any]:
    session = AuditSession.from_brief_path(brief, out)
    session.brief_summary()
    probe = session.probe_network()
    scored = session.score()
    for task_id in scored["needs_verification"]:
        session.verify_task(task_id)
    cards = session.node_cards()
    sealed = session.seal()
    published = session.publish(agent_summary="(deterministic replay — no model in the loop)")
    return {
        "probe": probe,
        "scored": scored,
        "quarantine": cards["quarantine"],
        "sealed": sealed,
        "published": published,
        "status": session.status(),
    }


def cmd_replay(args: argparse.Namespace) -> int:
    started = time.perf_counter()
    outcome = _replay(args.brief, args.out)
    elapsed = time.perf_counter() - started
    print(json.dumps(outcome, ensure_ascii=False, indent=2))
    print(f"\nreplay finished in {elapsed:.2f}s", file=sys.stderr)
    return 0


# --------------------------------------------------------------------------- #
# model-driven path
# --------------------------------------------------------------------------- #


def _start_local_model(
    path: str | None, port: int, threads: int, no_think: bool, scripted: bool = False
) -> Any:
    from .local_model_server import serve

    httpd = serve(
        Path(path) if path else None,
        port=port,
        n_threads=threads,
        no_think=no_think,
        warmup=not scripted,
        scripted=scripted,
    )
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def cmd_audit(args: argparse.Namespace) -> int:
    from .agent import run_audit

    httpd = None
    if args.scripted:
        httpd = _start_local_model(None, args.port, args.threads, False, scripted=True)
    elif args.local_model:
        httpd = _start_local_model(
            args.local_model, args.port, args.threads, args.no_think
        )

    session = AuditSession.from_brief_path(args.brief, args.out)

    def approval(tool_name: str, payload: dict[str, Any], approval_id: str) -> bool:
        if args.auto_approve:
            print(f"[approval] auto-approved {tool_name} ({approval_id})", file=sys.stderr)
            return True
        prompt = (
            f"\n[approval] {tool_name} wants to run\n"
            f"  args: {json.dumps(payload, ensure_ascii=False)[:400]}\n"
            "  approve? [y/N] "
        )
        try:
            answer = input(prompt).strip().lower()
        except EOFError:
            answer = ""
        approved = answer in {"y", "yes"}
        print(f"[approval] {tool_name}: {'approved' if approved else 'denied'}", file=sys.stderr)
        return approved

    started = time.perf_counter()
    try:
        run = run_audit(
            session=session,
            request=args.request,
            model=args.model,
            approval_callback=approval,
            session_id=args.session_id,
            resume=args.resume,
            timeout_seconds=args.timeout,
        )
    finally:
        if httpd is not None:
            httpd.shutdown()
    elapsed = time.perf_counter() - started

    args.out.mkdir(parents=True, exist_ok=True)
    record = run.to_dict()
    record["elapsed_seconds"] = round(elapsed, 1)
    record["model"] = "scripted-test-double" if args.scripted else args.model
    path = args.out / f"run-{_stamp()}.json"
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== agent answer ===")
    print(run.result.text if run.result else "(no result)")
    print("\n=== run ===")
    print(
        json.dumps(
            {
                "elapsed_seconds": round(elapsed, 1),
                "run_state": run.result.run_state if run.result else None,
                "stats": run.result.stats if run.result else {},
                "session": session.status(),
                "record": str(path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


# --------------------------------------------------------------------------- #
# diagnostics
# --------------------------------------------------------------------------- #


def cmd_doctor(args: argparse.Namespace) -> int:
    from .agent import CONFIG_PATH

    report: dict[str, Any] = {
        "config_path": str(CONFIG_PATH),
        "config_exists": CONFIG_PATH.exists(),
        "openminion_home": os.environ.get("OPENMINION_HOME", ""),
        "python": sys.version.split()[0],
    }
    try:
        import openminion

        report["openminion_version"] = openminion.__version__
    except Exception as exc:  # noqa: BLE001
        report["openminion_version"] = f"unavailable: {exc}"
    try:
        report["brief_tasks"] = len(AuditSession.from_brief_path(args.brief, args.out).brief.tasks)
    except Exception as exc:  # noqa: BLE001
        report["brief_tasks"] = f"unavailable: {exc}"
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def cmd_serve_model(args: argparse.Namespace) -> int:
    from .local_model_server import main as server_main

    argv = [
        "--model",
        args.local_model,
        "--port",
        str(args.port),
        "--threads",
        str(args.threads),
    ]
    if args.no_think:
        argv.append("--no-think")
    if args.scripted:
        argv.append("--scripted")
    return server_main(argv)


# --------------------------------------------------------------------------- #
# parser
# --------------------------------------------------------------------------- #


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="quorum", description=__doc__)
    parser.add_argument("--brief", default=None, help="path to brief.json")
    parser.add_argument("--out", default=str(DEFAULT_OUT), type=Path)
    sub = parser.add_subparsers(dest="command", required=True)

    replay = sub.add_parser("replay", help="deterministic audit, no model")
    replay.add_argument("--brief", default=None)
    replay.add_argument("--out", default=str(DEFAULT_OUT), type=Path)
    replay.set_defaults(func=cmd_replay)

    audit = sub.add_parser("audit", help="run the model-driven audit")
    audit.add_argument("--brief", default=None)
    audit.add_argument("--out", default=str(DEFAULT_OUT), type=Path)
    audit.add_argument("--model", default=os.environ.get("QUORUM_MODEL", "quorum-local:0.5b"))
    audit.add_argument("--local-model", default=None, help="GGUF file to serve locally")
    audit.add_argument(
        "--scripted",
        action="store_true",
        help="run against the deterministic test double (no model weights)",
    )
    audit.add_argument("--port", type=int, default=int(os.environ.get("QUORUM_MODEL_PORT", "11434")))
    audit.add_argument("--threads", type=int, default=2)
    audit.add_argument("--no-think", action="store_true")
    audit.add_argument("--auto-approve", action="store_true")
    audit.add_argument("--request", default=DEFAULT_REQUEST)
    audit.add_argument("--session-id", default=None)
    audit.add_argument("--resume", action="store_true")
    audit.add_argument("--timeout", type=float, default=600.0)
    audit.set_defaults(func=cmd_audit)

    doctor = sub.add_parser("doctor", help="print runtime readiness")
    doctor.add_argument("--brief", default=None)
    doctor.add_argument("--out", default=str(DEFAULT_OUT), type=Path)
    doctor.set_defaults(func=cmd_doctor)

    serve = sub.add_parser("serve-model", help="serve a GGUF through the Ollama API")
    serve.add_argument("--local-model", default=str(ROOT / "models/qwen2.5-0.5b-instruct-q4_k_m.gguf"))
    serve.add_argument("--port", type=int, default=11434)
    serve.add_argument("--threads", type=int, default=2)
    serve.add_argument("--no-think", action="store_true")
    serve.add_argument("--scripted", action="store_true")
    serve.set_defaults(func=cmd_serve_model)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
