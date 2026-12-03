"""Merge the local-EVM replay into the results:  ``python -m app.evaluation.evm_report``

Reads ``data/results/evm_runs.json`` (written by
``contracts/scripts/run-experiments.js``) and ``data/results/test_records.json``.

* **Parity** - for every scenario and mode the Solidity result must equal
  the Python simulator exactly: victim status, victim output and both
  final reserves (integer equality). Any mismatch is listed and makes the
  command exit non-zero.
* **Gas** - gas used by the victim transaction, from receipts.
"""
from __future__ import annotations

import json
import statistics
import sys
from collections import Counter
from pathlib import Path

from . import plots
from .dataset import DATA_DIR


def _stats(values: list[int]) -> dict:
    if not values:
        return {"n": 0, "median": None, "mean": None, "min": None, "max": None}
    return {"n": len(values), "median": statistics.median(values), "mean": round(statistics.fmean(values), 1),
            "min": min(values), "max": max(values)}


def build_report(evm: dict, records: list[dict]) -> dict:
    sim = {r["scenario_id"]: r for r in records}
    mismatches, compared = [], 0
    gas_success: dict[str, list[int]] = {}
    gas_revert: dict[str, list[int]] = {}
    errors: dict[str, Counter] = {}
    overhead: dict[str, list[int]] = {"fixed": [], "agent_assisted": []}
    same_block = 0
    for run in evm["runs"]:
        expected = sim[run["scenario_id"]]["outcomes"]
        for mode, got in run["modes"].items():
            compared += 1
            same_block += bool(got["same_block"])
            exp = expected[mode]
            for key in ("victim_status", "victim_actual_out", "final_reserve0", "final_reserve1"):
                if str(got[key]) != str(exp[key]):
                    mismatches.append({"scenario_id": run["scenario_id"], "mode": mode, "field": key,
                                       "simulator": exp[key], "evm": got[key]})
            bucket = gas_success if got["victim_status"] == "success" else gas_revert
            bucket.setdefault(mode, []).append(int(got["victim_gas_used"]))
            if got["victim_status"] == "reverted":
                errors.setdefault(mode, Counter())[(got["revert_error"] or {}).get("name", "undecoded")] += 1
        base = run["modes"].get("baseline")
        for mode in overhead:
            got = run["modes"].get(mode)
            if base and got and base["victim_status"] == got["victim_status"] == "success":
                overhead[mode].append(int(got["victim_gas_used"]) - int(base["victim_gas_used"]))
    gas = {}
    for mode in ("baseline", "fixed", "agent_assisted"):
        s, r = _stats(gas_success.get(mode, [])), _stats(gas_revert.get(mode, []))
        gas[mode] = {"successful_swaps": s, "reverted_swaps": r, "median_gas_used_success": s["median"],
                     "revert_errors": dict(errors.get(mode, {}))}
    return {
        "environment": evm["note"], "network": evm["network"], "chain_id": evm["chain_id"], "compiler": evm["solc"],
        "generated_at": evm["generated_at"], "n_scenarios": evm["n_scenarios"],
        "parity": {"comparisons": compared, "fields_per_comparison": 4, "mismatches": len(mismatches),
                   "mismatch_examples": mismatches[:20], "all_sequences_mined_in_one_block": same_block == compared},
        "gas": gas,
        "gas_overhead_guard_vs_direct": {
            "definition": "victim gas via MEVGuardShield minus victim gas calling TestAMM directly, same scenario, both successful",
            **{mode: _stats(vals) for mode, vals in overhead.items()}},
    }


def main() -> int:
    res = DATA_DIR / "results"
    evm = json.loads((res / "evm_runs.json").read_text())
    records = json.loads((res / "test_records.json").read_text())
    report = build_report(evm, records)
    (res / "evm_summary.json").write_text(json.dumps(report, indent=1))
    metrics_path = res / "metrics.json"
    metrics = json.loads(metrics_path.read_text())
    metrics["local_evm"] = report
    metrics_path.write_text(json.dumps(metrics, indent=1))
    plots.gas_plot(report["gas"], res / "plots" / "gas_by_mode.png")
    print(json.dumps({"parity": {k: v for k, v in report["parity"].items() if k != "mismatch_examples"},
                      "median_gas_success": {m: g["median_gas_used_success"] for m, g in report["gas"].items()},
                      "overhead": report["gas_overhead_guard_vs_direct"]}, indent=1))
    return 1 if report["parity"]["mismatches"] else 0


if __name__ == "__main__":
    sys.exit(main())
