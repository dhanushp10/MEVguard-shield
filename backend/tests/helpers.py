"""Hand-built contexts for agent tests (independent of the scenario generator)."""
from app.schemas.core import AnalysisContext, PoolState, TransactionRecord, WalletLink
from app.simulator.amm import ONE_TOKEN, get_amount_out

POOL_ID = "pool-1"
R0 = R1 = 1_000_000 * ONE_TOKEN
FEE = 30
VICTIM, ATTACKER, ATTACKER2, OTHER = "0xvictim", "0xattacker", "0xattacker2", "0xother"


def tx(tx_id, sender, token_in, amount_tokens, seq, *, fee=3, seen=1_000, **extra):
    token_out = "TKB" if token_in == "TKA" else "TKA"
    amount = amount_tokens if isinstance(amount_tokens, int) and amount_tokens > 10**12 else int(amount_tokens * ONE_TOKEN)
    base = dict(tx_id=tx_id, sender=sender, recipient=sender, router_or_pool=POOL_ID, token_in=token_in, token_out=token_out,
                direction="token0_to_token1" if token_in == "TKA" else "token1_to_token0", amount_in=amount,
                sequence_index=seq, observed_at=seen, priority_fee=fee, status="pending")
    base.update(extra)
    return TransactionRecord(**base)


def context(transactions, *, victim_id="victim", links=(), visibility="complete", gas=ONE_TOKEN // 10, tolerance=100,
            pool=None, **extra):
    pool = pool or PoolState(pool_id=POOL_ID, token0="TKA", token1="TKB", reserve0=R0, reserve1=R1, fee_bps=FEE)
    return AnalysisContext(pool=pool, victim_tx_id=victim_id, transactions=list(transactions),
                           known_wallet_links=[WalletLink(wallet_a=a, wallet_b=b, source="scenario_ground_truth") for a, b in links],
                           visibility=visibility, gas_cost_per_tx_estimate=gas, user_tolerance_bps=tolerance, **extra)


def sandwich(front_tokens=20_000, victim_tokens=10_000, back_sender=ATTACKER, **ctx_kwargs):
    """Front buy, victim buy, back sells exactly what the front leg bought."""
    bought = get_amount_out(int(front_tokens * ONE_TOKEN), R0, R1, FEE)
    txs = [tx("front", ATTACKER, "TKA", front_tokens, 0, fee=9, seen=1_200),
           tx("victim", VICTIM, "TKA", victim_tokens, 1, fee=3, seen=1_000),
           tx("back", back_sender, "TKB", bought, 2, fee=2, seen=1_350)]
    return context(txs, **ctx_kwargs)


def lone_victim(**ctx_kwargs):
    return context([tx("victim", VICTIM, "TKA", 10_000, 0)], **ctx_kwargs)
