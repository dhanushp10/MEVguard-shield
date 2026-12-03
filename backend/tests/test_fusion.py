"""Risk/Decision fusion: rule table, uncertainty, recommendation, ablation, determinism."""
import json

import pytest

from app.agents.pipeline import analyze
from app.agents.risk import ALL_AGENTS, load_config
from app.schemas.core import PoolState
from app.simulator.amm import ONE_TOKEN, get_amount_out
from app.simulator.scenarios import generate_dataset

from .helpers import ATTACKER, ATTACKER2, FEE, OTHER, POOL_ID, R0, R1, VICTIM, context, lone_victim, sandwich, tx

CFG = load_config()


def test_config_is_valid_and_documented():
    assert CFG.weights == {"timing": 0.30, "graph": 0.25, "economic": 0.45}
    assert 0 < CFG.medium_threshold <= CFG.high_threshold <= 1 and CFG.rule_version and CFG.model_version


def test_clear_sandwich_is_high_and_score_is_the_documented_weighted_sum():
    a = analyze(sandwich(), CFG)
    expected = 0.30 * a.timing_evidence.temporal_score + 0.25 * a.graph_evidence.graph_score + 0.45 * a.economic_evidence.economic_score
    assert a.risk_score == pytest.approx(expected, abs=1e-6)
    assert a.risk_category == "High" and a.candidate_sandwich is True and a.rules_fired == ["R6_THRESHOLDS"]
    assert a.score_is_probability is False and "probability" in a.disclaimer
    assert a.confidence_label == "high" and a.missing_data == []


def test_explanation_quotes_actual_evidence_values():
    a = analyze(sandwich(), CFG)
    text = " ".join(a.explanation)
    assert "front" in text and "back" in text and "same sender" in text
    assert f"{a.economic_evidence.victim_loss_bps} bps" in text
    assert f"{a.risk_score:.3f}" in text


def test_normal_swap_is_low():
    a = analyze(lone_victim(), CFG)
    assert a.risk_category == "Low" and a.candidate_sandwich is False and a.risk_score == 0.0
    assert a.rules_fired == ["R3_NO_PATTERN"]


def test_high_gas_alone_is_never_flagged():
    for fee in (1, 500, 10**9):
        ctx = context([tx("victim", VICTIM, "TKA", 10_000, 0, fee=fee)])
        a = analyze(ctx, CFG)
        assert a.risk_category == "Low" and a.candidate_sandwich is False and a.risk_score == 0.0
    busy = context([tx("whale", OTHER, "TKA", 30_000, 0, fee=10**6), tx("victim", VICTIM, "TKA", 10_000, 1, fee=10**6)])
    a = analyze(busy, CFG)
    assert a.risk_category == "Low" and a.candidate_sandwich is False


def test_unprofitable_pattern_is_not_a_candidate():
    a = analyze(sandwich(victim_tokens=5), CFG)
    assert a.rules_fired == ["R5_UNPROFITABLE"] and a.risk_category == "Low" and a.candidate_sandwich is False


def test_unlinked_wallets_with_sandwich_economics_are_uncertain_not_accused():
    a = analyze(sandwich(back_sender=ATTACKER2), CFG)
    assert a.rules_fired == ["R4_UNLINKED_LEGS"] and a.risk_category == "Uncertain" and a.candidate_sandwich is None
    assert a.confidence_label == "low" and any("disagree" in line for line in a.explanation)


def test_supplied_link_restores_detection():
    a = analyze(sandwich(back_sender=ATTACKER2, links=[(ATTACKER, ATTACKER2)]), CFG)
    assert a.risk_category == "High" and a.candidate_sandwich is True


def test_unrelated_coincidental_trades_are_low():
    ctx = context([tx("buy", OTHER, "TKA", 20_000, 0), tx("victim", VICTIM, "TKA", 10_000, 1),
                   tx("sell", ATTACKER2, "TKB", 3_000, 2)])
    a = analyze(ctx, CFG)
    assert a.rules_fired == ["R4_UNLINKED_LEGS"] and a.risk_category == "Low" and a.candidate_sandwich is False


@pytest.mark.parametrize("field,update", [
    ("front.amount_in", {"amount_in": None}),
    ("front.sender", {"sender": None}),
    ("front.token_in", {"token_in": None, "token_out": None, "direction": None}),
])
def test_missing_leg_fields_give_uncertain(field, update):
    ctx = sandwich()
    ctx.transactions[0] = ctx.transactions[0].model_copy(update=update)
    a = analyze(ctx, CFG)
    assert a.risk_category == "Uncertain" and a.candidate_sandwich is None and a.rules_fired == ["R1_CRITICAL_MISSING"]
    assert field in a.missing_data


def test_missing_ordering_and_missing_reserves_give_uncertain():
    ctx = sandwich()
    ctx.transactions[0] = ctx.transactions[0].model_copy(update={"sequence_index": None, "priority_fee": None})
    assert analyze(ctx, CFG).risk_category == "Uncertain"
    pool = PoolState(pool_id=POOL_ID, token0="TKA", token1="TKB")
    a = analyze(sandwich(pool=pool), CFG)
    assert a.risk_category == "Uncertain" and a.recommendation is None   # never invent a min-out


