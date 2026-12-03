"""Unit tests for the Timing, Graph and Economic agents (each tested separately)."""
import pytest

from app.agents.candidates import find_candidates, resolve_ordering
from app.agents.economic import run_economic_agent
from app.agents.graph import build_graph, run_graph_agent
from app.agents.timing import run_timing_agent
from app.schemas.core import PoolState
from app.simulator.amm import ONE_TOKEN, ConstantProductPool, get_amount_out

from .helpers import ATTACKER, ATTACKER2, FEE, OTHER, POOL_ID, R0, R1, VICTIM, context, lone_victim, sandwich, tx


def run(agent, ctx, pick=0):
    search = find_candidates(ctx)
    cand = search.candidates[pick] if search.candidates else None
    return agent(ctx, search, cand), search


def ev(report, code):
    return next(e for e in report.evidence if e.code == code)


# ------------------------------------------------------------------ candidates
def test_candidate_found_for_buy_victim_sell():
    search = find_candidates(sandwich())
    assert [(c.front_tx_id, c.back_tx_id, c.gap_front, c.gap_back) for c in search.candidates] == [("front", "back", 1, 1)]


def test_no_candidate_when_back_leg_same_direction_or_victims_own_trades():
    same_dir = context([tx("a", ATTACKER, "TKA", 5, 0), tx("victim", VICTIM, "TKA", 5, 1), tx("b", ATTACKER, "TKA", 5, 2)])
    assert find_candidates(same_dir).candidates == []
    own = context([tx("a", VICTIM, "TKA", 5, 0), tx("victim", VICTIM, "TKA", 5, 1), tx("b", VICTIM, "TKB", 5, 2)])
    assert find_candidates(own).candidates == []


def test_other_pool_transactions_are_ignored():
    ctx = context([tx("a", ATTACKER, "TKA", 5, 0, router_or_pool="pool-2"), tx("victim", VICTIM, "TKA", 5, 1),
                   tx("b", ATTACKER, "TKB", 5, 2, router_or_pool="pool-2")])
    assert find_candidates(ctx).candidates == []


def test_window_limits_candidates():
    filler = [tx(f"f{i}", f"0xw{i}", "TKB", 1, i + 1) for i in range(4)]
    ctx = context([tx("a", ATTACKER, "TKA", 5, 0), *filler, tx("victim", VICTIM, "TKA", 5, 5), tx("b", ATTACKER, "TKB", 5, 6)])
    assert all(c.front_tx_id != "a" for c in find_candidates(ctx).candidates)


def test_ordering_falls_back_to_assumed_fee_priority_then_unavailable():
    ctx = sandwich()
    no_seq = [t.model_copy(update={"sequence_index": None}) for t in ctx.transactions]
    ordered, basis, _ = resolve_ordering(no_seq)
    assert basis == "assumed_fee_priority" and [t.tx_id for t in ordered] == ["front", "victim", "back"]
    no_fee = [t.model_copy(update={"priority_fee": None}) for t in no_seq]
    assert resolve_ordering(no_fee)[1] == "unavailable"


def test_unknown_victim_rejected():
    with pytest.raises(ValueError):
        find_candidates(context([tx("x", VICTIM, "TKA", 1, 0)], victim_id="nope"))


# ---------------------------------------------------------------------- timing
def test_timing_full_pattern_scores_one_with_traceable_evidence():
    rep, _ = run(run_timing_agent, sandwich())
    assert rep.temporal_pattern_found is True and rep.temporal_score == 1.0
    assert rep.candidate_tx_ids == ["front", "victim", "back"]
    assert sum(e.contribution for e in rep.evidence) == pytest.approx(1.0)
    assert ev(rep, "time_proximity").data["span_ms"] == 350


def test_timing_lone_victim_scores_zero():
    rep, _ = run(run_timing_agent, lone_victim())
    assert rep.temporal_pattern_found is False and rep.temporal_score == 0.0 and not rep.partial_pattern


