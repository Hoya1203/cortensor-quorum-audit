"""Numeric answer normalization.

Miners answer in prose.  Before any agreement can be measured we have to turn
"약 1,234,500원 정도입니다" into a comparable number and unit.  Everything here is
deterministic and unit-aware, because "1.2" and "1.2%" are different answers and
a quorum built on top of sloppy parsing is worse than no quorum at all.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_NUM_RE = re.compile(
    r"(?P<sign>[-+\u2212])?\s*(?P<num>\d{1,3}(?:[,\u00a0]\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
)
_SCALE_WORDS = (
    ("억", 100_000_000.0),
    ("만", 10_000.0),
    ("천", 1_000.0),
)
_PERCENT_TOKENS = ("%", "퍼센트", "percent", "pct")
_CURRENCY_TOKENS = ("원", "krw", "₩", "won")

# Words that make an answer non-comparable or explicitly refused.
_REFUSAL_RE = re.compile(
    r"(답변\s*불가|계산할\s*수\s*없|모르겠|unknown|cannot|can't|unable|refuse|no idea)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class NumericAnswer:
    """A parsed numeric answer with its unit."""

    value: float | None
    unit: str
    raw: str
    refused: bool = False
    error: str = ""

    @property
    def comparable(self) -> bool:
        return self.value is not None and not self.refused


def parse_numeric(text: str) -> NumericAnswer:
    """Extract the first meaningful number from ``text``.

    Returns a ``NumericAnswer`` whose ``value`` is ``None`` when nothing usable
    was found, so callers never have to distinguish "0" from "missing".
    """
    raw = (text or "").strip()
    if not raw:
        return NumericAnswer(value=None, unit="", raw=raw, error="empty")
    if _REFUSAL_RE.search(raw):
        return NumericAnswer(value=None, unit="", raw=raw, refused=True, error="refusal")

    lowered = raw.lower()
    unit = ""
    if any(token in lowered for token in _PERCENT_TOKENS):
        unit = "%"
    elif any(token in lowered for token in _CURRENCY_TOKENS):
        unit = "KRW"

    match = _NUM_RE.search(raw)
    if match is None:
        return NumericAnswer(value=None, unit=unit, raw=raw, error="no_number")

    number_text = match.group("num").replace(",", "").replace("\u00a0", "")
    try:
        value = float(number_text)
    except ValueError:  # pragma: no cover - regex guarantees a float
        return NumericAnswer(value=None, unit=unit, raw=raw, error="unparseable")

    if match.group("sign") in {"-", "\u2212"}:
        value = -value

    trailing = raw[match.end() : match.end() + 12]
    for word, scale in _SCALE_WORDS:
        if trailing.strip().startswith(word):
            value *= scale
            if not unit and scale >= 10_000:
                unit = "KRW"
            break

    # A percentage must not be silently compared to a won amount.
    if unit == "%" and "%%" in raw:
        return NumericAnswer(value=None, unit=unit, raw=raw, error="ambiguous_unit")

    return NumericAnswer(value=value, unit=unit, raw=raw)


def values_close(
    a: float,
    b: float,
    *,
    rel_tolerance: float = 0.005,
    abs_tolerance: float = 0.0,
) -> bool:
    """Compare two numbers with a relative + absolute tolerance band."""
    if a == b:
        return True
    diff = abs(a - b)
    if diff <= abs_tolerance:
        return True
    scale = max(abs(a), abs(b))
    return scale > 0 and diff / scale <= rel_tolerance


def numeric_answers_close(
    a: NumericAnswer,
    b: NumericAnswer,
    *,
    rel_tolerance: float = 0.005,
    abs_tolerance: float = 0.0,
) -> bool:
    """Unit-aware comparison; mismatched units never agree."""
    if not (a.comparable and b.comparable):
        return False
    if a.unit != b.unit:
        return False
    assert a.value is not None and b.value is not None
    return values_close(
        a.value, b.value, rel_tolerance=rel_tolerance, abs_tolerance=abs_tolerance
    )


def format_value(value: float, unit: str) -> str:
    """Render a value the way a Korean finance report would read it."""
    if unit == "%":
        return f"{value:,.3f}".rstrip("0").rstrip(".") + "%"
    if unit == "KRW":
        return f"₩{value:,.0f}"
    if value == int(value):
        return f"{int(value):,}"
    return f"{value:,.4f}".rstrip("0").rstrip(".")


__all__ = [
    "NumericAnswer",
    "parse_numeric",
    "values_close",
    "numeric_answers_close",
    "format_value",
]
