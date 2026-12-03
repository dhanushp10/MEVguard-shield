"""Shared pre-processing: order the observed pool transactions and list
front-leg / victim / back-leg triples.

A triple is purely structural (ordering + swap direction). It is *not* an
accusation: the three evidence agents score it and the Risk/Decision
agent decides. Unknown fields are carried as ``missing_fields`` instead
of being guessed.
"""
from __future__ import annotations

from ..schemas.agents import Candidate, CandidateSearch
from ..schemas.core import AnalysisContext, PoolState, TransactionRecord

DEFAULT_MAX_GAP = 3
MAX_CANDIDATES = 12


def tx_token_in(tx: TransactionRecord, pool: PoolState) -> str | None:
    """Token sold by ``tx``; falls back to ``direction`` if ``token_in`` is absent."""
    if tx.token_in is not None:
        return tx.token_in
    if tx.direction == "token0_to_token1":
        return pool.token0
    if tx.direction == "token1_to_token0":
        return pool.token1
    return None


def pool_transactions(ctx: AnalysisContext) -> tuple[list[TransactionRecord], list[str]]:
    """Transactions on the analysed pool. A null pool reference is kept but reported."""
    txs, missing = [], []
    for tx in ctx.transactions:
        if tx.router_or_pool is None:
            missing.append(f"{tx.tx_id}.router_or_pool")
            txs.append(tx)
        elif tx.router_or_pool == ctx.pool.pool_id:
            txs.append(tx)
    return txs, missing


def resolve_ordering(txs: list[TransactionRecord]) -> tuple[list[TransactionRecord], str, list[str]]:
    """Sort by the ordering field actually available.

    1. ``sequence_index`` on every transaction -> controlled ordering.
    2. else ``priority_fee`` on every transaction -> *assumed* fee-priority
       ordering (a simulator assumption, flagged as such).
    3. else ordering is unavailable.
    """
    if len(txs) <= 1:
        return list(txs), "sequence_index", []
    if all(t.sequence_index is not None for t in txs):
        return sorted(txs, key=lambda t: (t.sequence_index, t.tx_id)), "sequence_index", []
    if all(t.priority_fee is not None for t in txs):
        ordered = sorted(txs, key=lambda t: (-t.priority_fee, t.observed_at if t.observed_at is not None else 0, t.tx_id))
        return ordered, "assumed_fee_priority", [f"{t.tx_id}.sequence_index" for t in txs if t.sequence_index is None]
    missing = [f"{t.tx_id}.sequence_index" for t in txs if t.sequence_index is None]
    return list(txs), "unavailable", missing


def find_candidates(ctx: AnalysisContext, max_gap: int = DEFAULT_MAX_GAP) -> CandidateSearch:
    victim = ctx.victim()
    if victim is None:
        raise ValueError(f"victim_tx_id {ctx.victim_tx_id!r} is not among the supplied transactions")
    txs, missing = pool_transactions(ctx)
    if victim not in txs:
        raise ValueError("the victim transaction does not target the analysed pool")
    others = len(txs) - 1
    ordered, basis, order_missing = resolve_ordering(txs)
    missing += order_missing
    if basis == "unavailable":
        return CandidateSearch(ordering_basis=basis, ordered_tx_ids=[], candidates=[], other_pool_tx_count=others,
                               missing_fields=missing)
    ids = [t.tx_id for t in ordered]
    v_token_in = tx_token_in(victim, ctx.pool)
    if v_token_in is None:
        missing.append(f"{victim.tx_id}.token_in")
        return CandidateSearch(ordering_basis=basis, ordered_tx_ids=ids, candidates=[], other_pool_tx_count=others,
                               missing_fields=missing)
    v_token_out = ctx.pool.token1 if v_token_in == ctx.pool.token0 else ctx.pool.token0
    pos = ids.index(victim.tx_id)

    def leg_missing(tx: TransactionRecord) -> list[str]:
        out = []
        if tx_token_in(tx, ctx.pool) is None:
            out.append(f"{tx.tx_id}.token_in")
        if tx.amount_in is None:
            out.append(f"{tx.tx_id}.amount_in")
        if tx.sender is None:
            out.append(f"{tx.tx_id}.sender")
        return out

    def eligible(tx: TransactionRecord, wanted_token_in: str) -> bool:
        if tx.sender is not None and victim.sender is not None and tx.sender == victim.sender:
            return False  # the user's own other trades are not an attack on the user
        return tx_token_in(tx, ctx.pool) in (wanted_token_in, None)

    fronts = [(pos - i, t) for i, t in enumerate(ordered[:pos]) if pos - i <= max_gap and eligible(t, v_token_in)]
    backs = [(i + 1, t) for i, t in enumerate(ordered[pos + 1:]) if i + 1 <= max_gap and eligible(t, v_token_out)]
    candidates = [
        Candidate(front_tx_id=f.tx_id, victim_tx_id=victim.tx_id, back_tx_id=b.tx_id, gap_front=gf, gap_back=gb,
                  missing_fields=leg_missing(f) + leg_missing(b))
        for gf, f in fronts for gb, b in backs
    ]
    candidates.sort(key=lambda c: (len(c.missing_fields), c.gap_front + c.gap_back, c.front_tx_id, c.back_tx_id))
    return CandidateSearch(
        ordering_basis=basis, ordered_tx_ids=ids, candidates=candidates[:MAX_CANDIDATES],
        lone_front_like_tx_ids=[t.tx_id for _, t in fronts] if not backs else [],
        lone_back_like_tx_ids=[t.tx_id for _, t in backs] if not fronts else [],
        other_pool_tx_count=others, missing_fields=missing,
    )
