"""Experiment record: one scenario analysed once and executed in the three paired modes."""
from __future__ import annotations

from pydantic import Field

from .agents import RiskAssessment
from .core import SCHEMA_VERSION, Model, TokenAmount
from .scenario import ModeOutcome


class ExperimentRecord(Model):
    schema_version: str = SCHEMA_VERSION
    experiment_id: str
    created_at: str
    scenario_id: str
    family: str
    variant: str
    split: str | None
    seed: int
    generator_version: str
    model_version: str
    rule_version: str
    enabled_agents: list[str]
    use_rules: bool
    # ground truth
    is_sandwich_attack: bool
    attacker_controlled_legs: bool
    # prediction
    risk_category: str
    risk_score: float
    candidate_sandwich: bool | None
    predicted_positive: bool = Field(description="candidate_sandwich is True; Uncertain counts as not flagged")
    rules_fired: list[str]
    timing_score: float | None
    graph_score: float | None
    economic_score: float | None
    missing_data: list[str]
    analysis_latency_ms: float
    # paired execution
    user_tolerance_bps: int
    victim_quote: TokenAmount
    agent_recommendation_available: bool
    user_edited_recommendation: bool = False
    outcomes: dict[str, ModeOutcome]
    assessment: RiskAssessment | None = None
