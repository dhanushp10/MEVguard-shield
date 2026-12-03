"""Agent 1 - Mempool / Timing.

Input : ``AnalysisContext``, ``CandidateSearch``, optional ``Candidate``.
Output: ``TimingReport`` (score in [0, 1], evidence, missing fields).

Score = sum of feature contributions (weights sum to 1.0):

=====================  ======  ==============================================
feature                weight  full credit when
=====================  ======  ==============================================
direction_sequence      0.40   front sells the victim's token_in, back sells
                               the victim's token_out (both known)
adjacency               0.25   both legs adjacent to the victim; otherwise
                               0.25 * mean(1/gap_front, 1/gap_back)
time_proximity          0.15   legs observed within ``WINDOW_MS`` of each
                               other (half credit within 5x)
co_pending              0.20   the three transactions share a block, or are
                               all pending together
=====================  ======  ==============================================

If the ordering had to be *assumed* from priority fees the total is
multiplied by 0.8. Priority fee is reported as context with weight 0: a
high fee alone never contributes to the score.

Limitation: the simulator's ordering is complete by construction; real
pending-transaction visibility is not.
"""
from __future__ import annotations

from ..schemas.agents import Candidate, CandidateSearch, Evidence, TimingReport
from ..schemas.core import AnalysisContext
from .candidates import tx_token_in

AGENT_VERSION = "timing-1.0.0"
WINDOW_MS = 12_000  # one simulated slot
W_DIRECTION, W_ADJACENCY, W_PROXIMITY, W_CO_PENDING = 0.40, 0.25, 0.15, 0.20
ASSUMED_ORDER_FACTOR = 0.8
PARTIAL_PATTERN_SCORE = 0.15


