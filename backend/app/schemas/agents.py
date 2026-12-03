"""Typed inputs/outputs of the four agents."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .core import Model, SignedAmount, TokenAmount

RiskCategory = Literal["Low", "Medium", "High", "Uncertain"]
OrderingBasis = Literal["sequence_index", "assumed_fee_priority", "unavailable"]
LegLinkage = Literal["same_sender", "known_link", "unlinked", "unknown", "victim_own_trades", "not_applicable"]
ProfitStatus = Literal["known", "partial_before_gas", "unknown", "not_applicable"]


class Evidence(Model):
    """One observation used by an agent. ``contribution`` is what it added to the agent score."""

    code: str
    description: str
    weight: float = Field(ge=0, le=1, description="Maximum contribution of this feature to the agent score")
    contribution: float = Field(ge=0, le=1)
    data: dict[str, Any] = Field(default_factory=dict)


class Candidate(Model):
    """A front-leg / victim / back-leg triple found purely from ordering and direction."""

    front_tx_id: str
    victim_tx_id: str
    back_tx_id: str
    gap_front: int = Field(ge=1, description="Ordering distance front -> victim (1 == adjacent)")
    gap_back: int = Field(ge=1)
    missing_fields: list[str] = Field(default_factory=list)


class CandidateSearch(Model):
    """Shared pre-processing consumed by the three evidence agents."""

    ordering_basis: OrderingBasis
    ordered_tx_ids: list[str]
    candidates: list[Candidate]
    lone_front_like_tx_ids: list[str] = Field(default_factory=list)
    lone_back_like_tx_ids: list[str] = Field(default_factory=list)
    other_pool_tx_count: int = 0
    missing_fields: list[str] = Field(default_factory=list)


class TimingReport(Model):
    agent: Literal["timing"] = "timing"
    agent_version: str
    temporal_pattern_found: bool | None = Field(description="None when ordering could not be established")
    partial_pattern: bool = False
    candidate_tx_ids: list[str] = Field(default_factory=list)
    ordering_basis: OrderingBasis
    temporal_score: float = Field(ge=0, le=1)
    evidence: list[Evidence] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    explanation: list[str] = Field(default_factory=list)


class GraphReport(Model):
    agent: Literal["graph"] = "graph"
    agent_version: str
    graph_score: float = Field(ge=0, le=1)
    leg_linkage: LegLinkage
    related_entity_ids: list[str] = Field(default_factory=list)
    repeated_pattern_count: int = 0
    node_count: int = 0
    edge_count: int = 0
    evidence: list[Evidence] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    uncertainty: list[str] = Field(default_factory=list)
    explanation: list[str] = Field(default_factory=list)


class EconomicReport(Model):
    agent: Literal["economic"] = "economic"
    agent_version: str
    economic_score: float = Field(ge=0, le=1)
    numeraire: str | None = Field(description="Token in which attacker profit is expressed (victim token_in)")
    victim_quote_now: TokenAmount | None = Field(default=None, description="Victim output at current reserves, no pending trades")
    victim_out_without_candidate: TokenAmount | None = None
    victim_out_expected: TokenAmount | None = Field(default=None, description="Victim output if the observed sequence executes in order")
    victim_loss_estimate: SignedAmount | None = Field(default=None, description="token_out base units attributable to the candidate legs")
    victim_loss_bps: int | None = None
    pending_degradation_bps: int | None = Field(default=None, description="Shortfall vs quote_now caused by all observed preceding trades")
    own_price_impact_bps: int | None = None
    attacker_gross_profit_estimate: SignedAmount | None = Field(default=None, description="After pool fees, before gas, numeraire base units")
    attacker_gas_cost_estimate: TokenAmount | None = None
    attacker_net_profit_estimate: SignedAmount | None = None
    profit_status: ProfitStatus = "not_applicable"
    attacker_profitable: bool | None = None
    round_trip_match: bool | None = None
    calculation_trace: list[dict[str, Any]] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    explanation: list[str] = Field(default_factory=list)


class Recommendation(Model):
    """Suggested settings. The user may accept, edit or ignore them."""

    quoted_amount_out: TokenAmount
    user_tolerance_bps: int
    applied_tolerance_bps: int
    min_amount_out: TokenAmount
    deadline_seconds: int
    deadline_timestamp: int | None = None
    rationale: list[str]


class RiskAssessment(Model):
    scenario_id: str | None
    victim_tx_id: str
    risk_score: float = Field(ge=0, le=1, description="Heuristic evidence score. NOT a calibrated probability.")
    score_is_probability: Literal[False] = False
    risk_category: RiskCategory
    candidate_sandwich: bool | None = Field(description="None when evidence is insufficient")
    confidence_label: Literal["high", "moderate", "low"]
    candidate: Candidate | None = None
    candidates_considered: int = 0
    weights: dict[str, float]
    thresholds: dict[str, float]
    enabled_agents: list[str]
    rules_fired: list[str]
    timing_evidence: TimingReport | None
    graph_evidence: GraphReport | None
    economic_evidence: EconomicReport | None
    missing_data: list[str]
    explanation: list[str]
    recommendation: Recommendation | None
    model_version: str
    rule_version: str
    disclaimer: str
