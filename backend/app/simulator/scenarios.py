"""Deterministic labelled scenario generator.

Every scenario is a pure function of ``(family, seed, index, overrides)``.
Labels are *derived* from simulating the generated sequence on the AMM
(e.g. "profitable" means the simulated true attacker PnL is > 0); draws
that do not satisfy the family's definition are rejected and redrawn with
a deterministic attempt counter.

Simulator assumptions (not properties of Ethereum):
* the ordering in ``sequence`` is complete and controlled by the experiment;
* gas cost is expressed in the numeraire token via a simulated conversion;
* the attacker does not adapt to the victim's protection setting.
"""
from __future__ import annotations

import hashlib
import random
from typing import Any

from ..schemas.core import AnalysisContext, PoolState, TransactionRecord, WalletLink
from ..schemas.scenario import FAMILIES, GroundTruth, Scenario
from .amm import BPS_DENOMINATOR, ONE_TOKEN, get_amount_out, min_out_for_tolerance
from .executor import attacker_pnl, run_sequence

GENERATOR_VERSION = "1.0.0"
TOKEN0, TOKEN1 = "TKA", "TKB"
BASE_TIME_MS = 1_750_000_000_000
ALLOWED_OVERRIDES = {"reserve0", "reserve1", "fee_bps", "victim_fraction_bps", "front_fraction_bps", "user_tolerance_bps"}

FAMILY_DESCRIPTIONS = {
    "normal_swap": "Ordinary swap; zero to two unrelated background trades; no attacker.",
    "high_fee_normal": "Legitimate swap paying a very high priority fee; odd indices add an unrelated same-direction trade ahead of it. No sandwich.",
    "profitable_sandwich": "One wallet buys before and sells after the victim swap in the same pool with positive true net profit.",
    "protected_victim": "Profitable sandwich pressure against a victim whose own tolerance is tight enough to revert.",
    "tolerance_aware_sandwich": "Profitable sandwich whose front leg is sized (binary search) so the victim's output lands just inside the victim's own tolerance; a fixed tolerance therefore does not revert it.",
    "unprofitable_attack_like": "Same-wallet buy/sell around the victim, but true attacker net profit <= 0 (fee- or gas-dominated). Hard negative.",
    "multi_wallet_linked": "Attacker legs sent by two wallets; the scenario discloses the linkage as ground truth to the observer.",
    "multi_wallet_unlinked": "Attacker legs sent by two wallets; linkage exists but is NOT disclosed. Hard positive.",
    "coincidental_trades": "Two independent wallets happen to buy before and sell after the victim with unrelated sizes. Hard negative.",
    "incomplete_observation": "An underlying attack or benign case with a transaction or fields removed from the observation.",
}

INCOMPLETE_VARIANTS = (
    ("attack", "drop_back_leg"),
    ("attack", "null_front_amount"),
    ("attack", "null_ordering"),
    ("benign", "null_pool_reserves"),
    ("attack", "null_back_sender"),
    ("benign_lone", "null_lone_direction"),
)


def _addr(*parts: str) -> str:
    return "0x" + hashlib.sha256("|".join(parts).encode()).hexdigest()[:40]


def scenario_id_for(family: str, seed: int, index: int) -> str:
    return f"{family}-s{seed}-{index:03d}"


def generate_scenario(family: str, seed: int, index: int = 0, overrides: dict[str, Any] | None = None,
                      split: str | None = None) -> Scenario:
    if family not in FAMILIES:
        raise ValueError(f"unknown scenario family {family!r}; choose one of {FAMILIES}")
    overrides = dict(overrides or {})
    unknown = set(overrides) - ALLOWED_OVERRIDES
    if unknown:
        raise ValueError(f"unsupported overrides: {sorted(unknown)}")
    for attempt in range(2000):
        rng = random.Random(f"{GENERATOR_VERSION}|{family}|{seed}|{index}|{attempt}")
        scenario = _attempt(family, seed, index, rng, overrides, split)
        if scenario is not None:
            return scenario
    raise RuntimeError(f"could not generate a {family} scenario satisfying its definition (overrides={overrides})")


