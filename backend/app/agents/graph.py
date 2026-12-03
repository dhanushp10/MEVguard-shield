"""Agent 2 - Graph (NetworkX).

Builds a typed multigraph of the observation:

* nodes: ``wallet:<addr>``, ``tx:<id>``, ``pool:<id>``, ``token:<symbol>``
* edges: ``sent`` (wallet->tx), ``interacts_with`` (tx->pool),
  ``swaps_in`` / ``swaps_out`` (tx->token), ``precedes`` (tx->tx along the
  resolved ordering), ``known_link`` (wallet<->wallet, **only** from
  linkage supplied by the data source).

Score for a candidate triple (weights sum to 1.0):

=================  ======  ==============================================
feature            weight  credit
=================  ======  ==============================================
same_pool           0.15   all three transactions touch the same pool node
same_pair           0.15   legs and victim swap the same two token nodes
leg_linkage         0.45   same wallet sent both legs (0.45) or a supplied
                           ground-truth link joins the two senders (0.40)
repeated_pattern    0.25   the same wallet set surrounds another wallet's
                           swap elsewhere in the observed history
=================  ======  ==============================================

Using the same pool is never treated as evidence of common ownership:
two different senders without a supplied link get 0 for ``leg_linkage``
and the report says so.
"""
from __future__ import annotations

import networkx as nx

from ..schemas.agents import Candidate, CandidateSearch, Evidence, GraphReport
from ..schemas.core import AnalysisContext
from .candidates import tx_token_in

AGENT_VERSION = "graph-1.0.0"
W_POOL, W_PAIR, W_LINK_SAME, W_LINK_KNOWN, W_REPEAT = 0.15, 0.15, 0.45, 0.40, 0.25


def build_graph(ctx: AnalysisContext, search: CandidateSearch) -> nx.MultiDiGraph:
    g = nx.MultiDiGraph()
    g.add_node(f"pool:{ctx.pool.pool_id}", kind="pool")
    for token in (ctx.pool.token0, ctx.pool.token1):
        g.add_node(f"token:{token}", kind="token")
    order = {tx_id: i for i, tx_id in enumerate(search.ordered_tx_ids)}
    for tx in ctx.transactions:
        node = f"tx:{tx.tx_id}"
        g.add_node(node, kind="transaction", order=order.get(tx.tx_id))
        if tx.sender is not None:
            g.add_node(f"wallet:{tx.sender}", kind="wallet")
            g.add_edge(f"wallet:{tx.sender}", node, key="sent", kind="sent")
        if tx.router_or_pool is not None:
            g.add_node(f"pool:{tx.router_or_pool}", kind="pool")
            g.add_edge(node, f"pool:{tx.router_or_pool}", key="interacts_with", kind="interacts_with")
        t_in = tx_token_in(tx, ctx.pool)
        if t_in is not None:
            t_out = tx.token_out or (ctx.pool.token1 if t_in == ctx.pool.token0 else ctx.pool.token0)
            g.add_node(f"token:{t_in}", kind="token")
            g.add_node(f"token:{t_out}", kind="token")
            g.add_edge(node, f"token:{t_in}", key="swaps_in", kind="swaps_in")
            g.add_edge(node, f"token:{t_out}", key="swaps_out", kind="swaps_out")
    for a, b in zip(search.ordered_tx_ids, search.ordered_tx_ids[1:]):
        g.add_edge(f"tx:{a}", f"tx:{b}", key="precedes", kind="precedes")
    for link in ctx.known_wallet_links:
        for a, b in ((link.wallet_a, link.wallet_b), (link.wallet_b, link.wallet_a)):
            g.add_node(f"wallet:{a}", kind="wallet")
            g.add_node(f"wallet:{b}", kind="wallet")
            g.add_edge(f"wallet:{a}", f"wallet:{b}", key="known_link", kind="known_link", source=link.source)
    return g


def _neighbours(g: nx.MultiDiGraph, node: str, kind: str, incoming: bool = False) -> set[str]:
    edges = g.in_edges(node, data=True) if incoming else g.out_edges(node, data=True)
    return {(u if incoming else v) for u, v, d in edges if d.get("kind") == kind}


def _sender(g: nx.MultiDiGraph, tx_id: str) -> str | None:
    senders = _neighbours(g, f"tx:{tx_id}", "sent", incoming=True)
    return next(iter(senders)) if senders else None


def _count_repeats(g: nx.MultiDiGraph, wallets: set[str], exclude: set[str]) -> int:
    """Other (buy, third-party swap, sell) triples by ``wallets`` in the ordered history."""
    ordered = sorted((d["order"], n) for n, d in g.nodes(data=True) if d.get("kind") == "transaction" and d.get("order") is not None)
    nodes = [n for _, n in ordered]
    count = 0
    for i, a in enumerate(nodes):
        if a in exclude or _sender(g, a[3:]) not in wallets:
            continue
        a_in = _neighbours(g, a, "swaps_in")
        for j in range(i + 2, min(i + 6, len(nodes))):
            b = nodes[j]
            if b in exclude or _sender(g, b[3:]) not in wallets:
                continue
            if not a_in or a_in != _neighbours(g, b, "swaps_out"):
                continue
            between = [m for m in nodes[i + 1:j] if _sender(g, m[3:]) not in wallets and _neighbours(g, m, "swaps_in") == a_in]
            if between and _neighbours(g, a, "interacts_with") == _neighbours(g, b, "interacts_with"):
                count += 1
                break
    return count


