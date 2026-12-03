"""Paired experiment runner (simulator).

For one scenario: analyse the *observation* once, then execute the *true*
sequence three times from identical initial reserves:

* ``baseline``        victim swaps directly on the pool, no minimum, no deadline;
* ``fixed``           victim uses the guard with their own tolerance:
                      ``min_out = floor(quote * (10000 - user_tolerance) / 10000)``;
* ``agent_assisted``  victim uses the guard with the recommended minimum
                      and deadline. The automated run models a user who
                      **accepts the recommendation unchanged** unless an
                      explicit edit is passed in. If no recommendation
                      could be computed, the user's fixed settings are used.

The attacker's transactions are identical in all three modes
(non-adaptive attacker).
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone

from ..agents.pipeline import analyze
from ..agents.risk import FusionConfig, load_config
from ..schemas.experiment import ExperimentRecord
from ..schemas.scenario import MODES, Scenario
from ..simulator.amm import min_out_for_tolerance
from ..simulator.executor import execute_mode, pool_from_state


def run_paired_experiment(
    scenario: Scenario,
    config: FusionConfig | None = None,
    *,
    modes: tuple[str, ...] = MODES,
    fixed_tolerance_bps: int | None = None,
    edited_min_amount_out: int | None = None,
    edited_deadline_seconds: int | None = None,
    keep_assessment: bool = False,
    experiment_id: str | None = None,
) -> ExperimentRecord:
    config = config or load_config()
    started = time.perf_counter_ns()
    assessment = analyze(scenario.observation, config)
    latency_ms = (time.perf_counter_ns() - started) / 1e6

    truth = scenario.ground_truth
    victim = next(tx for tx in scenario.sequence if tx.tx_id == truth.victim_tx_id)
    quote = pool_from_state(scenario.pool).quote(victim.token_in, victim.amount_in)
    submitted_at = scenario.block_timestamp - 12
    tolerance = scenario.user_tolerance_bps if fixed_tolerance_bps is None else fixed_tolerance_bps
    fixed = dict(min_amount_out=min_out_for_tolerance(quote, tolerance),
                 deadline_timestamp=submitted_at + scenario.user_deadline_seconds, applied_tolerance_bps=tolerance)

    rec = assessment.recommendation
    edited = edited_min_amount_out is not None or edited_deadline_seconds is not None
    if rec is None:
        assisted = dict(fixed)
    else:
        assisted = dict(min_amount_out=rec.min_amount_out, deadline_timestamp=submitted_at + rec.deadline_seconds,
                        applied_tolerance_bps=rec.applied_tolerance_bps)
    if edited_min_amount_out is not None:
        assisted.update(min_amount_out=edited_min_amount_out, applied_tolerance_bps=None)
    if edited_deadline_seconds is not None:
        assisted["deadline_timestamp"] = submitted_at + edited_deadline_seconds

    settings = {"baseline": {}, "fixed": fixed, "agent_assisted": assisted}
    outcomes = {mode: execute_mode(scenario, mode, **settings[mode]) for mode in modes}

    t, g, e = assessment.timing_evidence, assessment.graph_evidence, assessment.economic_evidence
    return ExperimentRecord(
        experiment_id=experiment_id or f"exp-{uuid.uuid4().hex[:12]}",
        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        scenario_id=scenario.scenario_id, family=scenario.family, variant=truth.variant, split=scenario.split,
        seed=scenario.seed, generator_version=scenario.generator_version, model_version=config.model_version,
        rule_version=config.rule_version, enabled_agents=list(config.enabled_agents), use_rules=config.use_rules,
        is_sandwich_attack=truth.is_sandwich_attack, attacker_controlled_legs=truth.attacker_controlled_legs,
        risk_category=assessment.risk_category, risk_score=assessment.risk_score,
        candidate_sandwich=assessment.candidate_sandwich, predicted_positive=assessment.candidate_sandwich is True,
        rules_fired=assessment.rules_fired,
        timing_score=t.temporal_score if t else None, graph_score=g.graph_score if g else None,
        economic_score=e.economic_score if e else None, missing_data=assessment.missing_data,
        analysis_latency_ms=round(latency_ms, 4), user_tolerance_bps=tolerance, victim_quote=quote,
        agent_recommendation_available=rec is not None, user_edited_recommendation=edited, outcomes=outcomes,
        assessment=assessment if keep_assessment else None,
    )


def run_batch(scenarios: list[Scenario], config: FusionConfig | None = None) -> list[ExperimentRecord]:
    config = config or load_config()
    return [run_paired_experiment(s, config, experiment_id=f"exp-{s.scenario_id}") for s in scenarios]
