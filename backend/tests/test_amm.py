"""AMM formula, fee, rounding, reserve-update and unit tests."""
import random
from fractions import Fraction

import pytest

from app.simulator.amm import (AMMError, ONE_TOKEN, ConstantProductPool, get_amount_out, min_out_for_tolerance,
                               price_impact_bps, spot_value)


def reference_out(amount_in, reserve_in, reserve_out, fee_bps):
    """Independent rational-arithmetic implementation of dy = g*dx*y / (x + g*dx)."""
    gamma = Fraction(10_000 - fee_bps, 10_000)
    exact = gamma * amount_in * reserve_out / (reserve_in + gamma * amount_in)
    return exact.numerator // exact.denominator


def test_known_value_matches_uniswap_v2_example():
    # 100 in, 1000/1000 reserves, 0.30 % fee: 99_700_000 / 1_099_700 = 90.66 -> 90
    assert get_amount_out(100, 1000, 1000, 30) == 90


def test_zero_fee_is_pure_constant_product():
    assert get_amount_out(1000, 10_000, 10_000, 0) == 909  # 10000*1000/11000 = 909.09


def test_matches_independent_reference_on_random_inputs():
    rng = random.Random(1234)
    for _ in range(2000):
        r_in = rng.randint(1, 10**7) * ONE_TOKEN + rng.randint(0, 10**9)
        r_out = rng.randint(1, 10**7) * ONE_TOKEN + rng.randint(0, 10**9)
        amt = rng.randint(1, 10**6 * ONE_TOKEN)
        fee = rng.choice([0, 1, 5, 30, 100, 1000])
        assert get_amount_out(amt, r_in, r_out, fee) == reference_out(amt, r_in, r_out, fee)


def test_output_is_floor_rounded_and_never_drains_pool():
    out = get_amount_out(10**30, 10**18, 10**18, 30)
    assert 0 < out < 10**18


def test_higher_fee_gives_lower_output():
    outs = [get_amount_out(10 * ONE_TOKEN, 1000 * ONE_TOKEN, 1000 * ONE_TOKEN, f) for f in (0, 5, 30, 100)]
    assert outs == sorted(outs, reverse=True) and len(set(outs)) == 4


@pytest.mark.parametrize("args", [(0, 10, 10, 30), (-1, 10, 10, 30), (1, 0, 10, 30), (1, 10, 0, 30),
                                  (1, 10, 10, -1), (1, 10, 10, 1001), (1.5, 10, 10, 30), (True, 10, 10, 30)])
def test_invalid_inputs_rejected(args):
    with pytest.raises(AMMError):
        get_amount_out(*args)


def test_swap_updates_reserves_and_keeps_fee_in_pool():
    pool = ConstantProductPool("TKA", "TKB", 1000 * ONE_TOKEN, 2000 * ONE_TOKEN, 30)
    k_before = pool.k
    res = pool.swap("TKA", 10 * ONE_TOKEN)
    assert res.executed
    assert pool.reserve0 == 1010 * ONE_TOKEN            # full input, fee included
    assert pool.reserve1 == 2000 * ONE_TOKEN - res.amount_out
    assert pool.k > k_before                              # fee accrues to the pool


def test_k_never_decreases_over_random_swaps():
    rng = random.Random(99)
    pool = ConstantProductPool("TKA", "TKB", 5000 * ONE_TOKEN, 123_456 * ONE_TOKEN, 30)
    for _ in range(500):
        k = pool.k
        pool.swap(rng.choice(["TKA", "TKB"]), rng.randint(1, 50 * ONE_TOKEN))
        assert pool.k >= k


def test_swap_in_reverse_direction_uses_correct_reserves():
    pool = ConstantProductPool("TKA", "TKB", 1000, 4000, 0)
    assert pool.quote("TKB", 400) == 400 * 1000 // 4400
    res = pool.swap("TKB", 400)
    assert (pool.reserve1, pool.reserve0) == (4400, 1000 - res.amount_out)


def test_min_out_failure_is_atomic():
    pool = ConstantProductPool("TKA", "TKB", 1000 * ONE_TOKEN, 1000 * ONE_TOKEN, 30)
    quote = pool.quote("TKA", ONE_TOKEN)
    res = pool.swap("TKA", ONE_TOKEN, min_amount_out=quote + 1)
    assert not res.executed and res.revert_reason == "INSUFFICIENT_OUTPUT"
    assert (pool.reserve0, pool.reserve1) == (1000 * ONE_TOKEN, 1000 * ONE_TOKEN)
    assert pool.swap("TKA", ONE_TOKEN, min_amount_out=quote).executed  # exactly at threshold passes


def test_round_trip_loses_to_fees():
    pool = ConstantProductPool("TKA", "TKB", 10**6 * ONE_TOKEN, 10**6 * ONE_TOKEN, 30)
    bought = pool.swap("TKA", 1000 * ONE_TOKEN).amount_out
    back = pool.swap("TKB", bought).amount_out
    assert back < 1000 * ONE_TOKEN


def test_unknown_token_and_bad_pool_rejected():
    pool = ConstantProductPool("TKA", "TKB", 10, 10, 30)
    with pytest.raises(AMMError):
        pool.quote("XYZ", 1)
    with pytest.raises(AMMError):
        ConstantProductPool("TKA", "TKA", 10, 10, 30)
    with pytest.raises(AMMError):
        ConstantProductPool("TKA", "TKB", 0, 10, 30)


def test_18_decimal_unit_convention():
    assert ONE_TOKEN == 10**18
    # 1 token into a deep 1:1 pool returns slightly under 1 token minus the 0.30 % fee
    out = get_amount_out(ONE_TOKEN, 10**6 * ONE_TOKEN, 10**6 * ONE_TOKEN, 30)
    assert 0.9969 * ONE_TOKEN < out < 0.9970 * ONE_TOKEN


def test_price_impact_and_tolerance_helpers():
    assert spot_value(100, 1000, 2000) == 200
    assert price_impact_bps(10**12, 10**24, 10**24, 0) == 0   # tiny trade, no fee
    assert price_impact_bps(10**12, 10**24, 10**24, 30) == 30  # fee only
    assert price_impact_bps(10**8, 10**9, 10**9, 30) > 900     # 10 % of the pool moves price a lot
    assert min_out_for_tolerance(1_000_000, 50) == 995_000
    assert min_out_for_tolerance(999, 1) == 998                  # floor
    with pytest.raises(AMMError):
        min_out_for_tolerance(1, 10_001)
