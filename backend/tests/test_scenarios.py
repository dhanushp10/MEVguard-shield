"""Scenario generator, schema and executor tests."""
import pytest
from pydantic import ValidationError

from app.schemas.core import PoolState, TransactionRecord
from app.schemas.scenario import FAMILIES
from app.simulator.amm import min_out_for_tolerance
from app.simulator.executor import execute_mode, pool_from_state, run_sequence
from app.simulator.scenarios import generate_dataset, generate_scenario

DATA = generate_dataset(seed=11, per_family=6, split="unit")
BY_FAMILY = {f: [s for s in DATA if s.family == f] for f in FAMILIES}


def test_generation_is_deterministic():
    for family in FAMILIES:
        a, b = generate_scenario(family, 5, 3), generate_scenario(family, 5, 3)
        assert a.model_dump_json() == b.model_dump_json()
    assert generate_scenario("normal_swap", 5, 3).model_dump_json() != generate_scenario("normal_swap", 6, 3).model_dump_json()


def test_unknown_family_and_override_rejected():
    with pytest.raises(ValueError):
        generate_scenario("flash_loan", 1)
    with pytest.raises(ValueError):
        generate_scenario("normal_swap", 1, overrides={"label": True})


def test_labels_follow_operational_definition():
    for s in DATA:
        gt = s.ground_truth
        if s.family in ("profitable_sandwich", "protected_victim", "multi_wallet_linked", "multi_wallet_unlinked"):
            assert gt.is_sandwich_attack and gt.attacker_true_net_profit_unprotected > 0
            assert gt.victim_out_unprotected < gt.victim_out_no_attack
        if s.family == "unprofitable_attack_like":
            assert gt.attacker_controlled_legs and not gt.is_sandwich_attack
            assert gt.attacker_true_net_profit_unprotected <= 0
        if s.family in ("normal_swap", "high_fee_normal", "coincidental_trades"):
            assert not gt.is_sandwich_attack and gt.front_tx_id is None
            assert gt.victim_out_unprotected == gt.victim_out_no_attack


def test_ground_truth_profit_is_recomputable_from_the_sequence():
    s = BY_FAMILY["profitable_sandwich"][0]
    gt = s.ground_truth
    run = run_sequence(s.pool, s.sequence)
    front, back = run.results[gt.front_tx_id], run.results[gt.back_tx_id]
    assert back.amount_in == front.amount_out                       # exact round trip
    assert back.amount_out - front.amount_in - 2 * gt.attacker_true_gas_cost_per_tx == gt.attacker_true_net_profit_unprotected


def test_sandwich_structure_buy_victim_sell():
    for s in BY_FAMILY["profitable_sandwich"]:
        ids = [t.tx_id for t in s.sequence]
        gt = s.ground_truth
        f, v, b = (ids.index(x) for x in (gt.front_tx_id, gt.victim_tx_id, gt.back_tx_id))
        assert f + 1 == v and v + 1 == b
        txs = {t.tx_id: t for t in s.sequence}
        assert txs[gt.front_tx_id].token_in == txs[gt.victim_tx_id].token_in == txs[gt.back_tx_id].token_out
        assert txs[gt.front_tx_id].sender == txs[gt.back_tx_id].sender != txs[gt.victim_tx_id].sender


def test_multi_wallet_linkage_disclosure():
    for s in BY_FAMILY["multi_wallet_linked"]:
        assert len(s.ground_truth.attacker_wallets) == 2 and len(s.observation.known_wallet_links) == 1
    for s in BY_FAMILY["multi_wallet_unlinked"]:
        assert len(s.ground_truth.true_wallet_links) == 1 and s.observation.known_wallet_links == []


def test_high_fee_family_has_high_fee_and_no_attacker():
    for s in BY_FAMILY["high_fee_normal"]:
        victim = s.observation.victim()
        assert victim.priority_fee >= 100 and not s.ground_truth.attacker_wallets


