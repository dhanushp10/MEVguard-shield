"""Execute a scenario's true transaction sequence on the Python AMM.

All outcomes (victim output, loss, attacker profit) are derived here from
the AMM; nothing is taken from a client or from the agents.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..schemas.core import PoolState, TransactionRecord
from ..schemas.scenario import GroundTruth, ModeOutcome, Scenario
from .amm import BPS_DENOMINATOR, ConstantProductPool, SwapResult, spot_value


def pool_from_state(state: PoolState) -> ConstantProductPool:
    if not state.is_complete:
        raise ValueError("pool state is incomplete; cannot simulate")
    return ConstantProductPool(state.token0, state.token1, state.reserve0, state.reserve1, state.fee_bps)


@dataclass
class SequenceRun:
    pool: ConstantProductPool
    results: dict[str, SwapResult]


def run_sequence(
    initial: PoolState,
    sequence: list[TransactionRecord],
    *,
    min_out_overrides: dict[str, int] | None = None,
    skip_tx_ids: frozenset[str] | set[str] = frozenset(),
) -> SequenceRun:
    """Apply swaps in list order. Each swap honours its ``min_amount_out`` (atomic revert)."""
    pool = pool_from_state(initial)
    overrides = min_out_overrides or {}
    results: dict[str, SwapResult] = {}
    for tx in sequence:
        if tx.tx_id in skip_tx_ids:
            continue
        if tx.token_in is None or tx.amount_in is None:
            raise ValueError(f"transaction {tx.tx_id} lacks token_in/amount_in; cannot execute")
        min_out = overrides.get(tx.tx_id, tx.min_amount_out or 0)
        results[tx.tx_id] = pool.swap(tx.token_in, tx.amount_in, min_out)
    return SequenceRun(pool, results)


def attacker_pnl(
    initial: PoolState, truth_front: TransactionRecord, truth_back: TransactionRecord,
    run: SequenceRun, gas_cost_per_tx: int,
) -> int:
    """True attacker PnL in the numeraire (front leg's token_in), after pool fees and gas.

    Unsold or over-sold inventory of the other token is valued at the
    initial fee-free spot price.
    """
    front, back = run.results[truth_front.tx_id], run.results[truth_back.tx_id]
    pool = pool_from_state(initial)
    r_num, r_other = pool.reserves_for(truth_front.token_in)
    spent = front.amount_in if front.executed else 0
    bought = front.amount_out if front.executed else 0
    sold = back.amount_in if back.executed else 0
    received = back.amount_out if back.executed else 0
    residual_other = bought - sold
    residual_value = spot_value(abs(residual_other), r_other, r_num)
    residual_value = residual_value if residual_other >= 0 else -residual_value
    gas = gas_cost_per_tx * 2
    return received - spent + residual_value - gas


def execute_mode(
    scenario: Scenario,
    mode: str,
    *,
    min_amount_out: int = 0,
    deadline_timestamp: int | None = None,
    applied_tolerance_bps: int | None = None,
) -> ModeOutcome:
    """Run one protection mode. ``baseline`` ignores min-out/deadline (direct AMM swap)."""
    truth: GroundTruth = scenario.ground_truth
    victim = next(tx for tx in scenario.sequence if tx.tx_id == truth.victim_tx_id)
    via_guard = mode != "baseline"
    if not via_guard:
        min_amount_out, deadline_timestamp = 0, None

    quote_now = pool_from_state(scenario.pool).quote(victim.token_in, victim.amount_in)
    expired = via_guard and deadline_timestamp is not None and scenario.block_timestamp > deadline_timestamp
    if expired:
        # The guard reverts before touching the pool; other transactions still execute.
        run = run_sequence(scenario.pool, scenario.sequence, skip_tx_ids={victim.tx_id})
        status, reason, actual = "reverted", "DEADLINE_EXPIRED", 0
    else:
        run = run_sequence(scenario.pool, scenario.sequence, min_out_overrides={victim.tx_id: min_amount_out})
        res = run.results[victim.tx_id]
        status = "success" if res.executed else "reverted"
        reason = res.revert_reason
        actual = res.amount_out if res.executed else 0

    loss = truth.victim_out_no_attack - actual if status == "success" else 0
    loss_bps = (loss * BPS_DENOMINATOR) // truth.victim_out_no_attack if truth.victim_out_no_attack else 0
    pnl = None
    if truth.front_tx_id and truth.back_tx_id:
        front = next(tx for tx in scenario.sequence if tx.tx_id == truth.front_tx_id)
        back = next(tx for tx in scenario.sequence if tx.tx_id == truth.back_tx_id)
        pnl = attacker_pnl(scenario.pool, front, back, run, truth.attacker_true_gas_cost_per_tx)
    return ModeOutcome(
        mode=mode, via_guard=via_guard, min_amount_out=min_amount_out, deadline_timestamp=deadline_timestamp,
        applied_tolerance_bps=applied_tolerance_bps, victim_status=status, revert_reason=reason,
        victim_amount_in=victim.amount_in, victim_quote_at_submission=quote_now, victim_actual_out=actual,
        victim_out_no_attack=truth.victim_out_no_attack, victim_loss=loss, victim_loss_bps=loss_bps,
        attacker_net_profit=pnl, final_reserve0=run.pool.reserve0, final_reserve1=run.pool.reserve1,
    )