def run_graph_agent(ctx: AnalysisContext, search: CandidateSearch, candidate: Candidate | None) -> GraphReport:
    g = build_graph(ctx, search)
    stats = {"node_count": g.number_of_nodes(), "edge_count": g.number_of_edges()}
    if candidate is None:
        return GraphReport(agent_version=AGENT_VERSION, graph_score=0.0, leg_linkage="not_applicable", **stats,
                           explanation=["No candidate triple to relate; the graph holds "
                                        f"{stats['node_count']} nodes and {stats['edge_count']} edges."])
    f, v, b = (f"tx:{x}" for x in (candidate.front_tx_id, candidate.victim_tx_id, candidate.back_tx_id))
    evidence, missing, uncertainty, explanation = [], [], [], []

    pools = [_neighbours(g, n, "interacts_with") for n in (f, v, b)]
    if all(pools) and pools[0] == pools[1] == pools[2]:
        pool_c, desc = W_POOL, f"All three transactions interact with {sorted(pools[0])[0]}"
    else:
        pool_c, desc = 0.0, "Pool reference missing or different for at least one transaction"
        missing += [f"{n[3:]}.router_or_pool" for n, p in zip((f, v, b), pools) if not p]
    evidence.append(Evidence(code="same_pool", description=desc, weight=W_POOL, contribution=pool_c))

    pairs = [_neighbours(g, n, "swaps_in") | _neighbours(g, n, "swaps_out") for n in (f, v, b)]
    if all(len(p) == 2 for p in pairs) and pairs[0] == pairs[1] == pairs[2]:
        pair_c, desc = W_PAIR, f"All three swap the pair {'/'.join(sorted(t[6:] for t in pairs[0]))}"
    else:
        pair_c, desc = 0.0, "Token pair unknown or different for at least one transaction"
    evidence.append(Evidence(code="same_pair", description=desc, weight=W_PAIR, contribution=pair_c))

    sf, sb, sv = _sender(g, candidate.front_tx_id), _sender(g, candidate.back_tx_id), _sender(g, candidate.victim_tx_id)
    wallets: set[str] = {w for w in (sf, sb) if w}
    link_c = 0.0
    if sf is None or sb is None:
        linkage = "unknown"
        missing += [f"{tx}.sender" for tx, s in ((candidate.front_tx_id, sf), (candidate.back_tx_id, sb)) if s is None]
        desc = "Sender of at least one leg is unknown; wallet relationship cannot be assessed"
        uncertainty.append("Leg sender missing: the legs may or may not be controlled by one party.")
    elif sv in (sf, sb):
        linkage, desc = "victim_own_trades", "A leg was sent by the victim wallet itself"
    elif sf == sb:
        linkage, link_c = "same_sender", W_LINK_SAME
        desc = f"Both legs were sent by the same wallet {sf[7:]}"
    elif g.has_edge(sf, sb, key="known_link"):
        linkage, link_c = "known_link", W_LINK_KNOWN
        source = g.get_edge_data(sf, sb, key="known_link").get("source")
        desc = f"Legs sent by different wallets joined by a supplied linkage (source: {source})"
        uncertainty.append("Linkage is taken from the data source as given; it is not inferred or verified by this agent.")
    else:
        linkage = "unlinked"
        desc = ("Legs were sent by two different wallets with no supplied linkage. Using the same pool is NOT "
                "treated as evidence of common ownership.")
        uncertainty.append("Cannot distinguish a coordinated multi-wallet attack from two independent traders.")
    evidence.append(Evidence(code="leg_linkage", description=desc, weight=W_LINK_SAME, contribution=link_c,
                             data={"front_sender": sf and sf[7:], "back_sender": sb and sb[7:], "linkage": linkage}))

    repeats = _count_repeats(g, wallets, {f, b}) if linkage in ("same_sender", "known_link") else 0
    rep_c = W_REPEAT if repeats else 0.0
    evidence.append(Evidence(code="repeated_pattern", weight=W_REPEAT, contribution=rep_c, data={"count": repeats},
                             description=(f"The same wallet(s) surround {repeats} other swap(s) in the observed history" if repeats
                                          else "No repeated surround pattern by these wallet(s) in the observed history")))

    score = round(min(1.0, pool_c + pair_c + link_c + rep_c), 6)
    related = sorted({f, v, b, *wallets, *(pools[0] if pools[0] else set()), *pairs[1]} - {None})
    explanation.append(f"Wallet relationship between the two legs: {linkage.replace('_', ' ')}.")
    explanation += [e.description for e in evidence if e.contribution > 0 and e.code != "leg_linkage"]
    return GraphReport(agent_version=AGENT_VERSION, graph_score=score, leg_linkage=linkage, related_entity_ids=related,
                       repeated_pattern_count=repeats, evidence=evidence, missing_fields=sorted(set(missing)),
                       uncertainty=uncertainty, explanation=explanation, **stats)
