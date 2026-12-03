"""Reproduce the whole simulator evaluation:  ``python -m app.evaluation.run_all``

1. generate the validation and test splits (fixed seeds) and save them;
2. select the decision threshold on validation only;
3. run paired experiments on the test split;
4. run the ablation on the test split;
5. export JSON/CSV/plots and the replay plan for the local EVM.
"""
from __future__ import annotations

import argparse
import csv
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path

from ..agents.risk import ALL_AGENTS, CONFIG_PATH, load_config
from ..schemas.experiment import ExperimentRecord
from ..schemas.scenario import MODES, Scenario
from ..simulator.scenarios import GENERATOR_VERSION
from . import plots
from .dataset import (DATA_DIR, TEST_PER_FAMILY, TEST_SEED, VALIDATION_PER_FAMILY, VALIDATION_SEED, save_scenarios,
                      test_set, validation_set)
from .metrics import confusion, summarize
from .runner import run_batch
from .tune import tune_medium_threshold

ABLATIONS = {
    "timing_only": (("timing",), False),
    "graph_only": (("graph",), False),
    "economic_only": (("economic",), False),
    "weighted_score_no_rules": (ALL_AGENTS, False),
    "full_system": (ALL_AGENTS, True),
}


def flat_rows(records: list[ExperimentRecord]) -> list[dict]:
    rows = []
    for r in records:
        row = {"experiment_id": r.experiment_id, "scenario_id": r.scenario_id, "family": r.family, "variant": r.variant,
               "split": r.split, "is_sandwich_attack": r.is_sandwich_attack, "attacker_controlled_legs": r.attacker_controlled_legs,
               "risk_category": r.risk_category, "risk_score": r.risk_score, "candidate_sandwich": r.candidate_sandwich,
               "predicted_positive": r.predicted_positive, "rule": ";".join(r.rules_fired), "timing_score": r.timing_score,
               "graph_score": r.graph_score, "economic_score": r.economic_score, "missing_data_count": len(r.missing_data),
               "analysis_latency_ms": r.analysis_latency_ms, "user_tolerance_bps": r.user_tolerance_bps, "victim_quote": str(r.victim_quote)}
        for mode, o in r.outcomes.items():
            row.update({f"{mode}_status": o.victim_status, f"{mode}_revert_reason": o.revert_reason or "",
                        f"{mode}_min_amount_out": str(o.min_amount_out), f"{mode}_applied_tolerance_bps": o.applied_tolerance_bps,
                        f"{mode}_actual_out": str(o.victim_actual_out), f"{mode}_loss_bps": o.victim_loss_bps,
                        f"{mode}_attacker_net_profit": "" if o.attacker_net_profit is None else str(o.attacker_net_profit)})
        rows.append(row)
    return rows


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def evm_plan(scenarios: list[Scenario], records: list[ExperimentRecord]) -> dict:
    """Replay plan for contracts/scripts/run-experiments.js. Deadlines are offsets from submission."""
    by_id = {r.scenario_id: r for r in records}
    plan = []
    for s in scenarios:
        r = by_id[s.scenario_id]
        submitted = s.block_timestamp - 12
        modes = {}
        for mode, o in r.outcomes.items():
            modes[mode] = {"via_guard": o.via_guard, "min_amount_out": str(o.min_amount_out),
                           "deadline_offset_seconds": None if o.deadline_timestamp is None else o.deadline_timestamp - submitted,
                           "expected": {"victim_status": o.victim_status, "victim_actual_out": str(o.victim_actual_out),
                                        "final_reserve0": str(o.final_reserve0), "final_reserve1": str(o.final_reserve1)}}
        plan.append({
            "scenario_id": s.scenario_id, "family": s.family,
            "pool": {"reserve0": str(s.pool.reserve0), "reserve1": str(s.pool.reserve1), "fee_bps": s.pool.fee_bps},
            "victim_tx_id": s.ground_truth.victim_tx_id,
            "sequence": [{"tx_id": t.tx_id, "sender": t.sender, "token_in": t.token_in, "amount_in": str(t.amount_in)} for t in s.sequence],
            "modes": modes,
        })
    return {"schema": "evm-plan-1", "token0": "TKA", "token1": "TKB", "scenarios": plan}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DATA_DIR)
    parser.add_argument("--write-config", action="store_true", help="write the validation-selected thresholds back to fusion_config.json")
    args = parser.parse_args(argv)
    scen_dir, res_dir = args.out / "scenarios", args.out / "results"
    res_dir.mkdir(parents=True, exist_ok=True)

    validation, test = validation_set(), test_set()
    save_scenarios(validation, scen_dir / "validation.json")
    save_scenarios(test, scen_dir / "test.json")

    base = load_config()
    config, tuning = tune_medium_threshold(validation, base)
    (res_dir / "tuning_validation.json").write_text(json.dumps(tuning, indent=1))
    if args.write_config:
        raw = json.loads(CONFIG_PATH.read_text())
        raw["thresholds"] = {"medium": config.medium_threshold, "high": config.high_threshold}
        raw["provenance"] = ("Weights are the provisional starting values from the project specification (not tuned). "
                             f"Medium threshold selected on the validation split (seed {VALIDATION_SEED}) by app.evaluation.tune; "
                             "the test split was not used.")
        CONFIG_PATH.write_text(json.dumps(raw, indent=2) + "\n")

    val_records = run_batch(validation, config)
    records = run_batch(test, config)
    summary = summarize(records)
    ablation = {name: confusion(run_batch(test, config.with_ablation(agents, rules)))
                for name, (agents, rules) in ABLATIONS.items()}

    metrics = {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "environment": "Python AMM simulator (synthetic scenarios); not Ethereum mainnet data",
            "python": sys.version.split()[0], "platform": platform.platform(),
            "generator_version": GENERATOR_VERSION, "model_version": config.model_version, "rule_version": config.rule_version,
            "weights": config.weights, "thresholds": {"medium": config.medium_threshold, "high": config.high_threshold},
            "splits": {"validation": {"seed": VALIDATION_SEED, "per_family": VALIDATION_PER_FAMILY, "n": len(validation)},
                       "test": {"seed": TEST_SEED, "per_family": TEST_PER_FAMILY, "n": len(test)}},
            "modes": list(MODES),
            "agent_assisted_user_model": "user accepts the recommendation unchanged",
            "attacker_model": "non-adaptive: identical attacker transactions in all three modes",
        },
        "tuning": {k: v for k, v in tuning.items() if k != "grid"},
        "validation": {"detection_headline": summarize(val_records)["detection"]["headline"]},
        "test": summary,
        "ablation_test": ablation,
    }
    (res_dir / "metrics.json").write_text(json.dumps(metrics, indent=1))
    (res_dir / "test_records.json").write_text(json.dumps([json.loads(r.model_dump_json(exclude={"assessment"})) for r in records], indent=1))
    write_csv(res_dir / "test_records.csv", flat_rows(records))

    h = summary["detection"]["headline"]
    write_csv(res_dir / "confusion_matrix.csv", [
        {"truth": "labelled_attack", "flagged": h["tp"], "not_flagged": h["fn"]},
        {"truth": "labelled_benign", "flagged": h["fp"], "not_flagged": h["tn"]}])
    write_csv(res_dir / "per_family_detection.csv", [
        {"family": f, **{k: v for k, v in d.items() if k != "categories"},
         **{f"category_{c}": d["categories"].get(c, 0) for c in ("High", "Medium", "Uncertain", "Low")}}
        for f, d in summary["detection"]["per_family"].items()])
    prot_rows = []
    for mode, d in summary["protection"]["modes"].items():
        for group in ("attack_cases", "attack_like_unprofitable_cases", "benign_cases"):
            g = d[group]
            prot_rows.append({"mode": mode, "group": group, **{k: v for k, v in g.items() if k != "revert_reasons"},
                              "revert_reasons": json.dumps(g["revert_reasons"]),
                              "victim_loss_reduction_vs_baseline": d["victim_loss_reduction_vs_baseline"] if group == "attack_cases" else ""})
    write_csv(res_dir / "protection_by_mode.csv", prot_rows)
    write_csv(res_dir / "ablation.csv", [{"configuration": k, **v} for k, v in ablation.items()])
    (scen_dir / "evm_plan_test.json").write_text(json.dumps(evm_plan(test, records)))

    sub = f"n = {h['n']}; precision {h['precision']}, recall {h['recall']}, FPR {h['false_positive_rate']}"
    plots.confusion_plot(h, res_dir / "plots" / "confusion_matrix.png", sub)
    plots.protection_plot(summary["protection"], res_dir / "plots" / "protection_by_mode.png")
    plots.ablation_plot(ablation, res_dir / "plots" / "ablation.png")
    plots.family_plot(summary["detection"]["per_family"], res_dir / "plots" / "category_by_family.png")

    print(json.dumps({"test_headline": h, "uncertain": summary["detection"]["uncertain"],
                      "selected_medium_threshold": config.medium_threshold,
                      "latency_ms": {k: summary["analysis_latency"][k] for k in ("median", "p95", "n")}}, indent=1))
    print(f"results written to {res_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