def test_high_fee_alone_never_scores():
    ctx = context([tx("victim", VICTIM, "TKA", 10_000, 0, fee=5_000)])
    rep, _ = run(run_timing_agent, ctx)
    assert rep.temporal_score == 0.0 and rep.temporal_pattern_found is False
    fee = ev(rep, "fee_context")
    assert fee.weight == 0 and fee.contribution == 0 and fee.data["victim_priority_fee"] == 5_000


def test_fee_does_not_change_timing_score_of_a_pattern():
    low, _ = run(run_timing_agent, sandwich())
    ctx = sandwich()
    ctx.transactions[0] = ctx.transactions[0].model_copy(update={"priority_fee": 10**6})
    high, _ = run(run_timing_agent, ctx)
    assert high.temporal_score == low.temporal_score


def test_timing_partial_pattern_for_lone_front_like_trade():
    ctx = context([tx("big", OTHER, "TKA", 30_000, 0, fee=400), tx("victim", VICTIM, "TKA", 10_000, 1)])
    rep, _ = run(run_timing_agent, ctx)
    assert rep.temporal_pattern_found is False and rep.partial_pattern and rep.temporal_score == 0.15


def test_timing_non_adjacent_and_slow_legs_score_lower():
    bought = get_amount_out(20_000 * ONE_TOKEN, R0, R1, FEE)
    ctx = context([tx("front", ATTACKER, "TKA", 20_000, 0, seen=0), tx("noise", OTHER, "TKB", 1, 1),
                   tx("victim", VICTIM, "TKA", 10_000, 2, seen=40_000), tx("back", ATTACKER, "TKB", bought, 3, seen=100_000)])
    rep, _ = run(run_timing_agent, ctx)
    assert ev(rep, "adjacency").contribution == pytest.approx(0.25 * 0.75)
    assert ev(rep, "time_proximity").contribution == 0.0
    assert rep.temporal_score < 1.0 and rep.temporal_pattern_found is True


def test_timing_missing_timestamps_reported_not_guessed():
    ctx = sandwich()
    ctx.transactions[2] = ctx.transactions[2].model_copy(update={"observed_at": None})
    rep, _ = run(run_timing_agent, ctx)
    assert "back.observed_at" in rep.missing_fields and ev(rep, "time_proximity").contribution == 0.0


def test_timing_ordering_unavailable_returns_none_pattern():
    ctx = sandwich()
    ctx.transactions[0] = ctx.transactions[0].model_copy(update={"sequence_index": None, "priority_fee": None})
    rep, _ = run(run_timing_agent, ctx)
    assert rep.temporal_pattern_found is None and rep.ordering_basis == "unavailable"
    assert "front.sequence_index" in rep.missing_fields


def test_timing_assumed_fee_ordering_is_discounted_and_flagged():
    ctx = sandwich()
    ctx.transactions[:] = [t.model_copy(update={"sequence_index": None}) for t in ctx.transactions]
    rep, _ = run(run_timing_agent, ctx)
    assert rep.ordering_basis == "assumed_fee_priority" and rep.temporal_score == pytest.approx(0.8)
    assert any("ASSUMED" in line for line in rep.explanation)


def test_timing_unknown_leg_direction_is_none_not_true():
    ctx = sandwich()
    ctx.transactions[2] = ctx.transactions[2].model_copy(update={"token_in": None, "token_out": None, "direction": None})
    rep, _ = run(run_timing_agent, ctx)
    assert rep.temporal_pattern_found is None and "back.token_in" in rep.missing_fields