def test_observation_never_contains_post_execution_or_label_fields():
    for s in DATA:
        for tx in s.observation.transactions:
            assert tx.actual_amount_out is None and tx.reserve_in_after is None and tx.status == "pending"
        assert "ground_truth" not in s.observation.model_dump()


def test_incomplete_family_removes_information():
    variants = {s.ground_truth.variant for s in BY_FAMILY["incomplete_observation"]}
    assert len(variants) == 6
    for s in BY_FAMILY["incomplete_observation"]:
        gt = s.ground_truth
        assert gt.dropped_tx_ids or gt.nulled_fields
        if gt.dropped_tx_ids:
            assert s.observation.visibility == "partial"
            assert len(s.observation.transactions) == len(s.sequence) - 1


def test_protected_victim_reverts_under_own_tolerance_and_state_matches_no_victim():
    for s in BY_FAMILY["protected_victim"]:
        quote = pool_from_state(s.pool).quote(s.sequence[0].token_in, 1)  # sanity: pool usable
        assert quote >= 0
        victim = next(t for t in s.sequence if t.tx_id == s.ground_truth.victim_tx_id)
        q = pool_from_state(s.pool).quote(victim.token_in, victim.amount_in)
        out = execute_mode(s, "fixed", min_amount_out=min_out_for_tolerance(q, s.user_tolerance_bps),
                           deadline_timestamp=s.block_timestamp + 300)
        assert out.victim_status == "reverted" and out.revert_reason == "INSUFFICIENT_OUTPUT"
        assert out.victim_actual_out == 0 and out.victim_loss == 0
        assert out.attacker_net_profit < 0                       # round trip without a victim only pays fees and gas
        no_victim = run_sequence(s.pool, s.sequence, skip_tx_ids={victim.tx_id})
        assert (out.final_reserve0, out.final_reserve1) == (no_victim.pool.reserve0, no_victim.pool.reserve1)


def test_baseline_mode_ignores_protection_and_reports_loss():
    s = BY_FAMILY["profitable_sandwich"][1]
    out = execute_mode(s, "baseline", min_amount_out=10**40, deadline_timestamp=0)
    assert out.victim_status == "success" and not out.via_guard and out.min_amount_out == 0
    assert out.victim_loss == s.ground_truth.victim_out_no_attack - s.ground_truth.victim_out_unprotected > 0
    assert out.attacker_net_profit == s.ground_truth.attacker_true_net_profit_unprotected


def test_expired_deadline_reverts_in_guarded_modes():
    s = BY_FAMILY["normal_swap"][0]
    out = execute_mode(s, "fixed", min_amount_out=1, deadline_timestamp=s.block_timestamp - 1)
    assert out.victim_status == "reverted" and out.revert_reason == "DEADLINE_EXPIRED"
    assert execute_mode(s, "fixed", min_amount_out=1, deadline_timestamp=s.block_timestamp).victim_status == "success"


def test_paired_modes_share_identical_initial_conditions():
    s = BY_FAMILY["profitable_sandwich"][2]
    a = execute_mode(s, "baseline")
    b = execute_mode(s, "fixed", min_amount_out=1, deadline_timestamp=s.block_timestamp + 1)
    assert a.victim_quote_at_submission == b.victim_quote_at_submission
    assert a.victim_actual_out == b.victim_actual_out            # a permissive guard changes nothing


def test_token_amounts_serialise_as_strings_and_reject_floats():
    tx = TransactionRecord(tx_id="t", amount_in="1000000000000000000000000")
    assert tx.amount_in == 10**24 and '"amount_in":"1000000000000000000000000"' in tx.model_dump_json()
    for bad in (1.5, "1e18", "-3", True, -1):
        with pytest.raises(ValidationError):
            TransactionRecord(tx_id="t", amount_in=bad)
    with pytest.raises(ValidationError):
        PoolState(pool_id="p", token0="A", token1="B", fee_bps=5000)
    with pytest.raises(ValidationError):
        TransactionRecord(tx_id="t", made_up_field=1)
