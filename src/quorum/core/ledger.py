"""Append-only hash-chained audit receipt.

Every audit run writes a receipt where each entry commits to the previous one,
so a report cannot be edited after the fact without breaking the chain.  This is
the same shape as the receipts in our other audit work: cheap, offline, and
verifiable with 20 lines of Python.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GENESIS = "0" * 64


def _canonical(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def payload_digest(payload: Any) -> str:
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


@dataclass
class LedgerEntry:
    seq: int
    kind: str
    payload_digest: str
    prev_hash: str
    hash: str
    at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "kind": self.kind,
            "payload_digest": self.payload_digest,
            "prev_hash": self.prev_hash,
            "hash": self.hash,
            "at": self.at,
        }


@dataclass
class Ledger:
    """In-memory chain with a verify() that recomputes every link."""

    entries: list[LedgerEntry] = field(default_factory=list)

    @property
    def head(self) -> str:
        return self.entries[-1].hash if self.entries else GENESIS

    def append(self, kind: str, payload: Any, *, at: str | None = None) -> LedgerEntry:
        seq = len(self.entries) + 1
        prev_hash = self.head
        digest = payload_digest(payload)
        stamp = at or datetime.now(timezone.utc).isoformat(timespec="seconds")
        link = hashlib.sha256(
            _canonical(
                {
                    "seq": seq,
                    "kind": kind,
                    "payload_digest": digest,
                    "prev_hash": prev_hash,
                    "at": stamp,
                }
            ).encode("utf-8")
        ).hexdigest()
        entry = LedgerEntry(
            seq=seq,
            kind=kind,
            payload_digest=digest,
            prev_hash=prev_hash,
            hash=link,
            at=stamp,
        )
        self.entries.append(entry)
        return entry

    def verify(self) -> tuple[bool, str]:
        prev = GENESIS
        for entry in self.entries:
            if entry.prev_hash != prev:
                return False, f"entry {entry.seq}: prev_hash does not match chain"
            link = hashlib.sha256(
                _canonical(
                    {
                        "seq": entry.seq,
                        "kind": entry.kind,
                        "payload_digest": entry.payload_digest,
                        "prev_hash": entry.prev_hash,
                        "at": entry.at,
                    }
                ).encode("utf-8")
            ).hexdigest()
            if link != entry.hash:
                return False, f"entry {entry.seq}: hash mismatch"
            prev = entry.hash
        return True, "ok"

    def to_dict(self) -> dict[str, Any]:
        ok, reason = self.verify()
        return {
            "head": self.head,
            "verified": ok,
            "reason": reason,
            "entries": [e.to_dict() for e in self.entries],
        }

    def write(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return path


__all__ = ["Ledger", "LedgerEntry", "payload_digest", "GENESIS"]