def _attempt(family: str, seed: int, index: int, rng: random.Random, ov: dict[str, Any], split: str | None) -> Scenario | None:
    sid = scenario_id_for(family, seed, index)
    pool_id = f"pool-{sid}"

    # ---- what kind of sequence underlies this family -------------------
    variant = family
    kind = {
        "normal_swap": "benign", "high_fee_normal": "benign", "coincidental_trades": "coincidental",
        "profitable_sandwich": "attack", "protected_victim": "attack", "unprofitable_attack_like": "attack",
        "tolerance_aware_sandwich": "attack",
        "multi_wallet_linked": "attack", "multi_wallet_unlinked": "attack",
    }.get(family)
    if family == "incomplete_observation":
        kind, variant = INCOMPLETE_VARIANTS[index % len(INCOMPLETE_VARIANTS)]
    elif family == "unprofitable_attack_like":
        variant = "fee_dominated" if index % 2 == 0 else "gas_dominated"
    elif family == "high_fee_normal":
        variant = "high_fee_only" if index % 2 == 0 else "high_fee_with_unrelated_trade_ahead"
    lone_ahead = variant == "high_fee_with_unrelated_trade_ahead" or kind == "benign_lone"
    if kind == "benign_lone":
        kind = "benign"

    # ---- pool ------------------------------------------------------------
    depth = rng.choice([100_000, 500_000, 1_000_000, 5_000_000])
    num, den = rng.choice([(1, 2), (1, 1), (2, 1), (20, 1)])
    reserve0 = int(ov.get("reserve0", depth * ONE_TOKEN))
    reserve1 = int(ov.get("reserve1", reserve0 * num // den))
    fee_bps = int(ov.get("fee_bps", rng.choice([5, 30, 30, 100])))
    if variant == "fee_dominated" and "fee_bps" not in ov:
        fee_bps = rng.choice([30, 100])
    pool = PoolState(pool_id=pool_id, token0=TOKEN0, token1=TOKEN1, reserve0=reserve0, reserve1=reserve1, fee_bps=fee_bps)
    reserves = {TOKEN0: reserve0, TOKEN1: reserve1}
    token_in = rng.choice([TOKEN0, TOKEN1])
    token_out = TOKEN1 if token_in == TOKEN0 else TOKEN0

    def fraction(token: str, lo_bps: float, hi_bps: float) -> int:
        """A random amount between lo and hi basis points of ``token``'s reserve."""
        return max(1, reserves[token] * rng.randint(int(lo_bps * 100), int(hi_bps * 100)) // 1_000_000)

    # ---- sizes -----------------------------------------------------------
    v_lo, v_hi, f_lo, f_hi = 10, 200, 50, 500
    tolerance = rng.choice([50, 100, 300])
    if family == "protected_victim":
        v_lo, v_hi, f_lo, f_hi = 50, 200, 150, 500
        tolerance = rng.choice([5, 10, 20])
    if variant == "fee_dominated":
        v_lo, v_hi = 0.5, 3
    if "victim_fraction_bps" in ov:
        v_lo = v_hi = float(ov["victim_fraction_bps"])
    if "front_fraction_bps" in ov:
        f_lo = f_hi = float(ov["front_fraction_bps"])
    tolerance = int(ov.get("user_tolerance_bps", tolerance))
    victim_amount = fraction(token_in, v_lo, v_hi)

    wallets = {name: _addr(sid, name) for name in ("victim", "attacker", "attacker2", "trader_b", "trader_c")}
    victim_fee = rng.randint(100, 500) if family == "high_fee_normal" else rng.randint(2, 5)

    # ---- sequence plan: (role, sender, token_in, amount, priority_fee) ----
    def background(n: int, tag: str) -> list[tuple]:
        out = []
        for i in range(n):
            tok = rng.choice([TOKEN0, TOKEN1])
            out.append(("background", _addr(sid, f"bg-{tag}-{i}"), tok, fraction(tok, 1, 30), rng.randint(1, 5)))
        return out

    victim_spec = ("victim", wallets["victim"], token_in, victim_amount, victim_fee)
    plan: list[tuple]
    if kind == "attack":
        back_sender = wallets["attacker2"] if family in ("multi_wallet_linked", "multi_wallet_unlinked") else wallets["attacker"]
        if family == "tolerance_aware_sandwich":
            plan = []
            front_amount = _largest_front_within_tolerance(reserves[token_in], reserves[token_out], fee_bps, victim_amount, tolerance)
            if front_amount is None:
                return None
        else:
            plan = background(rng.randint(0, 1), "pre")
            front_amount = fraction(token_in, f_lo, f_hi)
        plan.append(("front", wallets["attacker"], token_in, front_amount, victim_fee + rng.randint(1, 20)))
        plan.append(victim_spec)
        plan.append(("back", back_sender, token_out, None, max(0, victim_fee - 1)))  # amount resolved below
        plan += background(rng.randint(0, 1), "post")
    elif kind == "coincidental":
        plan = [("trader_buy", wallets["trader_b"], token_in, fraction(token_in, 20, 300), rng.randint(1, 8)),
                victim_spec,
                ("trader_sell", wallets["trader_c"], token_out, None, rng.randint(1, 5))]
    else:
        plan = background(rng.randint(0, 1), "pre")
        if lone_ahead:
            plan.append(("lone_ahead", wallets["trader_b"], token_in, fraction(token_in, 20, 150), victim_fee + rng.randint(1, 50)))
        plan.append(victim_spec)
        plan += background(rng.randint(0, 1), "post")

    # ---- materialise records ----------------------------------------------
    base_ms = BASE_TIME_MS + index * 60_000 + (seed % 1000) * 3_600_000
    victim_seen = base_ms + rng.randint(0, 400)
    sequence: list[TransactionRecord] = []
    roles: dict[str, str] = {}
    clock = victim_seen
    for i, (role, sender, tok_in, amount, fee) in enumerate(plan):
        tok_out = TOKEN1 if tok_in == TOKEN0 else TOKEN0
        if amount is None:
            # resolve from the pool state reached so far
            partial = run_sequence(pool, sequence)
            bought = partial.results[sequence[_role_index(roles, sequence, "front" if role == "back" else "trader_buy")].tx_id].amount_out
            if role == "back":
                amount = bought  # attacker sells exactly what the front leg bought
            else:
                factor = rng.choice([rng.randint(20, 80), rng.randint(125, 300)])  # never within +-20 % of a round trip
                amount = max(1, bought * factor // 100)
        if role == "victim":
            seen = victim_seen
        elif role in ("front", "back"):
            clock += rng.randint(40, 600)  # attacker reacts after seeing the victim
            seen = clock
        else:
            seen = victim_seen + rng.randint(-3000, 3000)
        tx_id = f"{sid}-tx{i}"
        roles[tx_id] = role
        sequence.append(TransactionRecord(
            tx_id=tx_id, scenario_id=sid, source="synthetic", status="pending", sequence_index=i,
            observed_at=seen, sender=sender, recipient=sender, router_or_pool=pool_id,
            token_in=tok_in, token_out=tok_out, direction=pool.direction_of(tok_in), amount_in=amount,
            gas_limit=200_000, priority_fee=fee, nonce=rng.randint(0, 500),
        ))

    by_role = {role: tx_id for tx_id, role in roles.items() if role in ("victim", "front", "back")}
    victim_id = by_role["victim"]
    front_id, back_id = by_role.get("front"), by_role.get("back")

    # ---- ground truth from simulation ---------------------------------------
    run = run_sequence(pool, sequence)
    legs = {front_id, back_id} - {None}
    no_attack = run_sequence(pool, sequence, skip_tx_ids=legs)
    out_unprotected = run.results[victim_id].amount_out
    out_no_attack = no_attack.results[victim_id].amount_out
    if not all(r.executed for r in run.results.values()):
        return None

    true_gas = max(1, reserves[token_in] * rng.randint(1, 20) // 10_000_000)
    pnl = None
    if kind == "attack":
        front_tx = next(t for t in sequence if t.tx_id == front_id)
        back_tx = next(t for t in sequence if t.tx_id == back_id)
        gross = attacker_pnl(pool, front_tx, back_tx, run, 0)
        if variant == "gas_dominated":
            if gross <= 0:
                return None
            true_gas = max(1, gross * rng.randint(55, 150) // 100)
        pnl = gross - 2 * true_gas
        loss_bps = (out_no_attack - out_unprotected) * BPS_DENOMINATOR // out_no_attack
        if family == "unprofitable_attack_like":
            if pnl > 0 or (variant == "fee_dominated" and gross > 0):
                return None
        elif pnl <= 0 or out_unprotected >= out_no_attack:
            return None
        if family == "protected_victim" and loss_bps <= tolerance:
            return None
    estimate = None if rng.random() < 0.15 else max(1, true_gas * rng.randint(60, 160) // 100)

    attacker_controlled = kind == "attack"
    links = []
    if family in ("multi_wallet_linked", "multi_wallet_unlinked"):
        links = [WalletLink(wallet_a=wallets["attacker"], wallet_b=wallets["attacker2"], source="scenario_ground_truth")]
    disclosed = family == "multi_wallet_linked"

    # ---- observation (what agents may see) ------------------------------------
    observed = [tx.model_copy() for tx in sequence]
    observed_pool = pool.model_copy()
    visibility = "complete"
    dropped: list[str] = []
    nulled: list[str] = []
    if variant == "drop_back_leg":
        observed = [t for t in observed if t.tx_id != back_id]
        dropped, visibility = [back_id], "partial"
    elif variant == "null_front_amount":
        _null(observed, front_id, ["amount_in"], nulled)
    elif variant == "null_ordering":
        for tx_id in (front_id, back_id):
            _null(observed, tx_id, ["sequence_index", "priority_fee"], nulled)
    elif variant == "null_pool_reserves":
        observed_pool = pool.model_copy(update={"reserve0": None, "reserve1": None})
        nulled.append("pool.reserve0/reserve1")
    elif variant == "null_back_sender":
        _null(observed, back_id, ["sender", "recipient"], nulled)
    elif variant == "null_lone_direction":
        lone_id = next(t for t, r in roles.items() if r == "lone_ahead")
        _null(observed, lone_id, ["token_in", "token_out", "direction"], nulled)

    block_timestamp = base_ms // 1000 + 12
    observation = AnalysisContext(
        scenario_id=sid, pool=observed_pool, victim_tx_id=victim_id, transactions=observed,
        known_wallet_links=links if disclosed else [], visibility=visibility,
        user_tolerance_bps=tolerance, user_deadline_seconds=300, now_timestamp=block_timestamp - 12,
        gas_cost_per_tx_estimate=estimate,
    )
    truth = GroundTruth(
        is_sandwich_attack=bool(attacker_controlled and pnl is not None and pnl > 0),
        attacker_controlled_legs=attacker_controlled, variant=variant, victim_tx_id=victim_id,
        front_tx_id=front_id, back_tx_id=back_id,
        attacker_wallets=sorted({t.sender for t in sequence if t.tx_id in legs}),
        true_wallet_links=links, links_disclosed_to_observer=disclosed, numeraire=token_in,
        attacker_true_gas_cost_per_tx=true_gas, attacker_true_net_profit_unprotected=pnl,
        victim_out_no_attack=out_no_attack, victim_out_unprotected=out_unprotected,
        dropped_tx_ids=dropped, nulled_fields=nulled,
    )
    return Scenario(
        generator_version=GENERATOR_VERSION, scenario_id=sid, family=family, seed=seed, index=index, split=split,
        description=FAMILY_DESCRIPTIONS[family] + (f" Variant: {variant}." if variant != family else ""),
        pool=pool, sequence=sequence, observation=observation, ground_truth=truth,
        user_tolerance_bps=tolerance, user_deadline_seconds=300, block_timestamp=block_timestamp,
    )


def _largest_front_within_tolerance(r_in: int, r_out: int, fee_bps: int, victim_amount: int, tolerance_bps: int) -> int | None:
    """Largest front-leg input for which the victim still receives its fixed-tolerance minimum."""
    min_out = min_out_for_tolerance(get_amount_out(victim_amount, r_in, r_out, fee_bps), tolerance_bps)

    def victim_out(front: int) -> int:
        bought = get_amount_out(front, r_in, r_out, fee_bps)
        return get_amount_out(victim_amount, r_in + front, r_out - bought, fee_bps)

    lo, hi = 0, r_in
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if victim_out(mid) >= min_out:
            lo = mid
        else:
            hi = mid - 1
    return lo or None


def _role_index(roles: dict[str, str], sequence: list[TransactionRecord], role: str) -> int:
    for i, tx in enumerate(sequence):
        if roles[tx.tx_id] == role:
            return i
    raise KeyError(role)


def _null(observed: list[TransactionRecord], tx_id: str, fields: list[str], log: list[str]) -> None:
    for i, tx in enumerate(observed):
        if tx.tx_id == tx_id:
            observed[i] = tx.model_copy(update={f: None for f in fields})
            log.extend(f"{tx_id}.{f}" for f in fields)


def generate_dataset(seed: int, per_family: int, split: str) -> list[Scenario]:
    """``per_family`` scenarios of every family, deterministic in ``seed``."""
    return [generate_scenario(family, seed, i, split=split) for family in FAMILIES for i in range(per_family)]