def run_timing_agent(ctx: AnalysisContext, search: CandidateSearch, candidate: Candidate | None) -> TimingReport:
    missing = list(search.missing_fields)
    txs = {t.tx_id: t for t in ctx.transactions}
    victim = txs[ctx.victim_tx_id]
    evidence: list[Evidence] = []
    explanation: list[str] = []

    if search.ordering_basis == "unavailable":
        explanation.append(
            f"Ordering of {search.other_pool_tx_count} other pool transaction(s) relative to the victim could not be "
            "established (no sequence index and incomplete fee data), so no temporal pattern can be confirmed or excluded."
        )
        return TimingReport(agent_version=AGENT_VERSION, temporal_pattern_found=None, ordering_basis="unavailable",
                            temporal_score=0.0, evidence=evidence, missing_fields=missing, explanation=explanation)

    if candidate is None:
        lone = search.lone_front_like_tx_ids or search.lone_back_like_tx_ids
        score = 0.0
        if lone:
            side = "before" if search.lone_front_like_tx_ids else "after"
            score = PARTIAL_PATTERN_SCORE
            evidence.append(Evidence(code="partial_pattern", weight=PARTIAL_PATTERN_SCORE, contribution=score,
                                     description=f"Other-wallet trade(s) {side} the victim swap but no matching opposite leg observed",
                                     data={"tx_ids": lone}))
            explanation.append(f"Only one side of a possible sandwich was observed ({side} the victim): {', '.join(lone)}. "
                               "This is not a complete temporal pattern.")
        else:
            explanation.append("No other-wallet trade pair surrounds the victim swap in this pool within the observation window.")
        _fee_context(ctx, victim, None, evidence, explanation)
        return TimingReport(agent_version=AGENT_VERSION, temporal_pattern_found=False, partial_pattern=bool(lone),
                            candidate_tx_ids=list(lone), ordering_basis=search.ordering_basis, temporal_score=score,
                            evidence=evidence, missing_fields=missing, explanation=explanation)

    front, back = txs[candidate.front_tx_id], txs[candidate.back_tx_id]
    v_in = tx_token_in(victim, ctx.pool)
    f_in, b_in = tx_token_in(front, ctx.pool), tx_token_in(back, ctx.pool)

    # 1. direction sequence
    if f_in is None or b_in is None:
        for tx, tok in ((front, f_in), (back, b_in)):
            if tok is None:
                missing.append(f"{tx.tx_id}.token_in")
        dir_c = 0.0
        desc = "Swap direction of at least one leg is unknown; direction sequence not credited"
    else:
        ok = f_in == v_in and b_in != v_in
        dir_c = W_DIRECTION if ok else 0.0
        desc = (f"Leg before sells {f_in} like the victim; leg after sells {b_in} (opposite direction)" if ok
                else "Direction sequence does not match buy -> victim -> sell")
    evidence.append(Evidence(code="direction_sequence", description=desc, weight=W_DIRECTION, contribution=dir_c,
                             data={"front_token_in": f_in, "victim_token_in": v_in, "back_token_in": b_in}))

    # 2. adjacency
    adj_c = round(W_ADJACENCY * (1 / candidate.gap_front + 1 / candidate.gap_back) / 2, 6)
    evidence.append(Evidence(code="adjacency", weight=W_ADJACENCY, contribution=adj_c,
                             description=f"Front leg {candidate.gap_front} position(s) before and back leg {candidate.gap_back} position(s) after the victim",
                             data={"gap_front": candidate.gap_front, "gap_back": candidate.gap_back, "ordering_basis": search.ordering_basis}))

    # 3. time proximity
    stamps = [front.observed_at, victim.observed_at, back.observed_at]
    if any(s is None for s in stamps):
        missing += [f"{t.tx_id}.observed_at" for t in (front, victim, back) if t.observed_at is None]
        prox_c, span = 0.0, None
        desc = "Observation timestamps incomplete; time proximity not credited"
    else:
        span = max(stamps) - min(stamps)
        prox_c = W_PROXIMITY if span <= WINDOW_MS else (W_PROXIMITY / 2 if span <= 5 * WINDOW_MS else 0.0)
        desc = f"All three transactions were first observed within {span} ms (window {WINDOW_MS} ms)"
    evidence.append(Evidence(code="time_proximity", description=desc, weight=W_PROXIMITY, contribution=prox_c,
                             data={"span_ms": span, "window_ms": WINDOW_MS}))

    # 4. same block / co-pending
    blocks = [front.block_number, victim.block_number, back.block_number]
    statuses = {front.status, victim.status, back.status}
    if all(b is not None for b in blocks):
        spread = max(blocks) - min(blocks)
        co_c = W_CO_PENDING if spread == 0 else (W_CO_PENDING / 2 if spread == 1 else 0.0)
        desc = "All three in the same block" if spread == 0 else f"Transactions span {spread + 1} blocks"
    elif all(b is None for b in blocks) and statuses == {"pending"}:
        co_c, desc = W_CO_PENDING, "All three transactions are pending at the same time"
    else:
        co_c, desc = W_CO_PENDING / 2, "Mixed pending/included state; same-block relation only partly established"
        missing += [f"{t.tx_id}.block_number" for t in (front, victim, back) if t.block_number is None and t.status != "pending"]
    evidence.append(Evidence(code="co_pending", description=desc, weight=W_CO_PENDING, contribution=co_c,
                             data={"block_numbers": blocks, "statuses": sorted(statuses)}))

    score = dir_c + adj_c + prox_c + co_c
    if search.ordering_basis == "assumed_fee_priority":
        score *= ASSUMED_ORDER_FACTOR
        explanation.append("Ordering was ASSUMED from priority fees (simulator assumption, not an Ethereum rule); "
                           f"timing score scaled by {ASSUMED_ORDER_FACTOR}.")
    score = round(min(1.0, score), 6)
    found = None if (f_in is None or b_in is None) else dir_c > 0
    explanation.insert(0, (
        f"{front.tx_id} is ordered before and {back.tx_id} after the victim swap {victim.tx_id} in the same pool"
        + (" with a buy -> victim -> sell direction sequence." if found else "; the direction sequence could not be confirmed.")
    ))
    _fee_context(ctx, victim, front, evidence, explanation)
    return TimingReport(agent_version=AGENT_VERSION, temporal_pattern_found=found, partial_pattern=found is not True,
                        candidate_tx_ids=[front.tx_id, victim.tx_id, back.tx_id], ordering_basis=search.ordering_basis,
                        temporal_score=score, evidence=evidence, missing_fields=sorted(set(missing)), explanation=explanation)


def _fee_context(ctx, victim, front, evidence, explanation) -> None:
    """Report fees as context only. Weight is 0 by design."""
    fees = [t.priority_fee for t in ctx.transactions if t.priority_fee is not None]
    if not fees:
        return
    data = {"victim_priority_fee": victim.priority_fee, "max_observed_priority_fee": max(fees)}
    if front is not None:
        data["front_priority_fee"] = front.priority_fee
    evidence.append(Evidence(code="fee_context", weight=0.0, contribution=0.0, data=data,
                             description="Priority fees shown for context only; a high fee alone is not attack evidence"))
