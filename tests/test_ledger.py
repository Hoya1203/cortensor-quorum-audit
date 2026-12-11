from __future__ import annotations

import json

from quorum.core.ledger import Ledger, payload_digest


def test_chain_verifies_and_links() -> None:
    ledger = Ledger()
    first = ledger.append("probe_batch", {"probes": 3})
    second = ledger.append("quorum_scores", {"verdicts": 6})
    assert first.prev_hash == "0" * 64
    assert second.prev_hash == first.hash
    ok, reason = ledger.verify()
    assert ok, reason


def test_tampering_breaks_the_chain() -> None:
    ledger = Ledger()
    ledger.append("probe_batch", {"probes": 3})
    ledger.append("quorum_scores", {"verdicts": 6})
    ledger.entries[0].payload_digest = payload_digest({"probes": 999})
    ok, reason = ledger.verify()
    assert not ok
    assert "hash mismatch" in reason


def test_prev_hash_tampering_is_detected() -> None:
    ledger = Ledger()
    ledger.append("a", {})
    ledger.append("b", {})
    ledger.entries[1].prev_hash = "f" * 64
    ok, reason = ledger.verify()
    assert not ok
    assert "prev_hash" in reason


def test_payload_digest_is_order_insensitive() -> None:
    assert payload_digest({"a": 1, "b": 2}) == payload_digest({"b": 2, "a": 1})
    assert payload_digest({"a": 1}) != payload_digest({"a": 2})


def test_write_is_serialisable(tmp_path) -> None:
    ledger = Ledger()
    ledger.append("x", {"n": 1})
    path = ledger.write(tmp_path / "receipt.json")
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["verified"] is True
    assert payload["entries"][0]["kind"] == "x"
