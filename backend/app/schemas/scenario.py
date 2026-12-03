"""Scenario, ground truth and execution-outcome models."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from .core import SCHEMA_VERSION, AnalysisContext, Model, PoolState, SignedAmount, TokenAmount, TransactionRecord, WalletLink

ScenarioFamily = Literal[
    "normal_swap",
    "high_fee_normal",
    "profitable_sandwich",
    "protected_victim",
    "tolerance_aware_sandwich",
    "unprofitable_attack_like",
    "multi_wallet_linked",
    "multi_wallet_unlinked",
    "coincidental_trades",
    "incomplete_observation",
]
FAMILIES: tuple[str, ...] = ScenarioFamily.__args__  # type: ignore[attr-defined]

ProtectionMode = Literal["baseline", "fixed", "agent_assisted"]
MODES: tuple[str, ...] = ProtectionMode.__args__  # type: ignore[attr-defined]


class GroundTruth(Model):
    """Known only to the scenario generator and the evaluator; never given to agents."""

    is_sandwich_attack: bool = Field(
        description="True iff attacker-controlled legs surround the victim AND true attacker net profit > 0 when the victim is unprotected"
    )
    attacker_controlled_legs: bool
    variant: str
    victim_tx_id: str
    front_tx_id: str | None = None
    back_tx_id: str | None = None
    attacker_wallets: list[str] = Field(default_factory=list)
    true_wallet_links: list[WalletLink] = Field(default_factory=list)
    links_disclosed_to_observer: bool = False
    numeraire: str
    attacker_true_gas_cost_per_tx: TokenAmount
    attacker_true_net_profit_unprotected: SignedAmount | None = None
    victim_out_no_attack: TokenAmount
    victim_out_unprotected: TokenAmount
    dropped_tx_ids: list[str] = Field(default_factory=list)
    nulled_fields: list[str] = Field(default_factory=list)


class Scenario(Model):
    schema_version: str = SCHEMA_VERSION
    generator_version: str
    scenario_id: str
    family: ScenarioFamily
    seed: int
    index: int
    split: str | None = None
    description: str
    pool: PoolState = Field(description="True initial pool state")
    sequence: list[TransactionRecord] = Field(description="True execution order, all fields present")
    observation: AnalysisContext = Field(description="What the agents are allowed to see")
    ground_truth: GroundTruth
    user_tolerance_bps: int = Field(description="The user's own fixed tolerance (mode B)")
    user_deadline_seconds: int = 300
    block_timestamp: int = Field(description="Simulated inclusion time, unix seconds")


class ModeOutcome(Model):
    """Outcome of executing one scenario in one protection mode. Derived from the simulator only."""

    mode: ProtectionMode
    via_guard: bool
    min_amount_out: TokenAmount
    deadline_timestamp: int | None
    applied_tolerance_bps: int | None
    victim_status: Literal["success", "reverted"]
    revert_reason: str | None
    victim_amount_in: TokenAmount
    victim_quote_at_submission: TokenAmount
    victim_actual_out: TokenAmount
    victim_out_no_attack: TokenAmount
    victim_loss: SignedAmount = Field(description="no-attack output minus actual output; 0 when the swap reverted (input kept)")
    victim_loss_bps: int
    attacker_net_profit: SignedAmount | None = Field(description="True attacker PnL in this mode, numeraire base units, after gas")
    final_reserve0: TokenAmount
    final_reserve1: TokenAmount
