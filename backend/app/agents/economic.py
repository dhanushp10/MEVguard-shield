"""Agent 3 - Economic.

Replays the observed, ordered pool transactions on the constant-product
AMM (``app.simulator.amm``: integer base units, fee in bps of the input,
floor rounding) and asks whether the candidate triple has the economic
shape of a sandwich.

Quantities
----------
* ``victim_quote_now``            victim output at current reserves.
* ``victim_out_expected``         victim output if the observed sequence executes in order.
* ``victim_out_without_candidate`` same, with the two candidate legs removed.
* ``victim_loss_estimate``        difference of the two (victim token_out base units).
* attacker gross profit = back proceeds - front cost (+ value of any
  unsold/over-sold inventory at the initial fee-free spot price), in the
  **numeraire = victim token_in**. Pool fees are inside the swap maths.
* attacker net profit = gross - 2 x ``gas_cost_per_tx_estimate`` when the
  estimate is supplied; otherwise net profit is reported as unknown
  (``partial_before_gas``) rather than guessed.

Score (weights sum to 1.0)
--------------------------
=================  ======  ===========================================
attacker_profit     0.50   net profit > 0 (0.25 if gross > 0, gas unknown)
victim_degradation  0.30   0.30 * min(1, loss_bps / 100)
round_trip_match    0.20   back leg sells within 1 % of what front bought
=================  ======  ===========================================
"""
from __future__ import annotations

from ..schemas.agents import Candidate, CandidateSearch, EconomicReport, Evidence
from ..schemas.core import AnalysisContext
from ..simulator.amm import BPS_DENOMINATOR, ConstantProductPool, format_units as fmt, price_impact_bps, spot_value
from .candidates import tx_token_in

AGENT_VERSION = "economic-1.0.0"
W_PROFIT, W_LOSS, W_ROUND_TRIP = 0.50, 0.30, 0.20
LOSS_FULL_SCALE_BPS = 100
ROUND_TRIP_TOLERANCE_PCT = 1

ASSUMPTIONS = [
    "Constant-product pool, fee charged on input in basis points, floor rounding, 18-decimal integer base units.",
    "Observed pending transactions are assumed to execute in the resolved order (simulator assumption).",
    "The victim's own min-out is ignored here: the estimate describes an unprotected swap.",
    "Attacker profit is expressed in the victim's input token (numeraire); leftover inventory is valued at the initial fee-free spot price of this pool.",
    "Gas cost is the analyst-supplied per-transaction estimate converted to the numeraire; it is not measured.",
]


class _MissingData(Exception):
    def __init__(self, fields: list[str]):
        self.fields = fields


