from __future__ import annotations

import pytest

from quorum.core.normalize import (
    format_value,
    numeric_answers_close,
    parse_numeric,
    values_close,
)


@pytest.mark.parametrize(
    "text,value,unit",
    [
        ("₩141,220", 141220.0, "KRW"),
        ("141,220원 정도입니다.", 141220.0, "KRW"),
        ("약 241,250 원", 241250.0, "KRW"),
        ("9.381%", 9.381, "%"),
        ("실효 연이율은 9.38 퍼센트입니다", 9.38, "%"),
        ("-4%", -4.0, "%"),
        ("−4%", -4.0, "%"),
        ("1.2억", 120000000.0, "KRW"),
        ("3만원", 30000.0, "KRW"),
        ("48,400", 48400.0, ""),
    ],
)
def test_parse_numeric(text: str, value: float, unit: str) -> None:
    answer = parse_numeric(text)
    assert answer.comparable
    assert answer.value == pytest.approx(value)
    assert answer.unit == unit


@pytest.mark.parametrize(
    "text,reason",
    [
        ("", "empty"),
        ("계산할 수 없습니다.", "refusal"),
        ("I cannot answer that", "refusal"),
        ("아무 숫자도 없습니다", "no_number"),
    ],
)
def test_parse_numeric_rejects(text: str, reason: str) -> None:
    answer = parse_numeric(text)
    assert not answer.comparable
    assert answer.error == reason


def test_percentage_is_not_compared_with_won() -> None:
    won = parse_numeric("₩50,000")
    pct = parse_numeric("50,000%")
    assert won.comparable and pct.comparable
    assert not numeric_answers_close(won, pct)


def test_values_close_uses_relative_band() -> None:
    assert values_close(100.0, 100.4, rel_tolerance=0.005)
    assert not values_close(100.0, 100.6, rel_tolerance=0.005)
    assert values_close(0.0, 0.0)


def test_format_value() -> None:
    assert format_value(141220, "KRW") == "₩141,220"
    assert format_value(9.381, "%") == "9.381%"
    assert format_value(9.380, "%") == "9.38%"
    assert format_value(48400, "") == "48,400"
