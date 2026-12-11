"""Local, credential-free model server that speaks the Ollama chat API.

Why this exists
---------------
The hackathon asks for a *real model-backed run*.  OpenMinion's ``ollama``
provider is credential-free and talks to ``http://127.0.0.1:11434``, so any
laptop that runs ``ollama serve`` already works with this project unchanged.

For reproducible runs on a machine without Ollama (CI, a fresh container, an
old laptop), this module serves the same wire protocol backed by llama.cpp and
a small GGUF file.  OpenMinion cannot tell the difference: same
``POST /api/chat`` request, same ``message.content`` response.

Run it::

    python -m quorum.local_model_server --model models/qwen2.5-0.5b-instruct-q4_k_m.gguf

Endpoints: ``GET /api/version``, ``GET /api/tags``, ``POST /api/show``,
``POST /api/chat`` (streaming and non-streaming).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

DEFAULT_MODEL_PATH = Path(
    os.environ.get(
        "QUORUM_MODEL_PATH",
        "models/qwen2.5-0.5b-instruct-q4_k_m.gguf",
    )
)
DEFAULT_MODEL_NAME = os.environ.get("QUORUM_MODEL_NAME", "quorum-local:0.5b")
DEFAULT_MAX_TOKENS = int(os.environ.get("QUORUM_MAX_TOKENS", "320"))

_CHATML_START = "<|im_start|>"
_CHATML_END = "<|im_end|>"
_STOP_TOKENS = [_CHATML_END, _CHATML_START, "<|endoftext|>"]


# --------------------------------------------------------------------------- #
# prompt rendering
# --------------------------------------------------------------------------- #


def _stringify_content(content: Any) -> str:
    """Ollama content may be a string or a list of content parts."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return str(content)


def _render_tool_calls(tool_calls: Any) -> str:
    """Render an assistant message's tool calls back into the fallback contract.

    OpenMinion (and Ollama) accept ``{"tool_calls":[{"name":..,"arguments":{}}]}``
    in assistant text.  Replaying a model's own earlier call in that same shape
    keeps the transcript self-consistent for small models.
    """
    if not isinstance(tool_calls, list) or not tool_calls:
        return ""
    rendered: list[dict[str, Any]] = []
    for call in tool_calls:
        if not isinstance(call, dict):
            continue
        function = call.get("function") if isinstance(call.get("function"), dict) else {}
        name = str(function.get("name") or call.get("name") or "").strip()
        arguments = function.get("arguments", call.get("arguments", {}))
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments)
            except json.JSONDecodeError:
                arguments = {"_raw": arguments}
        if name:
            rendered.append({"name": name, "arguments": arguments or {}})
    if not rendered:
        return ""
    return json.dumps({"tool_calls": rendered}, ensure_ascii=False)


def render_prompt(messages: list[dict[str, Any]], *, no_think: bool = False) -> str:
    """Render OpenMinion's message list into a ChatML prompt.

    ``tool`` messages have no ChatML role, so they are folded into a user turn
    with an explicit ``TOOL RESULT`` marker — the convention small chat models
    follow most reliably.
    """
    chunks: list[str] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "user").strip().lower()
        content = _stringify_content(message.get("content"))
        tool_calls = message.get("tool_calls")
        rendered_calls = _render_tool_calls(tool_calls)
        if rendered_calls:
            content = (content + "\n" + rendered_calls).strip()

        if role == "tool":
            name = str(message.get("name") or "").strip()
            header = f"TOOL RESULT ({name})" if name else "TOOL RESULT"
            chunks.append(
                f"{_CHATML_START}user\n{header}:\n{content}{_CHATML_END}\n"
            )
            continue
        if role not in {"system", "user", "assistant"}:
            role = "user"
        chunks.append(f"{_CHATML_START}{role}\n{content}{_CHATML_END}\n")
    chunks.append(f"{_CHATML_START}assistant\n")
    if no_think:
        # Qwen3 opens a reasoning block by default; pre-filling an empty one
        # switches it to its non-thinking path.
        chunks.append("<\u200b/think>\n\n")
    return "".join(chunks)