# ----------------------------------------------------------------------- graph
def test_graph_structure_has_typed_nodes_and_edges():
    ctx = sandwich()
    g = build_graph(ctx, find_candidates(ctx))
    kinds = {d["kind"] for _, d in g.nodes(data=True)}
    assert kinds == {"wallet", "transaction", "pool", "token"}
    assert g.has_edge(f"wallet:{ATTACKER}", "tx:front", key="sent")
    assert g.has_edge("tx:victim", f"pool:{POOL_ID}", key="interacts_with")
    assert g.has_edge("tx:front", "token:TKA", key="swaps_in") and g.has_edge("tx:front", "token:TKB", key="swaps_out")
    assert g.has_edge("tx:front", "tx:victim", key="precedes")


def test_graph_same_sender_scores_pool_pair_link():
    rep, _ = run(run_graph_agent, sandwich())
    assert rep.leg_linkage == "same_sender" and rep.graph_score == pytest.approx(0.75)
    assert f"wallet:{ATTACKER}" in rep.related_entity_ids and "tx:victim" in rep.related_entity_ids


def test_graph_pool_co_use_is_not_ownership():
    rep, _ = run(run_graph_agent, sandwich(back_sender=ATTACKER2))
    assert rep.leg_linkage == "unlinked"
    assert ev(rep, "leg_linkage").contribution == 0.0 and rep.graph_score == pytest.approx(0.30)
    assert "NOT" in ev(rep, "leg_linkage").description and rep.uncertainty


def test_graph_uses_only_supplied_ground_truth_link():
    rep, _ = run(run_graph_agent, sandwich(back_sender=ATTACKER2, links=[(ATTACKER, ATTACKER2)]))
    assert rep.leg_linkage == "known_link" and rep.graph_score == pytest.approx(0.70)
    assert "scenario_ground_truth" in ev(rep, "leg_linkage").description
    unrelated = sandwich(back_sender=ATTACKER2, links=[(ATTACKER, OTHER)])
    assert run(run_graph_agent, unrelated)[0].leg_linkage == "unlinked"


def test_graph_repeated_pattern_detected_from_history():
    b1 = get_amount_out(1_000 * ONE_TOKEN, R0, R1, FEE)
    history = [tx("h1", ATTACKER, "TKA", 1_000, 0), tx("h2", OTHER, "TKA", 500, 1), tx("h3", ATTACKER, "TKB", b1, 2)]
    ctx = context(history + [tx("front", ATTACKER, "TKA", 20_000, 3), tx("victim", VICTIM, "TKA", 10_000, 4),
                             tx("back", ATTACKER, "TKB", 19_000, 5)])
    search = find_candidates(ctx)
    cand = next(c for c in search.candidates if (c.front_tx_id, c.back_tx_id) == ("front", "back"))
    rep = run_graph_agent(ctx, search, cand)
    assert rep.repeated_pattern_count == 1 and rep.graph_score == pytest.approx(1.0)


def test_graph_missing_sender_is_unknown_and_reported():
    ctx = sandwich()
    ctx.transactions[2] = ctx.transactions[2].model_copy(update={"sender": None})
    rep, _ = run(run_graph_agent, ctx)
    assert rep.leg_linkage == "unknown" and "back.sender" in rep.missing_fields and rep.uncertainty


def test_graph_without_candidate_scores_zero():
    rep, _ = run(run_graph_agent, lone_victim())
    assert rep.graph_score == 0.0 and rep.leg_linkage == "not_applicable" and rep.node_count >= 4