def test_partial_visibility_without_full_pattern_is_uncertain():
    ctx = context([tx("front", ATTACKER, "TKA", 20_000, 0), tx("victim", VICTIM, "TKA", 10_000, 1)], visibility="partial")
    a = analyze(ctx, CFG)
    assert a.rules_fired == ["R2_PARTIAL_VISIBILITY"] and a.risk_category == "Uncertain"
    same_but_complete = context([tx("front", ATTACKER, "TKA", 20_000, 0), tx("victim", VICTIM, "TKA", 10_000, 1)])
    assert analyze(same_but_complete, CFG).risk_category == "Low"
    alone = analyze(lone_victim(visibility="partial"), CFG)
    assert alone.risk_category == "Low" and alone.confidence_label == "moderate"
    assert any("visibility" in line for line in alone.explanation)


def test_unknown_gas_lowers_score_and_confidence_but_reports_it():
    known, unknown = analyze(sandwich(), CFG), analyze(sandwich(gas=None), CFG)
    assert unknown.risk_score < known.risk_score and "gas_cost_per_tx_estimate" in unknown.missing_data
    assert unknown.confidence_label == "moderate"


def test_recommendation_derives_from_quote_and_user_tolerance():
    quote = get_amount_out(10_000 * ONE_TOKEN, R0, R1, FEE)
    low = analyze(lone_victim(tolerance=100), CFG).recommendation
    assert (low.quoted_amount_out, low.applied_tolerance_bps) == (quote, 100)
    assert low.min_amount_out == quote * 9900 // 10000 and low.deadline_seconds == 300
    high = analyze(sandwich(tolerance=100, now_timestamp=1_000), CFG).recommendation
    assert high.applied_tolerance_bps == 10 and high.min_amount_out == quote * 9990 // 10000
    assert high.deadline_seconds == 60 and high.deadline_timestamp == 1_060
    assert high.min_amount_out > low.min_amount_out
    assert any("revert" in line for line in high.rationale)


def test_recommendation_never_looser_than_user_and_respects_floor():
    assert analyze(sandwich(tolerance=3), CFG).recommendation.applied_tolerance_bps == 3
    assert analyze(sandwich(tolerance=20), CFG).recommendation.applied_tolerance_bps == 5
    unc = analyze(sandwich(back_sender=ATTACKER2, tolerance=100), CFG).recommendation
    assert unc.applied_tolerance_bps == 50 and unc.deadline_seconds == 120


def test_same_input_and_rule_version_give_identical_output():
    a, b = analyze(sandwich(), CFG), analyze(sandwich(), CFG)
    assert a.model_dump_json() == b.model_dump_json()
    json.loads(a.model_dump_json())  # fully serialisable


def test_most_severe_candidate_is_selected():
    bought = get_amount_out(20_000 * ONE_TOKEN, R0, R1, FEE)
    ctx = context([tx("noise", OTHER, "TKA", 10, 0), tx("front", ATTACKER, "TKA", 20_000, 1), tx("victim", VICTIM, "TKA", 10_000, 2),
                   tx("back", ATTACKER, "TKB", bought, 3)])
    a = analyze(ctx, CFG)
    assert a.candidates_considered == 2 and (a.candidate.front_tx_id, a.candidate.back_tx_id) == ("front", "back")
    assert a.risk_category == "High"


# ------------------------------------------------------------------- ablation
@pytest.mark.parametrize("agent", ALL_AGENTS)
def test_single_agent_ablation_uses_only_that_agent(agent):
    cfg = CFG.with_ablation((agent,), use_rules=False)
    a = analyze(sandwich(), cfg)
    reports = {"timing": a.timing_evidence, "graph": a.graph_evidence, "economic": a.economic_evidence}
    assert a.enabled_agents == [agent] and a.weights == {agent: CFG.weights[agent]}
    assert all((r is not None) == (name == agent) for name, r in reports.items())
    own = {"timing": "temporal_score", "graph": "graph_score", "economic": "economic_score"}[agent]
    assert a.risk_score == pytest.approx(getattr(reports[agent], own))


def test_ablation_without_rules_never_abstains_and_can_differ_from_full_system():
    ctx = sandwich(back_sender=ATTACKER2)
    full, no_rules = analyze(ctx, CFG), analyze(ctx, CFG.with_ablation(ALL_AGENTS, use_rules=False))
    assert full.risk_category == "Uncertain" and no_rules.risk_category in ("High", "Medium", "Low")
    assert full.risk_score == no_rules.risk_score


def test_invalid_ablation_rejected():
    with pytest.raises(ValueError):
        CFG.with_ablation(("llm",), True)
    with pytest.raises(ValueError):
        CFG.with_ablation((), True)


# ------------------------------------------------ behaviour on generated families
def test_generated_families_behave_as_documented():
    data = generate_dataset(seed=314, per_family=8, split="unit")
    cats = {}
    for s in data:
        cats.setdefault(s.family, []).append(analyze(s.observation, CFG))
    assert all(a.candidate_sandwich is False for a in cats["normal_swap"] + cats["high_fee_normal"] + cats["coincidental_trades"])
    assert all(a.risk_category == "High" for a in cats["profitable_sandwich"] + cats["protected_victim"] + cats["multi_wallet_linked"])
    assert all(a.risk_category == "Uncertain" for a in cats["multi_wallet_unlinked"])
    assert all(a.risk_category in ("Low", "Uncertain") for a in cats["incomplete_observation"])
    assert sum(a.risk_category == "Low" for a in cats["unprofitable_attack_like"]) >= 4   # gas-estimate errors may flag some