# --------------------------------------------------------------------------- #
# tool-call support (Ollama's ``tools`` field)
# --------------------------------------------------------------------------- #

_TOOL_CALL_BLOCK_RE = re.compile(r"\{[\s\S]*?\}")
_CLI_CALL_RE = re.compile(r"^\s*([a-zA-Z_][\w.]*)\s*\(([^)]*)\)\s*$")


def _tool_functions(tools: Any) -> list[dict[str, Any]]:
    """Normalise Ollama/OpenAI tool payloads into ``{name, description, parameters}``."""
    if not isinstance(tools, list):
        return []
    out: list[dict[str, Any]] = []
    for item in tools:
        if not isinstance(item, dict):
            continue
        function = item.get("function") if isinstance(item.get("function"), dict) else item
        name = str(function.get("name") or "").strip()
        if not name:
            continue
        parameters = function.get("parameters")
        out.append(
            {
                "name": name,
                "description": str(function.get("description") or "").strip(),
                "parameters": parameters if isinstance(parameters, dict) else {},
            }
        )
    return out


def render_tools_block(tools: list[dict[str, Any]]) -> str:
    """A compact tool list small models can actually read.

    Ollama does the same thing server-side: tools are rendered into the prompt
    and the model's reply is parsed back into ``message.tool_calls``.
    """
    if not tools:
        return ""
    lines = ["Available tools (call at most one per turn):"]
    for tool in tools:
        params = tool["parameters"].get("properties") or {}
        required = set(tool["parameters"].get("required") or [])
        arg_bits = []
        for arg_name, spec in params.items():
            kind = str((spec or {}).get("type") or "string")
            arg_bits.append(f"{arg_name}:{kind}{'' if arg_name in required else '?'}")
        signature = ", ".join(arg_bits)
        lines.append(f"- {tool['name']}({signature}): {tool['description'][:160]}")
    lines.append(
        'Reply with only: {"tool_calls":[{"name":"<tool>","arguments":{...}}]} '
        "or, when the work is done, a normal text answer."
    )
    return "\n".join(lines)


def extract_tool_calls(
    text: str, tools: list[dict[str, Any]]
) -> list[dict[str, Any]] | None:
    """Pull a structured tool call out of free text and clean its arguments.

    Only arguments the tool schema declares are kept: a small model likes to add
    stray keys, and the runtime's arg model rejects extras outright.
    """
    if not tools:
        return None
    by_name = {tool["name"]: tool for tool in tools}

    raw_call: dict[str, Any] | None = None
    cli_match = _CLI_CALL_RE.match(text.strip())
    if cli_match and cli_match.group(1) in by_name:
        raw_call = {"name": cli_match.group(1), "arguments": {}}
    else:
        for candidate in _json_candidates(text):
            payload = _decode_json(candidate)
            if not isinstance(payload, dict):
                continue
            calls = payload.get("tool_calls")
            if isinstance(calls, list) and calls and isinstance(calls[0], dict):
                raw_call = calls[0]
                break
            if isinstance(payload.get("name"), str) and payload["name"] in by_name:
                raw_call = {"name": payload["name"], "arguments": payload.get("arguments") or {}}
                break
    if not raw_call:
        return None

    function = raw_call.get("function") if isinstance(raw_call.get("function"), dict) else raw_call
    name = str(function.get("name") or "").strip()
    if name not in by_name:
        return None
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        arguments = _decode_json(arguments) or {}
    if not isinstance(arguments, dict):
        arguments = {}
    schema_params = (by_name[name]["parameters"].get("properties")) or {}
    cleaned = {k: v for k, v in arguments.items() if k in schema_params}
    return [{"function": {"name": name, "arguments": cleaned}}]


def _json_candidates(text: str) -> list[str]:
    candidates: list[str] = []
    for match in _TOOL_CALL_BLOCK_RE.finditer(text or ""):
        candidates.append(match.group(0))
    return candidates


