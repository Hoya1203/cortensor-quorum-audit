from __future__ import annotations

import pytest

from quorum.core import finance


def test_loan_monthly_payment_matches_known_schedule() -> None:
    payment = finance.loan_monthly_payment(3_000_000, 12, 24)
    assert payment == pytest.approx(141_220, abs=5)
    assert payment * 24 > 3_000_000


def test_zero_interest_loan_is_linear() -> None:
    assert finance.loan_monthly_payment(1_200_000, 0, 24) == pytest.approx(50_000)


def test_monthly_to_effective_annual() -> None:
    # 0.75% monthly compounds to ~9.38% a year
    assert finance.monthly_rate_to_effective_annual(0.75) == pytest.approx(9.381, abs=0.01)


def test_flat_loan_effective_annual_solves_irr() -> None:
    rate = finance.flat_loan_effective_annual(1_200_000, 40_000, 36)
    assert 10 < rate < 20
    # Round-tripping the solved rate through the annuity formula must repay the principal.
    monthly = rate / 100
    monthly = (1 + monthly) ** (1 / 12) - 1
    pv = 40_000 * (1 - (1 + monthly) ** -36) / monthly
    assert pv == pytest.approx(1_200_000, rel=1e-3)


def test_compounded_return_is_not_additive() -> None:
    assert finance.compounded_return([20, -20]) == pytest.approx(-4.0)
    assert finance.compounded_return([10, 10]) == pytest.approx(21.0)


def test_fee_and_sum() -> None:
    assert finance.net_after_fee(250_000, 3.5) == pytest.approx(241_250)
    assert finance.fee_amount(250_000, 3.5) == pytest.approx(8_750)
    assert finance.sum_amounts([12_900, 4_500, 31_000]) == 48_400


def test_simple_interest_uses_360_day_year() -> None:
    assert finance.simple_interest(1_000_000, 12, 30) == pytest.approx(10_000)


def test_unknown_verifier_raises() -> None:
    with pytest.raises(KeyError):
        finance.compute("nope", {})


def test_flat_loan_rejects_impossible_schedule() -> None:
    with pytest.raises(ValueError):
        finance.flat_loan_effective_annual(1_000_000, 10_000, 36)
