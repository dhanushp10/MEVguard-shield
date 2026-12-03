"""Evaluation: metric arithmetic, paired runner, tuning isolation, EVM parity report."""
import json

from app.agents.risk import load_config
from app.evaluation import dataset
from app.evaluation.evm_report import build_report
from app.evaluation.metrics import confusion, latency_metrics, protection_metrics, summarize
from app.evaluation.run_all import evm_plan, flat_rows
from app.evaluation.runner import run_batch, run_paired_experiment
from app.evaluation.tune import tune_medium_threshold
from app.simulator.scenarios import generate_dataset, generate_scenario

CFG = load_config()
DATA = generate_dataset(seed=77, per_family=4, split="unit")
RECORDS = run_batch(DATA, CFG)


def fake(label, predicted, category="High"):
    r = RECORDS[0].model_copy(update={"is_sandwich_attack": label, "predicted_positive": predicted, "risk_category": category})
    return r


def test_confusion_arithmetic_on_hand_built_cases():
    rows = [fake(True, True)] * 6 + [fake(True, False, "Uncertain")] * 2 + [fake(False, True)] * 1 + [fake(False, False, "Low")] * 11
    c = confusion(rows)
    assert (c["tp"], c["fn"], c["fp"], c["tn"]) == (6, 2, 1, 11)
    assert c["precision"] == round(6 / 7, 6) and c["recall"] == 0.75 and c["false_positive_rate"] == round(1 / 12, 6)
    assert c["f1"] == round(2 * (6 / 7) * 0.75 / ((6 / 7) + 0.75), 6)
    assert confusion(rows, exclude_uncertain=True)["recall"] == 1.0


def test_undefined_metrics_are_none_not_zero():
    c = confusion([fake(False, False, "Low")])
    assert c["precision"] is None and c["recall"] is None and c["f1"] is None and c["false_positive_rate"] == 0.0
    assert latency_metrics([]) == {"n": 0}


def test_uncertain_is_reported_separately_and_not_counted_as_flagged():
    d = summarize(RECORDS)["detection"]
    unc = [r for r in RECORDS if r.risk_category == "Uncertain"]
    assert d["uncertain"]["total"] == len(unc) > 0 and not any(r.predicted_positive for r in unc)
    assert d["headline"]["n"] == len(RECORDS) and d["excluding_uncertain"]["n"] == len(RECORDS) - len(unc)


def test_paired_modes_start_identically_and_baseline_never_reverts():
    for r in RECORDS:
        assert len({o.victim_quote_at_submission for o in r.outcomes.values()}) == 1
        assert r.outcomes["baseline"].victim_status == "success" and not r.outcomes["baseline"].via_guard
        assert r.outcomes["fixed"].via_guard and r.outcomes["agent_assisted"].via_guard
        assert r.outcomes["agent_assisted"].min_amount_out >= r.outcomes["fixed"].min_amount_out   # never looser than the user


def test_protection_metrics_derive_from_outcomes():
    p = protection_metrics(RECORDS)
    attack = [r for r in RECORDS if r.is_sandwich_attack]
    base = p["modes"]["baseline"]
    assert base["attack_cases"]["n"] == len(attack) and base["attack_cases"]["reverted"] == 0
    assert base["victim_loss_reduction_vs_baseline"] == 0.0 and base["legitimate_swap_success_rate"] == 1.0
    manual = sum(r.outcomes["fixed"].victim_loss_bps for r in attack) / len(attack)
    assert p["modes"]["fixed"]["attack_cases"]["mean_victim_loss_bps_all_cases"] == round(manual, 4)
    assert sum(p["group_sizes"].values()) == len(RECORDS)
    assert p["modes"]["agent_assisted"]["victim_loss_reduction_vs_baseline"] >= p["modes"]["fixed"]["victim_loss_reduction_vs_baseline"]


def test_tolerance_aware_attack_passes_fixed_tolerance_but_not_tightened_recommendation():
    s = generate_scenario("tolerance_aware_sandwich", 5, 0)
    r = run_paired_experiment(s, CFG)
    assert r.outcomes["fixed"].victim_status == "success" and r.outcomes["fixed"].victim_loss_bps > 0
    assert r.risk_category == "High" and r.outcomes["agent_assisted"].victim_status == "reverted"


def test_missing_recommendation_falls_back_to_user_settings():
    s = next(x for x in generate_dataset(1, 6, "u") if x.ground_truth.variant == "null_pool_reserves")
    r = run_paired_experiment(s, CFG)
    assert not r.agent_recommendation_available
    assert r.outcomes["agent_assisted"].min_amount_out == r.outcomes["fixed"].min_amount_out


def test_tuning_uses_only_the_data_it_is_given_and_is_deterministic():
    a_cfg, a = tune_medium_threshold(DATA, CFG)
    b_cfg, b = tune_medium_threshold(DATA, CFG)
    assert a == b and a_cfg == b_cfg and a["split"] == "validation" and a["n"] == len(DATA)
    assert 0.30 <= a_cfg.medium_threshold <= 0.80 <= 1


def test_validation_and_test_splits_are_disjoint():
    assert dataset.VALIDATION_SEED != dataset.TEST_SEED
    val = {s.scenario_id for s in generate_dataset(dataset.VALIDATION_SEED, 2, "validation")}
    test = {s.scenario_id for s in generate_dataset(dataset.TEST_SEED, 2, "test")}
    assert not val & test


def test_exports_are_flat_and_serialisable():
    rows = flat_rows(RECORDS)
    assert len(rows) == len(RECORDS) and {"baseline_status", "fixed_loss_bps", "agent_assisted_min_amount_out"} <= set(rows[0])
    plan = evm_plan(DATA, RECORDS)
    json.dumps(plan)
    first = plan["scenarios"][0]
    assert first["modes"]["baseline"]["deadline_offset_seconds"] is None and first["modes"]["fixed"]["deadline_offset_seconds"] == 300


def test_evm_parity_report_detects_mismatch():
    records = [json.loads(r.model_dump_json(exclude={"assessment"})) for r in RECORDS[:2]]

    def run(rec, tweak=0):
        return {"scenario_id": rec["scenario_id"], "modes": {m: {
            "victim_status": o["victim_status"], "victim_actual_out": str(int(o["victim_actual_out"]) + tweak),
            "final_reserve0": o["final_reserve0"], "final_reserve1": o["final_reserve1"], "victim_gas_used": "100000" if m == "baseline" else "170000",
            "revert_error": None, "same_block": True} for m, o in rec["outcomes"].items()}}
    meta = {"note": "n", "network": "hardhat", "chain_id": 31337, "solc": "x", "generated_at": "t", "n_scenarios": 2}
    ok = build_report({**meta, "runs": [run(r) for r in records]}, records)
    assert ok["parity"]["mismatches"] == 0 and ok["parity"]["comparisons"] == 6
    bad = build_report({**meta, "runs": [run(records[0], tweak=1), run(records[1])]}, records)
    assert bad["parity"]["mismatches"] == 3 and bad["parity"]["mismatch_examples"][0]["field"] == "victim_actual_out"
    both = [r for r in records if r["outcomes"]["fixed"]["victim_status"] == "success"]
    assert ok["gas_overhead_guard_vs_direct"]["fixed"]["n"] == len(both)
    if both:
        assert ok["gas_overhead_guard_vs_direct"]["fixed"]["median"] == 70000
