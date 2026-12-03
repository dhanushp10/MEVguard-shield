"""Metrics computed from labels and simulator outcomes only.

Detection (event level): positive prediction == ``candidate_sandwich is
True``. ``Uncertain`` is an abstention and is counted as *not flagged* in
the headline confusion matrix; it is also reported separately, together
with metrics that exclude abstentions.

Protection: victim loss is ``no-attack output - actual output`` in victim
token_out base units, normalised per scenario to basis points of the
no-attack output so that pools of different size can be averaged. A
reverted swap has loss 0 (the user keeps the input) and is counted as
**not executed** - both numbers are always reported together.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from typing import Iterable

from ..schemas.experiment import ExperimentRecord


def _ratio(num: float, den: float) -> float | None:
    return None if den == 0 else round(num / den, 6)


def confusion(records: Iterable[ExperimentRecord], *, exclude_uncertain: bool = False) -> dict:
    tp = fp = tn = fn = 0
    for r in records:
        if exclude_uncertain and r.risk_category == "Uncertain":
            continue
        if r.is_sandwich_attack:
            tp, fn = tp + r.predicted_positive, fn + (not r.predicted_positive)
        else:
            fp, tn = fp + r.predicted_positive, tn + (not r.predicted_positive)
    precision, recall = _ratio(tp, tp + fp), _ratio(tp, tp + fn)
    f1 = None if precision is None or recall is None or precision + recall == 0 else round(2 * precision * recall / (precision + recall), 6)
    return {"n": tp + fp + tn + fn, "tp": tp, "fp": fp, "tn": tn, "fn": fn, "precision": precision, "recall": recall,
            "f1": f1, "false_positive_rate": _ratio(fp, fp + tn), "accuracy": _ratio(tp + tn, tp + fp + tn + fn)}


def detection_metrics(records: list[ExperimentRecord]) -> dict:
    uncertain = [r for r in records if r.risk_category == "Uncertain"]
    per_family = {}
    by_family: dict[str, list[ExperimentRecord]] = defaultdict(list)
    for r in records:
        by_family[r.family].append(r)
    for family, rows in by_family.items():
        cats = defaultdict(int)
        for r in rows:
            cats[r.risk_category] += 1
        per_family[family] = {"n": len(rows), "labelled_attacks": sum(r.is_sandwich_attack for r in rows),
                              "flagged": sum(r.predicted_positive for r in rows), "categories": dict(sorted(cats.items())),
                              **{k: v for k, v in confusion(rows).items() if k in ("tp", "fp", "tn", "fn")}}
    return {
        "definition": "positive = candidate_sandwich is True (High/Medium); Uncertain counted as not flagged",
        "headline": confusion(records),
        "excluding_uncertain": confusion(records, exclude_uncertain=True),
        "uncertain": {"total": len(uncertain), "labelled_attack": sum(r.is_sandwich_attack for r in uncertain),
                      "labelled_benign": sum(not r.is_sandwich_attack for r in uncertain)},
        "per_family": per_family,
    }


def _mode_stats(rows: list[ExperimentRecord], mode: str) -> dict:
    outs = [r.outcomes[mode] for r in rows if mode in r.outcomes]
    n = len(outs)
    executed = [o for o in outs if o.victim_status == "success"]
    reasons = defaultdict(int)
    for o in outs:
        if o.victim_status == "reverted":
            reasons[o.revert_reason or "UNKNOWN"] += 1
    loss_all = [o.victim_loss_bps for o in outs]                      # reverted counted as 0 loss
    pnl = [o.attacker_net_profit for o in outs if o.attacker_net_profit is not None]
    return {
        "n": n, "executed": len(executed), "reverted": n - len(executed),
        "success_rate": _ratio(len(executed), n), "revert_rate": _ratio(n - len(executed), n),
        "revert_reasons": dict(reasons),
        "mean_victim_loss_bps_all_cases": None if not n else round(statistics.fmean(loss_all), 4),
        "mean_victim_loss_bps_executed_only": None if not executed else round(statistics.fmean(o.victim_loss_bps for o in executed), 4),
        "max_victim_loss_bps": max(loss_all) if loss_all else None,
        "attacker_profitable_share": _ratio(sum(p > 0 for p in pnl), len(pnl)),
    }


def protection_metrics(records: list[ExperimentRecord]) -> dict:
    """Per mode, for three disjoint groups of scenarios.

    * ``attack_cases``                 labelled sandwich attacks;
    * ``attack_like_unprofitable_cases`` attacker-controlled legs but true profit <= 0
      (labelled negative, yet the victim's price is still pushed);
    * ``benign_cases``                 no attacker-controlled legs (includes ordinary
      price movement caused by unrelated traders).
    """
    modes = sorted({m for r in records for m in r.outcomes})
    groups = {
        "attack_cases": [r for r in records if r.is_sandwich_attack],
        "attack_like_unprofitable_cases": [r for r in records if r.attacker_controlled_legs and not r.is_sandwich_attack],
        "benign_cases": [r for r in records if not r.attacker_controlled_legs],
    }
    families = sorted({r.family for r in records})
    out = {"numeraire": "victim token_out, normalised to bps of the no-attack output per scenario",
           "loss_reduction_formula": "1 - mean_loss_bps(mode) / mean_loss_bps(baseline), attack cases, reverted swaps count as 0 loss",
           "group_sizes": {k: len(v) for k, v in groups.items()}, "modes": {}}
    base = _mode_stats(groups["attack_cases"], "baseline")["mean_victim_loss_bps_all_cases"] if "baseline" in modes else None
    for mode in modes:
        stats = {name: _mode_stats(rows, mode) for name, rows in groups.items()}
        a, b = stats["attack_cases"], stats["benign_cases"]
        reduction = None
        if base and a["mean_victim_loss_bps_all_cases"] is not None:
            reduction = round(1 - a["mean_victim_loss_bps_all_cases"] / base, 6)
        above = [r for r in groups["attack_cases"] if mode in r.outcomes and r.outcomes[mode].victim_status == "success"
                 and r.outcomes[mode].victim_loss_bps > r.user_tolerance_bps]
        out["modes"][mode] = {
            **stats,
            "victim_loss_reduction_vs_baseline": reduction,
            "attack_cases_executed_with_loss_above_user_tolerance": len(above),
            "legitimate_swap_success_rate": b["success_rate"],
            "attack_case_revert_rate": a["revert_rate"], "benign_case_revert_rate": b["revert_rate"],
            "per_family": {f: {k: v for k, v in _mode_stats([r for r in records if r.family == f], mode).items()
                               if k in ("n", "executed", "reverted", "success_rate", "mean_victim_loss_bps_all_cases",
                                        "mean_victim_loss_bps_executed_only")} for f in families},
        }
    return out


def latency_metrics(records: list[ExperimentRecord]) -> dict:
    values = sorted(r.analysis_latency_ms for r in records)
    if not values:
        return {"n": 0}
    p95 = values[min(len(values) - 1, max(0, -(-95 * len(values) // 100) - 1))]
    return {"n": len(values), "unit": "ms", "scope": "in-process analyze() call: candidate search + 3 agents + fusion, per scenario",
            "median": round(statistics.median(values), 4), "p95": round(p95, 4), "mean": round(statistics.fmean(values), 4),
            "max": round(values[-1], 4), "note": "machine-dependent; measured on the machine that ran the experiment"}


def summarize(records: list[ExperimentRecord]) -> dict:
    return {"n_scenarios": len(records), "n_labelled_attacks": sum(r.is_sandwich_attack for r in records),
            "n_labelled_benign": sum(not r.is_sandwich_attack for r in records),
            "detection": detection_metrics(records), "protection": protection_metrics(records),
            "analysis_latency": latency_metrics(records)}