# -------------------------------------------------------------------- economic
def test_economic_matches_independent_replay():
    ctx = sandwich(front_tokens=20_000, victim_tokens=10_000)
    rep, _ = run(run_economic_agent, ctx)
    f, v = 20_000 * ONE_TOKEN, 10_000 * ONE_TOKEN
    quote = get_amount_out(v, R0, R1, FEE)
    pool = ConstantProductPool("TKA", "TKB", R0, R1, FEE)
    bought = pool.swap("TKA", f).amount_out
    v_out = pool.swap("TKA", v).amount_out
    proceeds = pool.swap("TKB", bought).amount_out
    assert rep.victim_quote_now == rep.victim_out_without_candidate == quote
    assert rep.victim_out_expected == v_out and rep.victim_loss_estimate == quote - v_out > 0
    assert rep.attacker_gross_profit_estimate == proceeds - f
    assert rep.attacker_net_profit_estimate == proceeds - f - 2 * (ONE_TOKEN // 10)
    assert rep.numeraire == "TKA" and rep.profit_status == "known" and rep.attacker_profitable is True
    assert rep.round_trip_match is True and rep.economic_score == pytest.approx(1.0)
    assert [s["step"] for s in rep.calculation_trace][:2] == ["victim_quote_now", "victim_out_expected"]


def test_economic_unprofitable_when_victim_is_tiny():
    rep, _ = run(run_economic_agent, sandwich(front_tokens=20_000, victim_tokens=5))
    assert rep.attacker_gross_profit_estimate < 0 and rep.attacker_profitable is False
    assert ev(rep, "attacker_profit").contribution == 0.0 and rep.economic_score <= 0.5


def test_economic_gas_can_flip_profitability():
    cheap, _ = run(run_economic_agent, sandwich(gas=1))
    costly, _ = run(run_economic_agent, sandwich(gas=cheap.attacker_gross_profit_estimate))
    assert cheap.attacker_profitable is True and costly.attacker_profitable is False
    assert costly.attacker_net_profit_estimate == -cheap.attacker_gross_profit_estimate


def test_economic_unknown_gas_reports_partial_profit_not_false_precision():
    rep, _ = run(run_economic_agent, sandwich(gas=None))
    assert rep.profit_status == "partial_before_gas" and rep.attacker_net_profit_estimate is None
    assert rep.attacker_profitable is None and "gas_cost_per_tx_estimate" in rep.missing_fields
    assert ev(rep, "attacker_profit").contribution == 0.25


def test_economic_round_trip_mismatch():
    ctx = sandwich()
    ctx.transactions[2] = ctx.transactions[2].model_copy(update={"amount_in": ctx.transactions[2].amount_in // 3})
    rep, _ = run(run_economic_agent, ctx)
    assert rep.round_trip_match is False and ev(rep, "round_trip_match").contribution == 0.0
    assert any(s["step"] == "attacker_round_trip" and int(s["values"]["residual_inventory"]) > 0 for s in rep.calculation_trace)


def test_economic_missing_reserves_or_amounts_yield_no_numbers():
    pool = PoolState(pool_id=POOL_ID, token0="TKA", token1="TKB", reserve0=None, reserve1=None, fee_bps=30)
    rep, _ = run(run_economic_agent, sandwich(pool=pool))
    assert rep.victim_quote_now is None and rep.attacker_net_profit_estimate is None and rep.economic_score == 0.0
    assert {"pool.reserve0", "pool.reserve1"} <= set(rep.missing_fields)
    ctx = sandwich()
    ctx.transactions[0] = ctx.transactions[0].model_copy(update={"amount_in": None})
    rep, _ = run(run_economic_agent, ctx)
    assert rep.victim_quote_now is not None and rep.victim_loss_estimate is None
    assert "front.amount_in" in rep.missing_fields and rep.profit_status == "unknown"


def test_economic_no_candidate_reports_pending_degradation_without_scoring():
    ctx = context([tx("big", OTHER, "TKA", 30_000, 0), tx("victim", VICTIM, "TKA", 10_000, 1)])
    rep, _ = run(run_economic_agent, ctx)
    assert rep.economic_score == 0.0 and rep.profit_status == "not_applicable"
    assert rep.victim_out_expected < rep.victim_quote_now and rep.pending_degradation_bps > 0


def test_agents_are_deterministic():
    for agent in (run_timing_agent, run_graph_agent, run_economic_agent):
        a, _ = run(agent, sandwich())
        b, _ = run(agent, sandwich())
        assert a.model_dump_json() == b.model_dump_json()
