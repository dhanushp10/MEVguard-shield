"""Request/response models of the HTTP API."""
from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .core import AnalysisContext, Model, TokenAmount
from .scenario import ProtectionMode, ScenarioFamily


class ScenarioCreateRequest(Model):
    family: ScenarioFamily
    seed: int = Field(default=1, ge=0, le=2**31 - 1)
    index: int = Field(default=0, ge=0, le=9999)
    overrides: dict[str, int] | None = Field(default=None, description="reserve0, reserve1, fee_bps, victim_fraction_bps, front_fraction_bps, user_tolerance_bps")


class QuoteResponse(Model):
    pool_id: str
    reserves_source: Literal["registered_pool", "query_parameters"]
    token_in: str
    token_out: str
    amount_in: TokenAmount
    reserve_in: TokenAmount
    reserve_out: TokenAmount
    fee_bps: int
    expected_amount_out: TokenAmount
    price_impact_bps_estimate: int = Field(description="Off-chain estimate vs the pool's own spot price; display only, not enforced on-chain")
    tolerance_bps: int
    min_amount_out_at_tolerance: TokenAmount
    formula: str


class AnalyzeRequest(Model):
    scenario_id: str | None = Field(default=None, description="Analyse the stored observation of this scenario")
    context: AnalysisContext | None = Field(default=None, description="Or supply the victim context and observable transactions")
    enabled_agents: list[Literal["timing", "graph", "economic"]] | None = None
    use_rules: bool = True

    @model_validator(mode="after")
    def _exactly_one(self):
        if (self.scenario_id is None) == (self.context is None):
            raise ValueError("provide exactly one of scenario_id or context")
        return self


class ExperimentRunRequest(Model):
    scenario_id: str
    modes: list[ProtectionMode] = Field(default_factory=lambda: ["baseline", "fixed", "agent_assisted"], min_length=1)
    fixed_tolerance_bps: int | None = Field(default=None, ge=0, le=5000)
    edited_min_amount_out: TokenAmount | None = Field(default=None, description="The user's edit of the recommended minimum (mode C)")
    edited_deadline_seconds: int | None = Field(default=None, ge=1, le=86_400)
