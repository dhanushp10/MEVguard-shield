"""Shared data model: token amounts, transactions, pool state, analysis context.

Missing information is represented by ``None`` and is never guessed.
Token amounts are integers in base units; in JSON they are decimal-digit
strings so that values above 2**53 survive JavaScript clients.
"""
from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, PlainSerializer

SCHEMA_VERSION = "1.0.0"

_INT_RE = re.compile(r"^\d+$")


def _parse_amount(value):
    if isinstance(value, bool):
        raise ValueError("token amount must be an integer, not a boolean")
    if isinstance(value, int):
        if value < 0:
            raise ValueError("token amount must be non-negative")
        return value
    if isinstance(value, str) and _INT_RE.match(value.strip()):
        return int(value.strip())
    raise ValueError("token amount must be a non-negative integer or decimal-digit string (base units); floats are rejected")


def _parse_signed(value):
    if isinstance(value, bool):
        raise ValueError("value must be an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, str) and re.match(r"^-?\d+$", value.strip()):
        return int(value.strip())
    raise ValueError("value must be an integer or integer string")


TokenAmount = Annotated[int, BeforeValidator(_parse_amount), PlainSerializer(str, return_type=str, when_used="json")]
SignedAmount = Annotated[int, BeforeValidator(_parse_signed), PlainSerializer(str, return_type=str, when_used="json")]

Direction = Literal["token0_to_token1", "token1_to_token0"]
TxStatus = Literal["pending", "success", "reverted", "unknown"]
TxSource = Literal["synthetic", "local-evm", "imported"]
Visibility = Literal["complete", "partial", "unknown"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PoolState(Model):
    """Pool as known to the observer. Reserves may be unknown (``None``)."""

    pool_id: str = Field(min_length=1, max_length=128)
    token0: str = Field(min_length=1, max_length=64)
    token1: str = Field(min_length=1, max_length=64)
    reserve0: TokenAmount | None = None
    reserve1: TokenAmount | None = None
    fee_bps: int | None = Field(default=None, ge=0, le=1000)

    @property
    def is_complete(self) -> bool:
        return bool(self.reserve0) and bool(self.reserve1) and self.fee_bps is not None

    def direction_of(self, token_in: str | None) -> Direction | None:
        if token_in == self.token0:
            return "token0_to_token1"
        if token_in == self.token1:
            return "token1_to_token0"
        return None


class TransactionRecord(Model):
    """One swap observation. Fields that were not observed are ``None``."""

    tx_id: str = Field(min_length=1, max_length=128)
    scenario_id: str | None = None
    source: TxSource = "synthetic"
    status: TxStatus = "pending"
    # ordering / timing
    block_number: int | None = Field(default=None, ge=0)
    sequence_index: int | None = Field(default=None, ge=0, description="Position in the controlled ordering, if known")
    observed_at: int | None = Field(default=None, ge=0, description="Unix time in milliseconds when first observed")
    included_at: int | None = Field(default=None, ge=0, description="Unix time in milliseconds of inclusion")
    # parties
    sender: str | None = None
    recipient: str | None = None
    router_or_pool: str | None = None
    # swap
    token_in: str | None = None
    token_out: str | None = None
    direction: Direction | None = None
    amount_in: TokenAmount | None = None
    min_amount_out: TokenAmount | None = None
    actual_amount_out: TokenAmount | None = Field(default=None, description="Post-execution only")
    # fee metadata (context only; never attack evidence on its own)
    gas_limit: int | None = Field(default=None, ge=0)
    priority_fee: int | None = Field(default=None, ge=0, description="gas price or priority fee, simulator units (gwei)")
    nonce: int | None = Field(default=None, ge=0)
    # post-execution pool state (reserve of token_in / token_out)
    reserve_in_before: TokenAmount | None = None
    reserve_out_before: TokenAmount | None = None
    reserve_in_after: TokenAmount | None = None
    reserve_out_after: TokenAmount | None = None


class WalletLink(Model):
    """A wallet relationship supplied as ground truth by the data source.

    The agents never derive such a link from pool co-usage.
    """

    wallet_a: str
    wallet_b: str
    source: str = Field(description="Where the linkage claim comes from, e.g. 'scenario_ground_truth'")


class AnalysisContext(Model):
    """Everything the agents may look at for one victim swap (pre-execution)."""

    schema_version: str = SCHEMA_VERSION
    scenario_id: str | None = None
    pool: PoolState
    victim_tx_id: str
    transactions: list[TransactionRecord] = Field(max_length=500)
    known_wallet_links: list[WalletLink] = Field(default_factory=list, max_length=200)
    visibility: Visibility = Field(
        default="unknown",
        description="Declared by the observation source: 'complete' only in a controlled environment",
    )
    user_tolerance_bps: int = Field(default=50, ge=0, le=5000, description="User's slippage tolerance")
    user_deadline_seconds: int = Field(default=300, ge=1, le=86_400)
    now_timestamp: int | None = Field(default=None, ge=0, description="Unix seconds; used only to print an absolute deadline")
    gas_cost_per_tx_estimate: TokenAmount | None = Field(
        default=None,
        description="Analyst's estimate of one attacker transaction's gas cost, in victim token_in base units",
    )

    def victim(self) -> TransactionRecord | None:
        for tx in self.transactions:
            if tx.tx_id == self.victim_tx_id:
                return tx
        return None
