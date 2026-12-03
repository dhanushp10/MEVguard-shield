"""Agent 4 - Risk / Decision: transparent evidence fusion.

``risk_score`` is a **heuristic evidence score** in [0, 1]::

    risk_score = sum(w_i * score_i) / sum(w_i)   over the enabled agents

It is not a calibrated probability and is never described as one.

Rule table (first matching rule decides; ``rules-1.0.0``)
---------------------------------------------------------
R1_CRITICAL_MISSING    pool state, victim amount, ordering or a candidate
                       leg's direction/amount/sender is missing
                       -> Uncertain
R2_PARTIAL_VISIBILITY  the source declared partial visibility and only
                       one side of a possible pattern was observed
                       -> Uncertain (with nothing around the swap the
                       result is Low with reduced confidence and a caveat)
R3_NO_PATTERN          no front/back pair surrounds the victim -> Low
R4_UNLINKED_LEGS       pattern present but the legs come from two
                       wallets with no supplied link: Uncertain if the
                       economics look like a round-trip sandwich
                       (timing and economics disagree with the graph),
                       otherwise Low
R5_UNPROFITABLE        attacker round trip not profitable after modelled
                       costs -> Low (fails the operational definition)
R6_THRESHOLDS          score >= high -> High; >= medium -> Medium; else Low

``candidate_sandwich`` is True for High/Medium, False for Low and None
for Uncertain. Rules that need a disabled agent are skipped, and with
``use_rules=False`` only R6 applies - both exist for ablation.

Recommendation: ``min_amount_out = floor(quote_now * (10000 - t) / 10000)``
where ``t = max(min_tolerance, user_tolerance // divisor[category])`` and
never exceeds the user's own tolerance. Everything derives from the
quote, the pool state and the user's tolerance; nothing is invented. The
recommendation is advice for the user: this module has no path to the
chain.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..schemas.agents import (Candidate, CandidateSearch, EconomicReport, GraphReport, Recommendation, RiskAssessment,
                              TimingReport)
from ..schemas.core import AnalysisContext
from ..simulator.amm import format_units as fmt, min_out_for_tolerance

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "fusion_config.json"
ALL_AGENTS = ("timing", "graph", "economic")
DISCLAIMER = ("Heuristic evidence score from a student research prototype. Not a calibrated probability, not a "
              "guarantee against MEV, and based only on the observations supplied.")


@dataclass(frozen=True)
class FusionConfig:
    model_version: str
    rule_version: str
    weights: dict[str, float]
    medium_threshold: float
    high_threshold: float
    tolerance_divisor: dict[str, int]
    min_tolerance_bps: int
    deadline_cap_seconds: dict[str, int]
    enabled_agents: tuple[str, ...] = ALL_AGENTS
    use_rules: bool = True
    provenance: str = ""
    extra: dict = field(default_factory=dict)

    def with_ablation(self, enabled_agents: tuple[str, ...], use_rules: bool) -> "FusionConfig":
        unknown = set(enabled_agents) - set(ALL_AGENTS)
        if unknown or not enabled_agents:
            raise ValueError(f"enabled_agents must be a non-empty subset of {ALL_AGENTS}")
        return replace(self, enabled_agents=tuple(enabled_agents), use_rules=use_rules)


def load_config(path: Path | str = CONFIG_PATH) -> FusionConfig:
    raw = json.loads(Path(path).read_text())
    weights = {k: float(v) for k, v in raw["weights"].items()}
    if set(weights) != set(ALL_AGENTS) or any(w < 0 for w in weights.values()) or abs(sum(weights.values()) - 1) > 1e-9:
        raise ValueError("weights must cover timing/graph/economic, be non-negative and sum to 1")
    medium, high = float(raw["thresholds"]["medium"]), float(raw["thresholds"]["high"])
    if not 0 < medium <= high <= 1:
        raise ValueError("thresholds must satisfy 0 < medium <= high <= 1")
    rec = raw["recommendation"]
    return FusionConfig(model_version=raw["model_version"], rule_version=raw["rule_version"], weights=weights,
                        medium_threshold=medium, high_threshold=high, tolerance_divisor=dict(rec["tolerance_divisor"]),
                        min_tolerance_bps=int(rec["min_tolerance_bps"]), deadline_cap_seconds=dict(rec["deadline_cap_seconds"]),
                        provenance=raw.get("provenance", ""))


def weighted_score(scores: dict[str, float], config: FusionConfig) -> float:
    total = sum(config.weights[a] for a in config.enabled_agents)
    return round(sum(config.weights[a] * scores[a] for a in config.enabled_agents) / total, 6)


def fuse(ctx: AnalysisContext, search: CandidateSearch, candidate: Candidate | None, timing: TimingReport,
         graph: GraphReport, economic: EconomicReport, config: FusionConfig, candidates_considered: int = 0) -> RiskAssessment:
    on = set(config.enabled_agents)
    scores = {"timing": timing.temporal_score, "graph": graph.graph_score, "economic": economic.economic_score}
    score = weighted_score(scores, config)
    explanation: list[str] = []
    rules: list[str] = []

    # ---- missing data ---------------------------------------------------
    missing = set()
    if "timing" in on:
        missing |= set(timing.missing_fields)
    if "graph" in on:
        missing |= set(graph.missing_fields)
    if "economic" in on:
        missing |= set(economic.missing_fields)
    critical: list[str] = []
    if not ctx.pool.is_complete:
        critical.append("pool reserves/fee")
    victim = ctx.victim()
    if victim.amount_in is None or (victim.token_in is None and victim.direction is None):
        critical.append("victim amount or direction")
    if search.ordering_basis == "unavailable" and search.other_pool_tx_count > 0:
        critical.append("transaction ordering")
    if candidate is not None and candidate.missing_fields:
        critical.append("candidate leg fields: " + ", ".join(candidate.missing_fields))
    missing |= set(candidate.missing_fields) if candidate else set()

    full_pattern = candidate is not None and timing.temporal_pattern_found is True
    category: str
    flag: bool | None

    def by_threshold() -> tuple[str, bool]:
        if score >= config.high_threshold:
            return "High", True
        if score >= config.medium_threshold:
            return "Medium", True
        return "Low", False

    if not config.use_rules:
        rules.append("R6_THRESHOLDS")
        category, flag = by_threshold()
        explanation.append(f"Rules disabled (ablation): category from the weighted score {score:.3f} only.")
    elif critical:
        rules.append("R1_CRITICAL_MISSING")
        category, flag = "Uncertain", None
        explanation.append("Insufficient evidence: required data is missing (" + "; ".join(critical) + "). "
                           "A sandwich can be neither confirmed nor excluded.")
    elif ctx.visibility == "partial" and not full_pattern and "timing" in on and timing.partial_pattern:
        rules.append("R2_PARTIAL_VISIBILITY")
        category, flag = "Uncertain", None
        explanation.append("The observation source reports partial visibility and only one side of a possible sandwich "
                           "was seen; the other side may exist unseen, so the result is uncertain rather than low.")
    elif not full_pattern:
        rules.append("R3_NO_PATTERN")
        category, flag = "Low", False
        explanation.append("No buy -> victim -> sell pattern by other wallets surrounds this swap in the supplied observations.")
    elif "graph" in on and graph.leg_linkage == "unlinked":
        rules.append("R4_UNLINKED_LEGS")
        looks_like_round_trip = "economic" in on and economic.round_trip_match and economic.attacker_profitable is not False
        if looks_like_round_trip:
            category, flag = "Uncertain", None
            explanation.append("Agents disagree: timing and economics match a sandwich, but the two legs come from different "
                               "wallets with no known relationship. Pool co-use is not treated as common ownership.")
        else:
            category, flag = "Low", False
            explanation.append("The surrounding trades come from unrelated wallets and do not form a matching, profitable "
                               "round trip; treated as independent trading.")
    elif "economic" in on and economic.attacker_profitable is False:
        rules.append("R5_UNPROFITABLE")
        category, flag = "Low", False
        explanation.append("An attack-like ordering is present, but the round trip is not profitable after modelled costs, "
                           "so it does not meet the operational definition of a sandwich attack. Your output may still be reduced.")
    else:
        rules.append("R6_THRESHOLDS")
        category, flag = by_threshold()
        explanation.append(f"Weighted heuristic score {score:.3f} against thresholds medium {config.medium_threshold:.2f} / "
                           f"high {config.high_threshold:.2f} gives {category}.")

    # ---- evidence summary (built from the reports' own fields) -------------
    parts = ", ".join(f"{a} {scores[a]:.2f} x {config.weights[a]:.2f}" for a in config.enabled_agents)
    explanation.append(f"Score composition: {parts}; normalised over enabled agents = {score:.3f}.")
    if "timing" in on:
        explanation += [f"Timing: {line}" for line in timing.explanation]
    if "graph" in on:
        explanation += [f"Graph: {line}" for line in graph.explanation + graph.uncertainty]
    if "economic" in on:
        explanation += [f"Economic: {line}" for line in economic.explanation]
    if "economic" in on and economic.profit_status == "partial_before_gas" and economic.attacker_profitable is None:
        explanation.append("Attacker profit is partial (before gas) because no gas-cost estimate was supplied.")
    if ctx.visibility != "complete":
        explanation.append(f"Observation visibility is '{ctx.visibility}': transactions outside the supplied set cannot be assessed.")

    if category == "Uncertain":
        confidence = "low"
    elif missing or ctx.visibility != "complete" or search.ordering_basis != "sequence_index":
        confidence = "moderate"
    else:
        confidence = "high"

    return RiskAssessment(
        scenario_id=ctx.scenario_id, victim_tx_id=ctx.victim_tx_id, risk_score=score, risk_category=category,
        candidate_sandwich=flag, confidence_label=confidence, candidate=candidate, candidates_considered=candidates_considered,
        weights={a: config.weights[a] for a in config.enabled_agents},
        thresholds={"medium": config.medium_threshold, "high": config.high_threshold},
        enabled_agents=list(config.enabled_agents), rules_fired=rules,
        timing_evidence=timing if "timing" in on else None, graph_evidence=graph if "graph" in on else None,
        economic_evidence=economic if "economic" in on else None,
        missing_data=sorted(missing | set(critical)), explanation=explanation,
        recommendation=recommend(ctx, category, economic, config),
        model_version=config.model_version, rule_version=config.rule_version, disclaimer=DISCLAIMER,
    )


def recommend(ctx: AnalysisContext, category: str, economic: EconomicReport, config: FusionConfig) -> Recommendation | None:
    """Suggested min-out/deadline, or ``None`` when no quote can be computed."""
    quote = economic.victim_quote_now
    if quote is None:
        return None
    user_tol = ctx.user_tolerance_bps
    divisor = config.tolerance_divisor[category]
    applied = min(user_tol, max(config.min_tolerance_bps, user_tol // divisor))
    min_out = min_out_for_tolerance(quote, applied)
    cap = config.deadline_cap_seconds.get(category)
    deadline = min(ctx.user_deadline_seconds, cap) if cap else ctx.user_deadline_seconds
    rationale = [
        f"Quote at current pool reserves: {fmt(quote)} tokens ({quote} base units).",
        f"Your tolerance is {user_tol} bps; for a {category} assessment the suggestion uses {applied} bps "
        f"(max({config.min_tolerance_bps}, {user_tol} // {divisor}), never above your own tolerance).",
        f"min_amount_out = floor(quote x (10000 - {applied}) / 10000) = {fmt(min_out)} tokens ({min_out} base units).",
        f"Deadline: {deadline} s from submission" + (f" (capped at {cap} s for {category})." if cap and deadline == cap else " (your setting)."),
    ]
    expected = economic.victim_out_expected
    if expected is not None and expected < min_out:
        rationale.append(f"If the observed pending trades execute first you would receive about {fmt(expected)}, below this minimum: "
                         "the guarded swap would revert and you keep your input tokens (gas is still spent).")
    elif expected is not None and expected < quote:
        rationale.append(f"If the observed pending trades execute first you would receive about {fmt(expected)}, which still satisfies this minimum.")
    if category != "Low":
        rationale.append("A tighter minimum lowers the worst accepted price but makes a revert more likely if the price moves for ordinary reasons.")
    return Recommendation(
        quoted_amount_out=quote, user_tolerance_bps=user_tol, applied_tolerance_bps=applied, min_amount_out=min_out,
        deadline_seconds=deadline,
        deadline_timestamp=None if ctx.now_timestamp is None else ctx.now_timestamp + deadline, rationale=rationale,
    )