def run_economic_agent(ctx: AnalysisContext, search: CandidateSearch, candidate: Candidate | None) -> EconomicReport:
    txs = {t.tx_id: t for t in ctx.transactions}
    victim = txs[ctx.victim_tx_id]
    v_in = tx_token_in(victim, ctx.pool)
    missing: list[str] = []
    trace: list[dict] = []

    def bail(explanation: str, **known) -> EconomicReport:
        return EconomicReport(agent_version=AGENT_VERSION, economic_score=0.0, numeraire=v_in,
                              profit_status="unknown" if candidate else "not_applicable", calculation_trace=trace,
                              assumptions=ASSUMPTIONS, missing_fields=sorted(set(missing)), explanation=[explanation], **known)

    if not ctx.pool.is_complete:
        missing += [f"pool.{f}" for f in ("reserve0", "reserve1") if not getattr(ctx.pool, f)]
        missing += ["pool.fee_bps"] if ctx.pool.fee_bps is None else []
        return bail("Pool reserves or fee are unknown, so no quote, loss or profit can be calculated.")
    if v_in is None or victim.amount_in is None:
        missing += [f"{victim.tx_id}.{f}" for f, val in (("token_in", v_in), ("amount_in", victim.amount_in)) if val is None]
        return bail("The victim swap's token or amount is unknown.")

    p = ctx.pool
    base = ConstantProductPool(p.token0, p.token1, p.reserve0, p.reserve1, p.fee_bps)
    r_num, r_other = base.reserves_for(v_in)
    quote_now = base.quote(v_in, victim.amount_in)
    own_impact = price_impact_bps(victim.amount_in, r_num, r_other, p.fee_bps)
    trace.append({"step": "victim_quote_now", "formula": "floor(dx*g*y / (x*10000 + dx*g)), g = 10000 - fee_bps",
                  "values": {"dx": str(victim.amount_in), "x": str(r_num), "y": str(r_other), "fee_bps": p.fee_bps, "result": str(quote_now)}})
    known = dict(victim_quote_now=quote_now, own_price_impact_bps=own_impact)

    if search.ordering_basis == "unavailable":
        missing += search.missing_fields
        return bail("Transaction ordering is unavailable; the effect of other pending trades cannot be simulated.", **known)

    last_id = candidate.back_tx_id if candidate else victim.tx_id
    prefix = search.ordered_tx_ids[: search.ordered_tx_ids.index(last_id) + 1]

    def simulate(skip: set[str]) -> dict[str, tuple[bool, int]]:
        pool, out = base.copy(), {}
        for tx_id in prefix:
            if tx_id in skip:
                continue
            tx = txs[tx_id]
            token = tx_token_in(tx, p)
            gaps = [f"{tx_id}.{f}" for f, val in (("token_in", token), ("amount_in", tx.amount_in)) if val is None]
            if gaps:
                raise _MissingData(gaps)
            min_out = 0 if tx_id == victim.tx_id else (tx.min_amount_out or 0)
            res = pool.swap(token, tx.amount_in, min_out)
            out[tx_id] = (res.executed, res.amount_out if res.executed else 0)
        return out

    try:
        full = simulate(set())
        v_expected = full[victim.tx_id][1]
        known["victim_out_expected"] = v_expected
        known["pending_degradation_bps"] = ((quote_now - v_expected) * BPS_DENOMINATOR) // quote_now if quote_now else None
        trace.append({"step": "victim_out_expected", "formula": "replay observed sequence in order, then quote victim",
                      "values": {"sequence": prefix, "result": str(v_expected)}})
        if candidate is None:
            explanation = [f"Quote at current reserves: {fmt(quote_now)} {_other(p, v_in)}."]
            if v_expected != quote_now:
                explanation.append(f"Observed trades ahead of the swap change the expected output to {fmt(v_expected)} "
                                   f"({known['pending_degradation_bps']} bps vs quote). No attacker round trip is present to evaluate.")
            return EconomicReport(agent_version=AGENT_VERSION, economic_score=0.0, numeraire=v_in, profit_status="not_applicable",
                                  calculation_trace=trace, assumptions=ASSUMPTIONS, missing_fields=missing, explanation=explanation, **known)
        counterfactual = simulate({candidate.front_tx_id, candidate.back_tx_id})
    except _MissingData as exc:
        missing += exc.fields
        return bail("Amount or direction of an observed transaction is unknown; loss and profit cannot be calculated: "
                    + ", ".join(exc.fields), **known)

    front, back = txs[candidate.front_tx_id], txs[candidate.back_tx_id]
    v_without = counterfactual[victim.tx_id][1]
    loss = v_without - v_expected
    loss_bps = (loss * BPS_DENOMINATOR) // v_without if v_without else 0
    f_ok, bought = full[front.tx_id]
    b_ok, received = full[back.tx_id]
    spent = front.amount_in if f_ok else 0
    sold = back.amount_in if b_ok else 0
    residual = bought - sold
    residual_value = spot_value(abs(residual), r_other, r_num) * (1 if residual >= 0 else -1)
    gross = received - spent + residual_value
    round_trip = bought > 0 and abs(residual) * 100 <= bought * ROUND_TRIP_TOLERANCE_PCT
    trace += [
        {"step": "victim_out_without_candidate", "formula": "replay sequence without the two candidate legs",
         "values": {"result": str(v_without)}},
        {"step": "victim_loss_estimate", "formula": "victim_out_without_candidate - victim_out_expected",
         "values": {"result": str(loss), "loss_bps": loss_bps, "unit": _other(p, v_in)}},
        {"step": "attacker_round_trip", "formula": "gross = back_proceeds - front_cost + spot_value(front_bought - back_sold)",
         "values": {"front_cost": str(spent), "front_bought": str(bought), "back_sold": str(sold), "back_proceeds": str(received),
                    "residual_inventory": str(residual), "residual_value": str(residual_value), "gross": str(gross), "numeraire": v_in}},
    ]

    gas = ctx.gas_cost_per_tx_estimate
    net = gross - 2 * gas if gas is not None else None
    if gas is not None:
        status, profitable = "known", net > 0
        trace.append({"step": "attacker_net_profit", "formula": "gross - 2 * gas_cost_per_tx_estimate",
                      "values": {"gas_cost_per_tx_estimate": str(gas), "result": str(net)}})
    elif gross <= 0:
        status, profitable = "partial_before_gas", False  # gas can only make it worse
    else:
        status, profitable = "partial_before_gas", None
        missing.append("gas_cost_per_tx_estimate")

    profit_c = W_PROFIT if profitable else (W_PROFIT / 2 if profitable is None else 0.0)
    loss_c = round(W_LOSS * min(1.0, max(0, loss_bps) / LOSS_FULL_SCALE_BPS), 6)
    round_c = W_ROUND_TRIP if round_trip else 0.0
    evidence = [
        Evidence(code="attacker_profit", weight=W_PROFIT, contribution=profit_c,
                 description=("Attacker round trip nets a positive profit after pool fees and estimated gas" if profitable
                              else "Round trip is positive before gas; gas cost unknown" if profitable is None
                              else "Attacker round trip is not profitable after modelled costs"),
                 data={"gross": str(gross), "net": None if net is None else str(net), "status": status, "numeraire": v_in}),
        Evidence(code="victim_degradation", weight=W_LOSS, contribution=loss_c,
                 description=f"Candidate legs reduce the victim's output by {loss_bps} bps",
                 data={"loss": str(loss), "loss_bps": loss_bps, "full_scale_bps": LOSS_FULL_SCALE_BPS}),
        Evidence(code="round_trip_match", weight=W_ROUND_TRIP, contribution=round_c,
                 description=("Back leg sells what the front leg bought (within 1 %)" if round_trip
                              else "Back-leg size does not match what the front leg bought"),
                 data={"front_bought": str(bought), "back_sold": str(sold)}),
    ]
    explanation = [
        f"Without the two candidate legs the victim would receive {fmt(v_without)} {_other(p, v_in)}; with them "
        f"{fmt(v_expected)} ({loss_bps} bps less).",
        f"Attacker round trip: spends {fmt(spent)} {v_in}, gets back {fmt(received)} {v_in}; gross {fmt(gross)} after pool fees"
        + (f", net {fmt(net)} after estimated gas." if net is not None else "; net profit unknown because no gas estimate was supplied."),
    ]
    if not round_trip:
        explanation.append("The two legs do not form a matching round trip, which weakens the sandwich interpretation.")
    return EconomicReport(
        agent_version=AGENT_VERSION, economic_score=round(profit_c + loss_c + round_c, 6), numeraire=v_in,
        victim_out_without_candidate=v_without, victim_loss_estimate=loss, victim_loss_bps=loss_bps,
        attacker_gross_profit_estimate=gross, attacker_gas_cost_estimate=gas, attacker_net_profit_estimate=net,
        profit_status=status, attacker_profitable=profitable, round_trip_match=round_trip, calculation_trace=trace,
        assumptions=ASSUMPTIONS, evidence=evidence, missing_fields=sorted(set(missing)), explanation=explanation, **known,
    )


def _other(pool, token: str) -> str:
    return pool.token1 if token == pool.token0 else pool.token0
