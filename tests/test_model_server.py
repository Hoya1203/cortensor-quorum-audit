from __future__ import annotations

import json

from quorum.local_model_server import render_prompt, _ollama_chat_response


def test_render_prompt_uses_chatml_roles() -> None:
    prompt = render_prompt(
        [
            {"role": "system", "content": "be terse"},
            {"role": "user", "content": "hi"},
        ]
    )
    assert prompt.startswith("<|im_start|>system\nbe terse<|im_end|>")
    assert "<|im_start|>user\nhi<|im_end|>" in prompt
    assert prompt.endswith("<|im_start|>assistant\n")


def test_tool_results_are_folded_into_a_user_turn() -> None:
    prompt = render_prompt(
        [
            {"role": "user", "content": "probe"},
            {"role": "tool", "name": "probe_network", "content": '{"probes": 48}'},
        ]
    )
    assert "TOOL RESULT (probe_network)" in prompt
    assert '{"probes": 48}' in prompt


def test_priority_calls_are_replayed_in_the_fallback_contract() -> None:
    prompt = render_prompt(
        [
            {"role": "user", "content": "go"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "function": {
                            "name": "get_brief",
                            "arguments": "{}",
                        }
                    }
                ],
            },
        ]
    )
    assert '"tool_calls"' in prompt
    assert '"name": "get_brief"' in prompt


def test_no_think_prefills_an_empty_reasoning_block() -> None:
    prompt = render_prompt([{"role": "user", "content": "hi"}], no_think=True)
    assert prompt.endswith("<|im_start|>assistant\n<\u200b/think>\n\n")


def test_chat_response_shape() -> None:
    payload = _ollama_chat_response(
        model="m",
        content="hello",
        stats={"latency_ms": 12, "prompt_tokens": 5, "completion_tokens": 2},
    )
    assert payload["message"] == {"role": "assistant", "content": "hello"}
    assert payload["done"] is True
    assert payload["eval_count"] == 2
    json.dumps(payload)  # must serialise
