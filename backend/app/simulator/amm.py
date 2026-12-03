"""Constant-product AMM maths (x * y = k) with integer token units.

Conventions (identical in ``contracts/src/TestAMM.sol``; checked by the
EVM parity run in ``app.evaluation.evm_report``):

* **Units** - every amount and reserve is a non-negative Python ``int`` in
  token *base units*. Both mock tokens use 18 decimals, so ``1 token ==
  10**18`` base units. No floats are used for token amounts.
* **Fee** - ``fee_bps`` in basis points of the *input* amount
  (30 == 0.30 %). The fee stays in the pool: the full ``amount_in`` is
  added to the input reserve.
* **Formula** - with ``g = 10_000 - fee_bps``::

      amount_out = floor(amount_in * g * reserve_out
                         / (reserve_in * 10_000 + amount_in * g))

  which is the usual ``dy = (gamma * dx * y) / (x + gamma * dx)`` with
  ``gamma = g / 10_000`` evaluated in integers.
* **Rounding** - floor (integer division), i.e. always in the pool's
  favour, so ``reserve_in * reserve_out`` never decreases after a swap.
"""
from __future__ import annotations

from dataclasses import dataclass

BPS_DENOMINATOR = 10_000
TOKEN_DECIMALS = 18
ONE_TOKEN = 10**TOKEN_DECIMALS
MAX_FEE_BPS = 1_000  # 10 %; same bound as TestAMM.sol


class AMMError(ValueError):
    """Invalid AMM input (bad amount, unknown token, empty reserves)."""


def _check_fee(fee_bps: int) -> None:
    if not isinstance(fee_bps, int) or isinstance(fee_bps, bool) or not 0 <= fee_bps <= MAX_FEE_BPS:
        raise AMMError(f"fee_bps must be an integer in [0, {MAX_FEE_BPS}]")


def get_amount_out(amount_in: int, reserve_in: int, reserve_out: int, fee_bps: int) -> int:
    """Output for an exact input, floor-rounded. See module docstring."""
    for name, value in (("amount_in", amount_in), ("reserve_in", reserve_in), ("reserve_out", reserve_out)):
        if not isinstance(value, int) or isinstance(value, bool):
            raise AMMError(f"{name} must be an integer number of base units")
    _check_fee(fee_bps)
    if amount_in <= 0:
        raise AMMError("amount_in must be positive")
    if reserve_in <= 0 or reserve_out <= 0:
        raise AMMError("reserves must be positive")
    amount_in_after_fee = amount_in * (BPS_DENOMINATOR - fee_bps)
    return (amount_in_after_fee * reserve_out) // (reserve_in * BPS_DENOMINATOR + amount_in_after_fee)


def spot_value(amount: int, reserve_from: int, reserve_to: int) -> int:
    """Value ``amount`` of one token in the other at the fee-free spot price (floor)."""
    if reserve_from <= 0 or reserve_to <= 0:
        raise AMMError("reserves must be positive")
    return (amount * reserve_to) // reserve_from


def price_impact_bps(amount_in: int, reserve_in: int, reserve_out: int, fee_bps: int) -> int:
    """Off-chain *estimate* of execution shortfall versus the fee-free spot price.

    ``floor((ideal - actual) * 10_000 / ideal)`` where ``ideal`` is the
    spot-price value of ``amount_in``. Includes the pool fee. Display
    only: the spot price of the same pool is manipulable and must not be
    used as an on-chain reference.
    """
    actual = get_amount_out(amount_in, reserve_in, reserve_out, fee_bps)
    ideal = spot_value(amount_in, reserve_in, reserve_out)
    if ideal <= 0:
        return 0
    return max(0, ((ideal - actual) * BPS_DENOMINATOR) // ideal)


def min_out_for_tolerance(quoted_out: int, tolerance_bps: int) -> int:
    """``floor(quoted_out * (10_000 - tolerance_bps) / 10_000)``."""
    if not 0 <= tolerance_bps <= BPS_DENOMINATOR:
        raise AMMError("tolerance_bps must be in [0, 10_000]")
    return (quoted_out * (BPS_DENOMINATOR - tolerance_bps)) // BPS_DENOMINATOR


@dataclass(frozen=True)
class SwapResult:
    executed: bool
    amount_in: int
    amount_out: int  # what the pool would pay / paid
    revert_reason: str | None
    reserve_in_before: int
    reserve_out_before: int
    reserve_in_after: int
    reserve_out_after: int


class ConstantProductPool:
    """Mutable two-token pool. ``swap`` is atomic: a failed swap changes nothing."""

    def __init__(self, token0: str, token1: str, reserve0: int, reserve1: int, fee_bps: int):
        if token0 == token1:
            raise AMMError("token0 and token1 must differ")
        if reserve0 <= 0 or reserve1 <= 0:
            raise AMMError("reserves must be positive")
        _check_fee(fee_bps)
        self.token0, self.token1 = token0, token1
        self.reserve0, self.reserve1 = reserve0, reserve1
        self.fee_bps = fee_bps

    def copy(self) -> "ConstantProductPool":
        return ConstantProductPool(self.token0, self.token1, self.reserve0, self.reserve1, self.fee_bps)

    def other_token(self, token: str) -> str:
        if token == self.token0:
            return self.token1
        if token == self.token1:
            return self.token0
        raise AMMError(f"token {token!r} is not in this pool")

    def reserves_for(self, token_in: str) -> tuple[int, int]:
        """(reserve_in, reserve_out) for a swap selling ``token_in``."""
        if token_in == self.token0:
            return self.reserve0, self.reserve1
        if token_in == self.token1:
            return self.reserve1, self.reserve0
        raise AMMError(f"token {token_in!r} is not in this pool")

    @property
    def k(self) -> int:
        return self.reserve0 * self.reserve1

    def quote(self, token_in: str, amount_in: int) -> int:
        reserve_in, reserve_out = self.reserves_for(token_in)
        return get_amount_out(amount_in, reserve_in, reserve_out, self.fee_bps)

    def swap(self, token_in: str, amount_in: int, min_amount_out: int = 0) -> SwapResult:
        reserve_in, reserve_out = self.reserves_for(token_in)
        amount_out = get_amount_out(amount_in, reserve_in, reserve_out, self.fee_bps)
        if amount_out <= 0:
            return SwapResult(False, amount_in, 0, "ZERO_OUTPUT", reserve_in, reserve_out, reserve_in, reserve_out)
        if amount_out < min_amount_out:
            return SwapResult(False, amount_in, amount_out, "INSUFFICIENT_OUTPUT",
                              reserve_in, reserve_out, reserve_in, reserve_out)
        new_in, new_out = reserve_in + amount_in, reserve_out - amount_out
        if token_in == self.token0:
            self.reserve0, self.reserve1 = new_in, new_out
        else:
            self.reserve1, self.reserve0 = new_in, new_out
        return SwapResult(True, amount_in, amount_out, None, reserve_in, reserve_out, new_in, new_out)


def format_units(amount: int, places: int = 4) -> str:
    """Human-readable token amount for explanations (display only, exact integer maths)."""
    sign = "-" if amount < 0 else ""
    whole, rest = divmod(abs(amount), ONE_TOKEN)
    return f"{sign}{whole:,}.{rest * 10**places // ONE_TOKEN:0{places}d}"