def _decode_json(candidate: str) -> Any:
    for attempt in (candidate, candidate.replace("'" , '"')):
        try:
            return json.loads(attempt)
        except (json.JSONDecodeError, TypeError):
            continue
    return None


# --------------------------------------------------------------------------- #
# generation
# --------------------------------------------------------------------------- #


@dataclass
class LlamaEngine:
    """Thin llama.cpp wrapper with lazy load and a generation lock."""

    model_path: Path
    model_name: str
    n_ctx: int = 6144
    n_threads: int = 4
    n_batch: int = 256
    no_think: bool = False
    _llama: Any = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def load(self) -> Any:
        with self._lock:
            if self._llama is None:
                from llama_cpp import Llama  # imported lazily: only needed here

                self._llama = Llama(
                    model_path=str(self.model_path),
                    n_ctx=self.n_ctx,
                    n_threads=self.n_threads,
                    n_batch=self.n_batch,
                    verbose=False,
                    logits_all=False,
                )
            return self._llama

    def generate(
        self,
        prompt: str,
        *,
        max_tokens: int = 512,
        temperature: float = 0.2,
        top_p: float = 0.9,
        stop: list[str] | None = None,
        seed: int | None = None,
        grammar: Any = None,
    ) -> tuple[str, dict[str, Any]]:
        llama = self.load()
        started = time.perf_counter()
        with self._lock:
            kwargs: dict[str, Any] = {
                "prompt": prompt,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "top_p": top_p,
                "stop": list(_STOP_TOKENS) + list(stop or []),
                "echo": False,
                "seed": seed if seed is not None else 0,
            }
            if grammar is not None:
                kwargs["grammar"] = grammar
            result = llama.create_completion(**kwargs)
        elapsed = time.perf_counter() - started
        choice = (result.get("choices") or [{}])[0]
        text = str(choice.get("text") or "")
        usage = result.get("usage") or {}
        stats = {
            "latency_ms": int(elapsed * 1000),
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
        }
        return text.strip(), stats


# --------------------------------------------------------------------------- #
# HTTP surface
# --------------------------------------------------------------------------- #


def _ollama_chat_response(
    *,
    model: str,
    content: str,
    stats: dict[str, Any],
    tool_calls: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {
        "model": model,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()),
        "message": message,
        "done": True,
        "done_reason": "stop",
        "total_duration": int(stats.get("latency_ms", 0)) * 1_000_000,
        "eval_count": int(stats.get("completion_tokens", 0)),
        "prompt_eval_count": int(stats.get("prompt_tokens", 0)),
    }


