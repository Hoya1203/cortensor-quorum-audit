"""Deterministic finance calculators used as the independent verifier.

The point of the product is that a language model is never the last word on a
number.  These functions are the "recompute it from the parameters" path: no
model touches them, they are cheap, and they answer the same question the miners
were asked.
"""

from __future__ import annotations

from math import isclose
from typing import Any, Callable


def loan_monthly_payment(principal: float, annual_rate_pct: float, months: int) -> float:
    """Equal-payment (원리금균등) monthly instalment."""
    if months <= 0:
        raise ValueError("months must be positive")
    monthly_rate = annual_rate_pct / 100.0 / 12.0
    if isclose(monthly_rate, 0.0, abs_tol=1e-12):
        return principal / months
    factor = (1 + monthly_rate) ** months
    return principal * monthly_rate * factor / (factor - 1)


def loan_total_interest(principal: float, annual_rate_pct: float, months: int) -> float:
    return loan_monthly_payment(principal, annual_rate_pct, months) * months - principal


def monthly_rate_to_effective_annual(monthly_rate_pct: float) -> float:
    """Nominal monthly rate (%) to effective annual rate (%)."""
    return ((1 + monthly_rate_pct / 100.0) ** 12 - 1) * 100.0


def flat_loan_effective_annual(
    principal: float, monthly_payment: float, months: int
) -> float:
    """Effective annual rate implied by a flat repayment schedule.

    Solves for the monthly rate ``r`` with ``principal = payment * annuity(r, months)``
    by bisection, then annualizes it.  Deterministic, no numpy.
    """
    if principal <= 0 or monthly_payment <= 0 or months <= 0:
        raise ValueError("principal, monthly_payment, months must be positive")
    if monthly_payment * months <= principal:
        raise ValueError("schedule never repays principal; rate undefined")

    def annuity(rate: float, n: int) -> float:
        if abs(rate) < 1e-12:
            return float(n)
        return (1 - (1 + rate) ** (-n)) / rate

    low, high = 0.0, 1.0  # 0% .. 100% monthly
    for _ in range(200):
        mid = (low + high) / 2
        pv = monthly_payment * annuity(mid, months)
        if pv > principal:
            low = mid
        else:
            high = mid
    monthly_rate = (low + high) / 2
    return ((1 + monthly_rate) ** 12 - 1) * 100.0


def compounded_return(return_pcts: list[float]) -> float:
    """Cumulative return (%) of a sequence of period returns (%)."""
    factor = 1.0
    for pct in return_pcts:
        factor *= 1 + pct / 100.0
    return (factor - 1) * 100.0


def net_after_fee(amount: float, fee_pct: float) -> float:
    return amount * (1 - fee_pct / 100.0)


def fee_amount(amount: float, fee_pct: float) -> float:
    return amount * fee_pct / 100.0


def sum_amounts(amounts: list[float]) -> float:
    return float(sum(amounts))


def simple_interest(principal: float, annual_rate_pct: float, days: int) -> float:
    """일수 단리 (360-day convention, common for Korean card/loan products)."""
    return principal * annual_rate_pct / 100.0 * days / 360.0


VERIFIERS: dict[str, Callable[..., float]] = {
    "loan_monthly_payment": loan_monthly_payment,
    "loan_total_interest": loan_total_interest,
    "monthly_rate_to_effective_annual": monthly_rate_to_effective_annual,
    "flat_loan_effective_annual": flat_loan_effective_annual,
    "compounded_return": compounded_return,
    "net_after_fee": net_after_fee,
    "fee_amount": fee_amount,
    "sum_amounts": sum_amounts,
    "simple_interest": simple_interest,
}


def compute(verifier: str, args: dict[str, Any]) -> float:
    """Run a named verifier with keyword arguments from the brief."""
    try:
        fn = VERIFIERS[verifier]
    except KeyError as exc:
        raise KeyError(f"unknown verifier: {verifier!r}") from exc
    return float(fn(**args))


__all__ = ["VERIFIERS", "compute", "loan_monthly_payment", "flat_loan_effective_annual"]