class _Handler(BaseHTTPRequestHandler):
    engine: LlamaEngine | None = None
    scripted: bool = False
    configured_name: str = DEFAULT_MODEL_NAME
    server_version = "QuorumLocalModel/0.1"

    @property
    def model_name(self) -> str:
        return self.engine.model_name if self.engine is not None else self.configured_name

    # -- helpers ---------------------------------------------------------- #
    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def _send_json(self, payload: dict[str, Any], status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        if os.environ.get("QUORUM_MODEL_SERVER_QUIET") == "1":
            return
        sys.stderr.write("[local-model] " + fmt % args + "\n")

    # -- routes ----------------------------------------------------------- #
    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/api/version"):
            self._send_json({"version": "0.1.0-quorum"})
            return
        if self.path.startswith("/api/tags"):
            self._send_json(
                {
                    "models": [
                        {
                            "name": self.model_name,
                            "model": self.model_name,
                            "size": self.engine.model_path.stat().st_size
                    if self.engine and self.engine.model_path.exists()
                    else 0,
                            "details": {"family": "qwen2", "parameter_size": "0.5B"},
                        }
                    ]
                }
            )
            return
        self._send_json({"error": "not found"}, status=404)

    def do_POST(self) -> None:  # noqa: N802
        payload = self._read_json()
        if self.path.startswith("/api/show"):
            self._send_json(
                {
                    "model": str(payload.get("model") or self.model_name),
                    "details": {"family": "qwen2", "parameter_size": "0.5B"},
                    "capabilities": ["completion"],
                }
            )
            return
        if self.path.startswith("/api/chat"):
            self._handle_chat(payload)
            return
        self._send_json({"error": "not found"}, status=404)

    def _handle_chat(self, payload: dict[str, Any]) -> None:
        messages = payload.get("messages")
        if not isinstance(messages, list) or not messages:
            self._send_json({"error": "messages required"}, status=400)
            return
        options = payload.get("options") if isinstance(payload.get("options"), dict) else {}
        max_tokens = int(options.get("num_predict") or DEFAULT_MAX_TOKENS)
        temperature = float(options.get("temperature", 0.2))
        top_p = float(options.get("top_p", 0.9))
        stop = options.get("stop") if isinstance(options.get("stop"), list) else None
        format_spec = payload.get("format")
        grammar = _grammar_for_format(format_spec) if _grammar_enabled() else None
        if isinstance(format_spec, dict):
            # Constrained decoding already enforces the schema; this nudge only
            # helps the model pick sensible values inside it.
            messages = list(messages) + [
                {
                    "role": "system",
                    "content": "Return only a valid JSON object. No prose, no markdown fences.",
                }
            ]
        tools = _tool_functions(payload.get("tools"))
        if tools and format_spec is None:
            messages = list(messages) + [
                {"role": "system", "content": render_tools_block(tools)}
            ]
        prompt = render_prompt(messages, no_think=self.engine.no_think if self.engine else False)
        model_name = str(payload.get("model") or self.model_name)
        if self.scripted:
            from .scripted_model import respond as scripted_respond

            text = scripted_respond(payload)
            stats = {"latency_ms": 1, "prompt_tokens": 0, "completion_tokens": 0}
        else:
            try:
                text, stats = self.engine.generate(
                    prompt,
                    max_tokens=max(1, min(max_tokens, 2048)),
                    temperature=temperature,
                    top_p=top_p,
                    stop=stop,
                    grammar=grammar,
                )
            except Exception as exc:  # noqa: BLE001 - surfaced to the provider as a 500
                self._send_json({"error": f"generation failed: {exc}"}, status=500)
                return

        if os.environ.get("QUORUM_MODEL_SERVER_QUIET") != "1":
            sys.stderr.write(
                "[local-model] turn: prompt=%d completion=%d latency=%dms prompt_chars=%d\n"
                % (
                    stats.get("prompt_tokens", 0),
                    stats.get("completion_tokens", 0),
                    stats.get("latency_ms", 0),
                    len(prompt),
                )
            )
        if os.environ.get("QUORUM_DEBUG") == "1":
            sys.stderr.write("[local-model] out> " + text[:400].replace("\n", " | ") + "\n")

        if not payload.get("stream"):
            self._send_json(
                _ollama_chat_response(
                    model=model_name,
                    content=text,
                    stats=stats,
                    tool_calls=extract_tool_calls(text, tools),
                )
            )
            return

        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.end_headers()
        for chunk in _chunk_text(text):
            line = {
                "model": model_name,
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "message": {"role": "assistant", "content": chunk},
                "done": False,
            }
            self.wfile.write((json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8"))
            self.wfile.flush()
        final = _ollama_chat_response(model=model_name, content="", stats=stats)
        self.wfile.write((json.dumps(final, ensure_ascii=False) + "\n").encode("utf-8"))
        self.wfile.flush()


def _chunk_text(text: str, size: int = 24) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)] or [""]


def _grammar_enabled() -> bool:
    """Grammar-constrained decoding is opt-in.

    llama.cpp's JSON-schema → GBNF converter aborts on deeply nested schemas
    (OpenMinion's ClosureJudgment exceeds its 256-frame recursion limit), so it
    is off by default and only useful for hand-flattened schemas.
    """
    return os.environ.get("QUORUM_GRAMMAR", "0") == "1"


_GRAMMAR_CACHE: dict[str, Any] = {}


def _grammar_for_format(format_spec: Any) -> Any:
    """Build (and cache) a llama.cpp grammar for Ollama's ``format`` field.

    Ollama's ``format`` is ``"json"`` or a JSON schema. OpenMinion uses the
    schema form for its structured phases (closure judgment, typed outputs),
    so constraining the decoder is what makes small local models usable there.
    """
    if format_spec is None:
        return None
    try:
        from llama_cpp import LlamaGrammar
    except Exception:  # pragma: no cover - llama_cpp missing
        return None
    if isinstance(format_spec, str):
        if format_spec.strip().lower() != "json":
            return None
        key = "__json__"
        if key not in _GRAMMAR_CACHE:
            _GRAMMAR_CACHE[key] = LlamaGrammar.from_json_schema(
                json.dumps({"type": "object"})
            )
        return _GRAMMAR_CACHE[key]
    if not isinstance(format_spec, dict):
        return None
    key = json.dumps(format_spec, sort_keys=True)
    if key not in _GRAMMAR_CACHE:
        try:
            _GRAMMAR_CACHE[key] = LlamaGrammar.from_json_schema(key)
        except Exception:  # pragma: no cover - unsupported schema shape
            _GRAMMAR_CACHE[key] = None
    return _GRAMMAR_CACHE[key]


def serve(
    model_path: Path | str | None,
    *,
    host: str = "127.0.0.1",
    port: int = 11434,
    model_name: str = DEFAULT_MODEL_NAME,
    n_ctx: int = 6144,
    n_threads: int = 4,
    warmup: bool = True,
    no_think: bool = False,
    scripted: bool = False,
) -> ThreadingHTTPServer:
    """Start the HTTP server.

    ``scripted=True`` serves the deterministic test double in
    :mod:`quorum.scripted_model` instead of loading a GGUF.
    """
    engine: LlamaEngine | None = None
    if not scripted:
        resolved = Path(str(model_path))
        if not resolved.exists():
            raise SystemExit(
                f"model file not found: {resolved}\n"
                "Download a GGUF (see README) or run a real `ollama serve` instead."
            )
        engine = LlamaEngine(
            model_path=resolved,
            model_name=model_name,
            n_ctx=n_ctx,
            n_threads=n_threads,
            no_think=no_think,
        )
    handler = type(
        "QuorumHandler",
        (_Handler,),
        {"engine": engine, "scripted": scripted, "configured_name": model_name},
    )
    httpd = ThreadingHTTPServer((host, port), handler)
    if warmup and engine is not None:
        engine.load()
    return httpd


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=str(DEFAULT_MODEL_PATH))
    parser.add_argument("--host", default=os.environ.get("QUORUM_MODEL_HOST", "127.0.0.1"))
    parser.add_argument(
        "--port", type=int, default=int(os.environ.get("QUORUM_MODEL_PORT", "11434"))
    )
    parser.add_argument("--name", default=DEFAULT_MODEL_NAME)
    parser.add_argument("--n-ctx", type=int, default=6144)
    parser.add_argument("--threads", type=int, default=os.cpu_count() or 4)
    parser.add_argument("--no-warmup", action="store_true")
    parser.add_argument(
        "--scripted",
        action="store_true",
        help="serve the deterministic test double instead of a GGUF",
    )
    parser.add_argument(
        "--no-think",
        action="store_true",
        help="pre-fill an empty reasoning block (Qwen3 non-thinking mode)",
    )
    args = parser.parse_args(argv)

    httpd = serve(
        Path(args.model),
        host=args.host,
        port=args.port,
        model_name=args.name,
        n_ctx=args.n_ctx,
        n_threads=args.threads,
        warmup=not args.no_warmup,
        no_think=args.no_think,
        scripted=getattr(args, "scripted", False),
    )
    print(
        f"local model server ready on http://{args.host}:{args.port} "
        f"(model={args.name}, file={args.model})",
        flush=True,
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
